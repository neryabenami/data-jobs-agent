"""Readers for company career sites that are not on a common recruiting platform.

Each one reads the jobs from where the site itself keeps them (a JSON feed, an API or the page HTML),
because the page a browser shows is built in JavaScript and holds no jobs for a plain crawler.
`READERS` maps a link (as written in user_sources/) to its reader; generic.crawl() dispatches to it.
"""
import html as htmllib
import re
from urllib.parse import quote, urlparse

from bs4 import BeautifulSoup

from .. import rules
from ..models import RawJob
from ..net import FetchError
from ..textutil import html_to_text


def _text(fragment):
    """HTML (possibly entity-escaped, as in Elbit's feed) -> plain text."""
    return html_to_text(htmllib.unescape(fragment or "")) if fragment else ""


# ----------------------------------------------------------------------------- Elbit Systems
ELBIT_FEED = "https://elbitsystemscareer.com/cron/jobs.json"
ELBIT_JOB = "https://elbitsystemscareer.com/job/?jid={}"
# the feed's area names -> the Hebrew region the location rules know ("North" alone = excluded region)
ELBIT_AREAS = {"north": "צפון", "south": "דרום", "jerusalem area": "ירושלים", "haifa": "חיפה",
               "sharon": "השרון", "shfela": "השפלה", "center": "מרכז"}


def scan_elbit(ctx, url, st):
    try:
        jobs = ctx.http.get_json(ELBIT_FEED, timeout=90)
    except FetchError as e:
        st.fail(str(e))
        return
    st.method = "Elbit - קובץ המשרות (JSON) של אתר הקריירה"
    for j in jobs or []:
        title = (j.get("jobTitle") or "").strip()
        jid = j.get("jobId")
        if not jid or str(j.get("status", "1")) != "1" or not rules.is_potential(title):
            continue
        job_url = ELBIT_JOB.format(jid)
        if not ctx.first_time(job_url):
            continue
        desc = "\n".join(t for t in (_text(j.get("description")), _text(j.get("requirements")),
                                     _text(j.get("skills"))) if t)
        area = (j.get("area") or "").strip()
        ctx.add(RawJob(title=title, company="Elbit Systems", source="Elbit Systems", url=job_url,
                       description=desc, location=ELBIT_AREAS.get(area.lower(), "ישראל"),
                       posted_raw=j.get("openDate") or "", updated_raw=j.get("updateDate") or "",
                       job_id=str(jid), israeli_context=True, listing_url=st.url))


# ----------------------------------------------------------------------------- Oracle Recruiting (Discount)
ORACLE_SITE_RE = re.compile(r"discountbank\.co\.il/jobs|oraclecloud\.com/hcmUI/CandidateExperience", re.I)
ORACLE_SITES = {"discountbank.co.il": ("ehsb.fa.em2.oraclecloud.com", "CX_3001", "בנק דיסקונט")}


def scan_oracle(ctx, url, st):
    """Oracle Fusion 'Candidate Experience' career site: public REST API (list, then each job's details)."""
    host = urlparse(url).netloc.lower().removeprefix("www.")
    m = re.search(r"sites/(CX_\d+)", url)
    api_host, site, company = ORACLE_SITES.get(host, (host, m.group(1) if m else "CX_1", ""))
    base = f"https://{api_host}/hcmRestApi/resources/latest"
    st.method = "Oracle Recruiting - ממשק המשרות הציבורי"
    reqs, offset = [], 0
    while True:
        try:
            data = ctx.http.get_json(f"{base}/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList"
                                     f"&finder=findReqs;siteNumber={site},limit=100,offset={offset}")
        except FetchError as e:
            (st.fail(str(e)) if not offset else st.partial(f"עצירה אחרי {offset} משרות: {e}"))
            break
        item = (data.get("items") or [{}])[0]
        batch = item.get("requisitionList") or []
        reqs += batch
        offset += len(batch)
        if not batch or offset >= (item.get("TotalJobsCount") or 0):
            break
    fails = 0
    for r in reqs:
        title, rid = (r.get("Title") or "").strip(), r.get("Id")
        if not rid or not rules.is_potential(title):
            continue
        job_url = f"https://{api_host}/hcmUI/CandidateExperience/he/sites/{site}/job/{rid}"
        if not ctx.first_time(job_url):
            continue
        try:
            d = ctx.http.get_json(f'{base}/recruitingCEJobRequisitionDetails?expand=all&onlyData=true'
                                  f'&finder=ById;Id="{rid}",siteNumber={site}')["items"][0]
        except (FetchError, KeyError, IndexError):
            fails += 1
            continue
        desc = "\n".join(t for t in (_text(d.get("ExternalDescriptionStr")),
                                     _text(d.get("ExternalResponsibilitiesStr")),
                                     _text(d.get("ExternalQualificationsStr"))) if t)
        places = [w.get("TownOrCity") for w in (d.get("workLocation") or []) if w.get("TownOrCity")]
        places += [w.get("TownOrCity") for w in (d.get("otherWorkLocations") or []) if w.get("TownOrCity")]
        location = " | ".join(dict.fromkeys(places)) or r.get("PrimaryLocation") or ""
        ctx.add(RawJob(title=title, company=company or site, source=company or "Oracle Recruiting", url=job_url,
                       description=desc, location=location,
                       posted_raw=d.get("ExternalPostedStartDate") or r.get("PostedDate") or "",
                       job_id=str(rid), israeli_context=True, listing_url=st.url))
    if fails:
        st.partial(f"{fails} עמודי משרה לא נטענו")


