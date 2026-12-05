"""Orchestration: scan all sources -> apply the 7 stages to every job -> update the cumulative list."""
import glob
import json
import logging
import os
import re
from urllib.parse import urlparse
from collections import Counter

from . import config as C
from . import company_type, data_roles, dates, rules
from .location import classify, title_says_abroad, ISRAEL_RE
from .models import Job
from .sources import ScanContext, linkedin, israeli_boards, ats, generic, discovery
from .textutil import canonical_url, norm

log = logging.getLogger("agent")
STATE_FILE = os.path.join(C.DATA_DIR, "state.json")
URL_RE = re.compile(r"https?://[^\s<>\"']+")


# ----------------------------------------------------------------------------- user links (section 2.1 #6)
def read_user_links():
    links = []
    for path in sorted(glob.glob(os.path.join(C.USER_SOURCES_DIR, "*.txt"))):
        with open(path, encoding="utf-8-sig", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                for m in URL_RE.findall(line):
                    links.append(m.rstrip(".,);]"))
                if not URL_RE.search(line) and re.match(r"^[\w.-]+\.[a-z]{2,}(/\S*)?$", line, re.I):
                    links.append("https://" + line)
    # one link per site, so the same careers site listed twice (even with a different path) is scanned once.
    # Shared recruiting platforms host many companies on one domain - there the full URL is the identity.
    seen, out = set(), []
    for u in links:
        host = re.sub(r"^www\.", "", urlparse(u).netloc.lower())
        k = canonical_url(u) if SHARED_HOSTS_RE.search(host) else host
        if k not in seen:
            seen.add(k)
            out.append(u)
    return out


SHARED_HOSTS_RE = re.compile(r"comeet\.com|comeet\.co|greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|"
                             r"smartrecruiters\.com|myworkdayjobs\.com|jobvite\.com|zohorecruit\.com|pinpointhq\.com|"
                             r"adamtotal\.co\.il")


# ----------------------------------------------------------------------------- scanning
def run_sources(ctx, only=None, today=""):
    def want(name):
        return not only or name in only

    steps = []
    if want("user"):
        steps.append(("user links", lambda: [generic.crawl(ctx, u, method="קישור מקובץ המשתמש")
                                             for u in read_user_links()]))
    if want("linkedin"):
        steps.append(("LinkedIn", lambda: linkedin.scan(ctx)))
    if want("drushim"):
        steps.append(("Drushim", lambda: israeli_boards.scan_drushim(ctx)))
    if want("jobmaster"):
        steps.append(("JobMaster", lambda: israeli_boards.scan_jobmaster(ctx)))
    if want("alljobs"):
        steps.append(("AllJobs", lambda: israeli_boards.scan_alljobs(ctx)))
    if want("indeed"):
        steps.append(("Indeed", lambda: israeli_boards.scan_indeed(ctx)))
    if want("ats"):
        def scan_known_boards():
            boards = [(k, s, C.SEED_COMPANY_NAMES.get(s, "")) for k, s in C.SEED_ATS_BOARDS]
            boards += [(b["kind"], b["slug"], b.get("company", "")) for b in discovery.load_discovered()]
            done = set()
            for kind, slug, company in boards:
                if (kind, slug.lower()) in done:
                    continue
                done.add((kind, slug.lower()))
                if kind == "comeet":
                    ats.scan_comeet(ctx, slug, "page", company)
                elif kind == "comeet_api":
                    ats.scan_comeet(ctx, slug, "api", company)
                elif kind == "workday":
                    ats.scan_workday(ctx, slug, company)
                else:
                    ats.scan_board(ctx, kind, slug, company)
        steps.append(("ATS boards", scan_known_boards))
    if want("generic"):
        steps.append(("generic boards", lambda: generic.scan_generic_boards(ctx)))
    if want("secret"):  # before discovery, so the companies seen here are probed too
        steps.append(("Secret Tel Aviv", lambda: generic.scan_secret_tlv(ctx)))
    if want("discovery"):
        def discover():
            found = discovery.probe_companies(ctx, today)
            se_found, comeet_pages = discovery.search_engine_discovery(ctx)
            candidates = found + se_found + ctx.new_boards + [("comeet", u, "", "Bing") for u in comeet_pages]
            added = discovery.remember_boards(candidates, today)
            log.info("discovery: %d new sources", len(added))
            for b in added:  # scan newly discovered sources in this same run
                if b["kind"] in ("comeet", "comeet_api"):
                    ats.scan_comeet(ctx, b["slug"], "page" if b["kind"] == "comeet" else "api")
                elif b["kind"] == "workday":
                    ats.scan_workday(ctx, b["slug"])
                elif not any(s.url == ats.board_url(b["kind"], b["slug"]) for s in ctx.statuses):
                    ats.scan_board(ctx, b["kind"], b["slug"], b.get("company", ""))
        steps.append(("discovery", discover))

    for name, fn in steps:
        log.info("scanning %s ...", name)
        try:
            fn()
        except Exception as e:  # one broken source must never stop the daily report
            log.exception("source %s crashed", name)
            st = ctx.status(f"internal://{name}", name, "סורק פנימי")
            st.fail(f"שגיאה פנימית: {type(e).__name__}: {e}"[:300])
        log.info("  %s done - %d raw jobs so far", name, len(ctx.raw_jobs))


# ----------------------------------------------------------------------------- the 7 stages
def evaluate(raw, now):
    """Apply stages 1-7 to one job whose full page was fetched. Returns (Job|None, reason, date)."""
    # stage 1 - potential job by title / essence
    if not rules.is_potential(raw.title):
        return None, "כותרת לא רלוונטית", None
    # stage 2 - the full description must exist (we never decide on a snippet)
    if not raw.description or len(raw.description) < 80:
        return None, "תיאור משרה מלא לא זמין", None
    # stage 3 - mandatory keyword inside the description itself
    kws = rules.find_keywords(raw.description)
    if not kws:
        return None, "אין מילת מפתח בתיאור", None
    # stage 4 - essence & exclusions
    ok, why = rules.essence(raw.title, raw.description)
    if not ok:
        return None, why, None
    # stage 5 - location
    decision, loc_display, loc_note = classify(raw.location, raw.description, raw.url, raw.israeli_context)
    if title_says_abroad(raw.title):
        decision, loc_note = "foreign", "הכותרת מציינת מיקום מחוץ לישראל"
    if decision in ("excluded", "foreign"):
        return None, f"מיקום: {loc_note or decision}", None
    # stage 6 - date (latest of posted / updated)
    d = dates.relevant_date(raw.posted_raw, raw.updated_raw, now)
    fresh = dates.is_fresh(d, now)
    if fresh is False:
        return None, "ישנה מ-20 ימים", d
    # stage 7 - final decision
    reason = f"{why}; מילות מפתח בתיאור: {', '.join(kws[:6])}"
    if loc_note:
        reason += f"; {loc_note}"
    if d is None:
        reason += "; תאריך לא ידוע"
    company = raw.company.strip() or "לא צוין במקור"
    job = Job(title=raw.title.strip(), company=company, source=raw.source, location=loc_display or C.UNKNOWN,
              experience=rules.extract_experience(raw.description, raw.experience_hint), reason=reason,
              url=raw.url, date_display=d.strftime("%d/%m/%Y") if d else C.UNKNOWN_DATE,
              date_iso=d.isoformat() if d else None)
    job.key, job.alt_key = job_keys(job)
    return job, "נשלפה", d


def evaluate_data(raw, now):
    """The data-roles search (config/data_roles.yaml). Returns (Job|None, reason, date).

    The score here has no finance bonus yet - it is added once the company type is known (scan_and_evaluate).
    """
    m, why = data_roles.match(raw.title, raw.description, dates.today_il(now))
    if m is None:
        return None, why, None
    decision, loc_display, loc_note = classify(raw.location, raw.description, raw.url, raw.israeli_context)
    if title_says_abroad(raw.title):
        decision, loc_note = "foreign", "הכותרת מציינת מיקום מחוץ לישראל"
    if decision in ("excluded", "foreign"):
        return None, f"דאטה: מיקום: {loc_note or decision}", None
    d = dates.relevant_date(raw.posted_raw, raw.updated_raw, now)
    if dates.is_fresh(d, now) is False:
        return None, "דאטה: ישנה מ-20 ימים", d
    reason = m.reason() + (f"; {loc_note}" if loc_note else "") + ("; תאריך לא ידוע" if d is None else "")
    job = Job(title=raw.title.strip(), company=raw.company.strip() or "לא צוין במקור", source=raw.source,
              location=loc_display or C.UNKNOWN, experience=rules.extract_experience(raw.description, raw.experience_hint),
              reason=reason, url=raw.url, date_display=d.strftime("%d/%m/%Y") if d else C.UNKNOWN_DATE,
              date_iso=d.isoformat() if d else None, family=m.family_name, score=m.score, missing=m.missing())
    job.key, job.alt_key = job_keys(job)
    return job, "נשלפה", d


def finish_data_score(job):
    """Add the finance bonus (needs the company type) and set the category."""
    if job.company_type in (company_type.BANKS, company_type.FINANCE):
        job.score += data_roles.SCORING["finance_bonus"]
    job.category = data_roles.category(job.score)
    return job


def sort_by_score(jobs):
    return sorted(jobs, key=lambda j: (-j.score, company_type.RANK.get(j.company_type, 99), j.date_iso or ""))


COMPANY_SUFFIX_RE = re.compile(r"\b(?:ltd|inc|llc|limited|group|israel|technologies|בע\"?מ|בעמ)\b")


def _company_key(company):
    return re.sub(r"[^\w]", "", COMPANY_SUFFIX_RE.sub(" ", norm(company)))


def _location_key(location):
    """'Tel Aviv-Yafo, Tel Aviv District, Israel' and 'Tel Aviv' -> same key."""
    m = ISRAEL_RE.search(norm(location))
    if not m:
        return norm(location)
    return re.sub(r"\s(?:yafo|jaffa|יפו|district|illit|ilit|pituach|פיתוח)$", "", m.group(0))


def _company_title_key(job):
    return _company_key(job.company) + "|" + norm(job.title)


def job_keys(job):
    """Primary key: the direct job URL. Secondary: company + title + city (same job on another site)."""
    alt = "|".join([_company_key(job.company), norm(job.title), _location_key(job.location)])
    return canonical_url(job.url), alt


# ----------------------------------------------------------------------------- state & cumulative list
def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    s.setdefault("jobs", [])
    s.setdefault("last_sent_date", None)
    s.setdefault("history", [])
    return s


def save_state(state):
    os.makedirs(C.DATA_DIR, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def update_cumulative(state, accepted, stale, now, company_types=None, key="jobs"):
    """Returns (new_jobs, cumulative_jobs, removed_count). Mutates nothing in `state`.

    key: "jobs" = the analyst list, "data_jobs" = the data-roles list.
    """
    today = dates.today_il(now).isoformat()
    cum = [Job.from_dict(d) for d in state.get(key) or []]
    by_key = {j.key: j for j in cum}
    by_alt = {j.alt_key: j for j in cum}
    by_company_title = {_company_title_key(j): j for j in cum}
    new_jobs = []
    for job in accepted:
        ex = by_key.get(job.key) or by_alt.get(job.alt_key)
        if not ex and job.source == generic.SECRET_TLV_NAME:  # its area is coarse ("Tel Aviv/ Ramat Gan")
            ex = by_company_title.get(_company_title_key(job))
        if ex:
            ex.last_seen = today
            if job.date_iso and (not ex.date_iso or job.date_iso > ex.date_iso):
                ex.date_iso, ex.date_display = job.date_iso, job.date_display
            if ex.location == C.UNKNOWN and job.location != C.UNKNOWN:
                ex.location = job.location
            if not ex.experience and job.experience:
                ex.experience = job.experience
            if job.category:  # data roles: the latest score (the description may have changed)
                ex.family, ex.score, ex.category, ex.missing = job.family, job.score, job.category, job.missing
                ex.reason = job.reason
            continue
        job.first_seen = job.last_seen = today
        cum.append(job)
        by_key[job.key], by_alt[job.alt_key] = job, job
        by_company_title.setdefault(_company_title_key(job), job)
        new_jobs.append(job)

    # a later run found a reliable date showing the job is older than 20 days -> remove
    stale_keys = set()
    for k, alt, d in stale:
        ex = by_key.get(k) or by_alt.get(alt)
        if ex and (d is None or not ex.date_iso or d.isoformat() >= ex.date_iso):
            stale_keys.add(ex.key)
    kept, removed = [], 0
    for j in cum:
        too_old = j.date_iso and dates.age_days(dates.parse_date(j.date_iso), now) > C.MAX_DAYS
        if j.key in stale_keys or too_old:
            removed += 1
            continue
        kept.append(j)
    kept.sort(key=lambda j: (j.date_iso or "0000", j.first_seen), reverse=True)
    new_jobs.sort(key=lambda j: (j.date_iso or "0000"), reverse=True)
    # company type: this run's decision for the company wins; older jobs without one are classified by name
    company_types = company_types or {}
    for j in kept:
        k = _company_key(j.company)
        if k in company_types:
            j.company_type = company_types[k]
        elif not j.company_type:
            j.company_type = company_type.classify(j.company, url=j.url)[0]
    return company_type.sort_jobs(new_jobs), company_type.sort_jobs(kept), removed


def scan_and_evaluate(http, now, only=None):
    ctx = ScanContext(http, now)
    run_sources(ctx, only=only, today=dates.today_il(now).isoformat())

    accepted, stale, reasons = [], [], Counter()
    typed = []  # (job, raw) pairs used to decide each company's type
    ctx.foreign_locations = Counter()  # audit trail: which location strings were treated as abroad
    seen_keys, seen_alt, seen_company_title = set(), set(), set()
    per_listing = Counter()
    # the data-roles search: a job that the analyst search did not take is checked against it
    data_accepted, data_stale, data_reasons = [], [], Counter()
    data_seen_keys, data_seen_alt = set(), set()

    def try_data(raw):
        if not data_roles.is_wanted_title(raw.title):
            return
        djob, dwhy, dd = evaluate_data(raw, now)
        data_reasons[dwhy] += 1
        if djob is None:
            if dd is not None or dwhy.startswith("דאטה: מיקום"):
                tmp = Job(title=raw.title, company=raw.company or "לא צוין במקור", source=raw.source,
                          location="", experience="", reason="", url=raw.url, date_display="", date_iso=None)
                data_stale.append((job_keys(tmp)[0], None, dd))
            return
        if djob.key in data_seen_keys or djob.alt_key in data_seen_alt:
            data_reasons["דאטה: כפילות בהרצה"] += 1
            return
        data_seen_keys.add(djob.key)
        data_seen_alt.add(djob.alt_key)
        data_accepted.append(djob)
        typed.append((djob, raw))
        per_listing[raw.listing_url] += 1

    # Secret Tel Aviv last: the company's own recruiting system wins when both list the same job
    for raw in sorted(ctx.raw_jobs, key=lambda r: r.source == generic.SECRET_TLV_NAME):
        job, why, d = evaluate(raw, now)
        reasons[why] += 1
        if job is None:
            if why.startswith("מיקום: מיקום לא ישראלי") or why.startswith("מיקום: מחוץ"):
                ctx.foreign_locations[raw.location[:60]] += 1
            if d is not None and why == "ישנה מ-20 ימים":
                tmp = Job(title=raw.title, company=raw.company or "לא צוין במקור", source=raw.source,
                          location="", experience="", reason="", url=raw.url, date_display="", date_iso=None)
                k, _ = job_keys(tmp)
                stale.append((k, None, d))
            elif why == "אין מילת מפתח בתיאור" or why.startswith("מיקום:"):
                # e.g. its only keyword was in a privacy notice, or a remote job now known to be abroad
                # -> a job already listed is removed (no date check)
                tmp = Job(title=raw.title, company=raw.company or "לא צוין במקור", source=raw.source,
                          location="", experience="", reason="", url=raw.url, date_display="", date_iso=None)
                stale.append((job_keys(tmp)[0], None, None))
            try_data(raw)
            continue
        if (job.key in seen_keys or job.alt_key in seen_alt or
                (job.source == generic.SECRET_TLV_NAME and _company_title_key(job) in seen_company_title)):
            reasons["כפילות בהרצה"] += 1
            continue
        seen_keys.add(job.key)
        seen_alt.add(job.alt_key)
        seen_company_title.add(_company_title_key(job))
        accepted.append(job)
        typed.append((job, raw))
        per_listing[raw.listing_url] += 1
    # a job that moved to a subscribers-only board leaves the cumulative list too
    stale.extend((canonical_url(url), None, None) for url in ctx.subscribers_only)
    types = company_type.company_map(typed, _company_key)
    for job in accepted + data_accepted:
        job.company_type = types.get(_company_key(job.company), company_type.OTHER)
    ctx.company_types = types
    ctx.data_accepted = []
    for job in data_accepted:
        finish_data_score(job)
        if job.category == "לדלג":
            data_reasons["דאטה: ציון נמוך (לדלג)"] += 1
            continue
        data_reasons["דאטה: נשלפה"] += 1
        ctx.data_accepted.append(job)
    data_reasons.pop("נשלפה", None)
    ctx.data_stale, ctx.data_reasons = data_stale, data_reasons
    for st in ctx.statuses:
        st.count = per_listing.get(st.url, 0)
        if st.notes and not st.error and st.status != "הצלחה":
            st.error = "; ".join(dict.fromkeys(st.notes))[:500]
    return ctx, accepted, stale, reasons