# ----------------------------------------------------------------------------- HOT
HOT_API = "https://www.hot.net.il/HotCmsApiFront/api/MarketingJob/GetJobs"
HOT_PAGE = "https://www.hot.net.il/heb/careersearch/"


def scan_hot(ctx, url, st):
    try:
        data = ctx.http.post(HOT_API, json={}).json()
    except (FetchError, ValueError) as e:
        st.fail(str(e))
        return
    st.method = "HOT - ממשק המשרות של אתר הקריירה"
    for v in ((data or {}).get("data") or {}).get("vacanciesDetails") or []:
        title, code = (v.get("jobTitle") or "").strip(), v.get("vacancyName") or ""
        if not code or not rules.is_potential(title):
            continue
        job_url = f"{HOT_PAGE}?job={quote(code)}"  # the site shows every job on one page; the code keeps it unique
        if not ctx.first_time(job_url):
            continue
        desc = "\n".join(t for t in (_text(v.get("briefDescription")), _text(v.get("detailedDescription")),
                                     _text(v.get("jobRequirements"))) if t)
        ctx.add(RawJob(title=title, company="HOT", source="HOT", url=job_url, description=desc,
                       location=v.get("location") or "", job_id=code, israeli_context=True, listing_url=st.url))


# ----------------------------------------------------------------------------- Direct Insurance (555)
def scan_555(ctx, url, st):
    """555.co.il career page: every job (title + full text) is in the page, one div.filtr-item each."""
    try:
        soup = BeautifulSoup(ctx.http.get_text("https://www.555.co.il/about/career.html"), "lxml")
    except FetchError as e:
        st.fail(str(e))
        return
    st.method = "ביטוח ישיר - המשרות שבעמוד הקריירה"
    items = soup.select("div.filtr-item")
    if not items:
        st.partial("לא נמצאו משרות בעמוד")
    for it in items:
        title_el, link, desc_el = (it.select_one(".career-title"), it.select_one("a.more-link[id]"),
                                   it.select_one(".career-extra"))
        title = title_el.get_text(" ", strip=True) if title_el else ""
        if not title or not link or not rules.is_potential(title):
            continue
        code = link["id"].replace("position_info_", "")
        # "?position=" (the site's own share link) is dropped as a tracking parameter by canonical_url
        job_url = f"https://www.555.co.il/about/career.html?job={quote(code)}"
        if not ctx.first_time(job_url):
            continue  # the same job is listed under several categories
        ctx.add(RawJob(title=title, company="ביטוח ישיר", source="ביטוח ישיר", url=job_url,
                       description=desc_el.get_text("\n", strip=True) if desc_el else "", job_id=code,
                       israeli_context=True, listing_url=st.url))


# ----------------------------------------------------------------------------- First International Bank (FIBI)
FIBI_PAGES = {"jobsfibi": "הבנק הבינלאומי", "jobsmataf": "מת\"ף - הבנק הבינלאומי"}


def scan_fibi(ctx, url, st):
    """fibi.co.il jobs pages: an index of '#section_<id>' links; each section holds one job's full text."""
    st.method = "הבנק הבינלאומי - המשרות שבעמודי המשרות"
    for page, company in FIBI_PAGES.items():
        page_url = f"https://www.fibi.co.il/private/general/about/jobs/{page}/"
        try:
            soup = BeautifulSoup(ctx.http.get_text(page_url), "lxml")
        except FetchError as e:
            st.partial(f"{page}: {e}")
            continue
        for a in soup.select('ul.article-references a[href^="#section_"]'):
            title, sid = a.get_text(" ", strip=True), a["href"][1:]
            if not rules.is_potential(title):
                continue
            section = soup.find(id=sid)
            if section is None:
                continue
            job_url = f"{page_url}?job={sid.replace('section_', '')}#{sid}"
            if not ctx.first_time(job_url):
                continue
            ctx.add(RawJob(title=title, company=company, source=company, url=job_url,
                           description=section.get_text("\n", strip=True), israeli_context=True,
                           listing_url=st.url))


READERS = [
    (re.compile(r"elbitsystemscareer\.com", re.I), "Elbit Systems", scan_elbit),
    (ORACLE_SITE_RE, "בנק דיסקונט", scan_oracle),
    (re.compile(r"hot\.net\.il/heb/careersearch", re.I), "HOT", scan_hot),
    (re.compile(r"555\.co\.il/about/career", re.I), "ביטוח ישיר", scan_555),
    (re.compile(r"fibi\.co\.il/private/general/about/jobs", re.I), "הבנק הבינלאומי", scan_fibi),
]


def reader_for(url):
    return next(((site, fn) for rx, site, fn in READERS if rx.search(url or "")), None)
