"""Generic crawler for any career page / job board / single job page (incl. user-supplied links)."""
import re
from urllib.parse import urljoin, urlparse, quote_plus

from bs4 import BeautifulSoup

from .. import config as C
from .. import dates, rules
from ..models import RawJob
from ..net import FetchError
from ..textutil import find_jsonld_jobposting, html_to_text, jsonld_location, main_content_text, site_name
from . import ats, company_sites, israeli_boards

SECRET_TLV_NAME = "Secret Tel Aviv"
SECRET_TLV_URL = "https://jobs.secrettelaviv.com/"
SECRET_TLV_MAX_PAGES = 12
JOB_HREF_RE = re.compile(r"job|career|position|opening|vacanc|משרה|misra|apply|/j/|/o/|/p/|jid|jobid|/\d{4,}", re.I)
ATS_URL_RE = re.compile(r"https?:(?://|\\/\\/)[\w.-]*(?:greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|"
                        r"smartrecruiters\.com)[^\s\"'<>)]*", re.I)
ATS_LINK_RE = re.compile(r"greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|smartrecruiters\.com|comeet\.com/jobs", re.I)
# a link to one specific job (has an id / uuid / job-name slug) - not a menu link like "Teams" or "Search"
JOB_DETAIL_HREF_RE = re.compile(
    r"\d{4,}|[0-9a-f]{8}-[0-9a-f]{4}|[0-9A-F]{2}\.[0-9A-F]{3}|"
    r"/(?:jobs?|positions?|careers?|open-positions|misra|details|vacancies)/(?!(?:results|search|teams?|locations?|"
    r"students?|all|about|benefits|life|culture|faq)\b)[^/?#]{6,}", re.I)
DATE_TEXT_RE = re.compile(r"(?:פורסם|עודכן|posted|updated|published|date posted)\s*:?\s*"
                          r"((?:לפני\s+)?[\w\s/.,\-]{2,25}?)(?:\n|$|\|)", re.I)


LOCATION_LABEL_RE = re.compile(r"^(?:job location|work location|locations?|office location|city|"
                               r"מיקום המשרה|מיקום|אזור|עיר)\s*[:：]\s*(.*)$", re.I)
DATE_LABEL_RE = re.compile(r"^(?:date posted|posted on|posted date|posting date|publish(?:ed)? date|published|"
                           r"date|posted|תאריך פרסום|תאריך|פורסם)\s*[:：]\s*(.*)$", re.I)


def _labeled_fields(html):
    """Location / date written on the page as labeled fields ("Location: Columbus, OH, US", "Date: Sep 24, 2026").

    The value may sit on the same line or on the next non-empty line (common in career-site templates)."""
    text = BeautifulSoup(html, "lxml").get_text("\n").replace("\xa0", " ")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    location, posted = "", ""
    for i, line in enumerate(lines):
        if len(line) > 90:
            continue
        for rx, kind in ((LOCATION_LABEL_RE, "location"), (DATE_LABEL_RE, "date")):
            m = rx.match(line)
            if not m:
                continue
            value = m.group(1).strip() or (lines[i + 1] if i + 1 < len(lines) else "")
            if not 2 <= len(value) <= 80:
                continue
            if kind == "location" and not location:
                # "חיפה | משרה מלאה" / "כפר סבא | היברידי" -> keep the place, drop job-type details
                location = re.split(r"\s*[|•·]\s*", value)[0].strip()
            elif kind == "date" and not posted and dates.parse_date(value):
                posted = value
    return location, posted


def _job_from_page(url, html, fallback_title="", site=""):
    """Read the job the usual way, then fill a missing location / date from labeled fields on the page."""
    job = _job_from_page_base(url, html, fallback_title, site)
    if not job.get("location") or not (job.get("posted") or job.get("updated")):
        location, posted = _labeled_fields(html)
        if not job.get("location") and location:
            job["location"] = location
        if not (job.get("posted") or job.get("updated")) and posted:
            job["posted"] = posted
    return job


def _job_from_page_base(url, html, fallback_title="", site=""):
    """Extract a single job from its own page. Prefers schema.org JobPosting, else main content."""
    soup = BeautifulSoup(html, "lxml")
    if "jobmaster.co.il" in urlparse(url).netloc and soup.select_one(".article__jobBody"):
        head = soup.select_one(".jobHead__text__titleAndCompName")
        comp = soup.select_one(".CompanyNameLink, .jobHead__text__moreJobs a")
        body = soup.select_one(".article__jobBody")
        for junk in body.select(".jobsCategories, .jobBtnContainer"):
            junk.decompose()
        info = soup.select_one(".jobHead__text__moreInfo")
        m = re.search(r"פורסם\s+[^\n|]{2,20}?(?:ימים|יום|שעות|שעה|שבוע|שבועות|חודש|אתמול|היום)",
                      info.get_text(" ", strip=True) if info else "")
        return {"title": head.get_text(" ", strip=True) if head else fallback_title,
                "company": re.sub(r"^מעבר למשרות נוספות\s*", "", comp.get_text(" ", strip=True)) if comp else "",
                "description": body.get_text("\n", strip=True), "location": "",
                "posted": m.group(0) if m else "", "updated": ""}
    jp = find_jsonld_jobposting(soup)
    if jp:
        org = jp.get("hiringOrganization") or {}
        company = org.get("name", "") if isinstance(org, dict) else str(org)
        description = html_to_text(jp.get("description", ""))
        # some boards put only the description in JSON-LD; their full text (incl. requirements) is on the page
        host = urlparse(url).netloc
        if "drushim.co.il" in host:
            description = israeli_boards._drushim_description(html) or description
        elif "jobmaster.co.il" in host:
            body = soup.select_one(".article__jobBody")
            if body:
                for junk in body.select(".jobsCategories, .jobBtnContainer"):
                    junk.decompose()
                description = body.get_text("\n", strip=True)
        return {"title": html_to_text(jp.get("title", "")) or fallback_title, "company": company,
                "description": description, "location": jsonld_location(jp),
                "posted": jp.get("datePosted", ""), "updated": jp.get("dateModified", "")}
    h1 = soup.select_one("h1")
    og_site = soup.select_one('meta[property="og:site_name"]')
    title = fallback_title or (h1.get_text(" ", strip=True) if h1 else "")
    page_text = soup.get_text("\n", strip=True)
    m = DATE_TEXT_RE.search(page_text)
    return {"title": title, "company": og_site.get("content", "") if og_site else "",
            "description": main_content_text(soup), "location": "", "posted": m.group(1) if m else "",
            "updated": ""}


def crawl(ctx, url, method="סריקה כללית של עמוד (HTML / JSON-LD)", site=None, israeli_context=None):
    http = ctx.http
    site = site or site_name(url)
    if israeli_context is None:
        israeli_context = bool(re.search(r"\.co\.il|\.org\.il", urlparse(url).netloc))
    # Known ATS -> use its API instead of scraping the rendered page
    parsed = ats.parse_ats_url(url)
    if parsed:
        kind, slug = parsed
        ctx.new_boards.append((kind, slug, "", url))
        ats.scan_board(ctx, kind, slug)
        return
    if ats.COMEET_PAGE_RE.search(url):
        ctx.new_boards.append(("comeet", ats.COMEET_PAGE_RE.search(url).group(0), "", url))
        ats.scan_comeet(ctx, url)
        return
    wd = ats.workday_base(url)
    if wd:
        ctx.new_boards.append(("workday", wd, "", url))
        ats.scan_workday(ctx, wd)
        return
    jv = re.search(r"jobs\.jobvite\.com/(?:careers/)?([\w-]+)", url)
    if jv:  # the search page is rendered in JavaScript; the plain job list is not
        url = f"https://jobs.jobvite.com/{jv.group(1)}/jobs"
    reader = company_sites.reader_for(url)
    if reader:  # a company site with its own job feed / API (Elbit, Discount, HOT, 555, FIBI)
        st = ctx.status(url, reader[0], method)
        if http.out_of_time():
            st.fail("לא נסרק - הסתיים זמן הסריקה", "חלקי")
            return
        reader[1](ctx, url, st)
        return

    st = ctx.status(url, site, method)
    if http.out_of_time():
        st.fail("לא נסרק - הסתיים זמן הסריקה", "חלקי")
        return
    try:
        html = http.get_text(url)
    except FetchError as e:
        st.fail(str(e), "לא נגיש" if e.status in (401, 403, 404) else "נכשל")
        return
    soup = BeautifulSoup(html, "lxml")

    # 0) Adam Total job board (Israeli recruiting system): every job, with its full text, is on one page
    if "adamtotal.co.il" in urlparse(url).netloc:
        _scan_adamtotal(ctx, url, soup, site, st)
        return

    # 1) ATS boards referenced anywhere in the page (links, iframes, widget scripts, embedded JSON).
    #    Checked first: a careers page may carry JSON-LD for one job while the ATS holds all of them.
    embedded = set()
    for m in ATS_URL_RE.finditer(html):
        p = ats.parse_ats_url(m.group(0).replace("\\/", "/"))
        if p:
            embedded.add(p)
    for kind, slug in embedded:
        ctx.new_boards.append((kind, slug, "", url))
        ats.scan_board(ctx, kind, slug)
    for ckind, value in ats.find_comeet(html):
        ctx.new_boards.append(("comeet" if ckind == "page" else "comeet_api", value, "", url))
        ats.scan_comeet(ctx, value, ckind)
        embedded.add(("comeet", value))
    for base in {ats.workday_base(m.group(0)) for m in ats.WORKDAY_RE.finditer(html)} - {None}:
        ctx.new_boards.append(("workday", base, "", url))
        ats.scan_workday(ctx, base)
        embedded.add(("workday", base))

    #    The recruiting system already returned every job with clean data - following the page's own
    #    links would only create duplicates.
    if embedded:
        st.method += " → " + ", ".join(sorted({k for k, _ in embedded})) + " (נסרק דרך מערכת הגיוס)"
        return

    # 2) the link itself is a single job page
    if find_jsonld_jobposting(soup) or ("jobmaster.co.il" in url and soup.select_one(".article__jobBody")):
        if ctx.first_time(url):
            _emit(ctx, url, _job_from_page(url, html, site=site), site, israeli_context, st)
        return

    # 3) listing page -> follow links whose text looks like a relevant job title
    base_host = urlparse(url).netloc
    links, job_like = [], 0
    for a in soup.select("a[href]"):
        text = a.get_text(" ", strip=True) or a.get("title", "") or a.get("aria-label", "")
        href = urljoin(url, a["href"]).split("#")[0]
        if not text or len(text) > 160 or href == url or not href.startswith("http"):
            continue
        host = urlparse(href).netloc
        if host != base_host and not ATS_LINK_RE.search(host):
            continue
        if not JOB_HREF_RE.search(href):
            continue
        if JOB_DETAIL_HREF_RE.search(urlparse(href).path + "?" + urlparse(href).query):
            job_like += 1
        if rules.is_potential(text):
            links.append((href, text))
    links = list(dict(links).items())[:C.GENERIC_MAX_DETAIL_PER_PAGE]
    if not links and job_like >= 2:
        st.notes.append("אין בעמוד משרות רלוונטיות כרגע")
    elif not links:
        st.partial("לא נמצאו משרות בעמוד - העמוד נטען ב-JavaScript ואין בו מערכת גיוס מוכרת")
    fails = 0
    for href, text in links:
        if not ctx.first_time(href):
            continue
        try:
            jhtml = http.get_text(href)
        except FetchError:
            fails += 1
            continue
        _emit(ctx, href, _job_from_page(href, jhtml, fallback_title=text, site=site), site, israeli_context, st)
    if fails:
        st.partial(f"{fails} עמודי משרה לא נטענו")


ADAMTOTAL_MAX_PAGES = 20
ADAMTOTAL_PAGE_RE = re.compile(r"[?&]page=(\d+)")


def _adamtotal_pages(ctx, url, soup, st):
    """The board's first page plus every further page it links to ("?page=2&token=...")."""
    pages, seen, queue = [soup], {1}, [soup]
    while queue and len(pages) < ADAMTOTAL_MAX_PAGES:
        cur = queue.pop(0)
        for a in cur.select('a[href*="page="]'):
            m = ADAMTOTAL_PAGE_RE.search(a["href"])
            if not m or int(m.group(1)) in seen:
                continue
            seen.add(int(m.group(1)))
            try:
                nxt = BeautifulSoup(ctx.http.get_text(urljoin(url, a["href"])), "lxml")
            except FetchError as e:
                st.partial(f"עמוד {m.group(1)} לא נטען: {e}")
                continue
            pages.append(nxt)
            queue.append(nxt)
    return pages


def _scan_adamtotal(ctx, url, soup, site, st):
    """career.adamtotal.co.il: job cards with title, area and the full description (no posting date)."""
    logo = soup.select_one(".job-card-logo img[alt]")
    company = re.sub(r"^לוגו\s+", "", logo["alt"]).split(",")[0].strip() if logo else ""
    company = company or site
    cards = [c for page in _adamtotal_pages(ctx, url, soup, st) for c in page.select("article.job-card")]
    if not cards:
        st.partial("לא נמצאו משרות בעמוד Adam Total")
    for card in cards:
        title = (card.get("data-job-title") or "").replace("\\", "/").strip()
        link = card.select_one("a.job-detail-link[href]")
        desc = card.select_one(".description-text")
        if not title or not link or not rules.is_potential(title):
            continue
        job_url = urljoin(url, link["href"])
        if not ctx.first_time(job_url):
            continue
        place = card.select_one(".job-meta .fa-map-marker-alt")
        location = place.parent.get_text(" ", strip=True) if place else ""
        ctx.saw_company(company, site)
        ctx.add(RawJob(title=title, company=company, source=site, url=job_url,
                       description=desc.get_text("\n", strip=True) if desc else "", location=location,
                       israeli_context=True, listing_url=st.url))


def _emit(ctx, url, job, site, israeli_context, st):
    if not job.get("description"):
        st.partial("עמוד משרה ללא תיאור")
        return
    ctx.saw_company(job.get("company"), site)
    ctx.add(RawJob(title=job["title"], company=job.get("company", ""), source=site, url=url,
                   description=job["description"], location=job.get("location", ""),
                   posted_raw=job.get("posted", ""), updated_raw=job.get("updated", ""),
                   israeli_context=israeli_context, listing_url=st.url))


def scan_secret_tlv(ctx):
    """Secret Tel Aviv job board: a paged HTML list; each card holds the company, area and date."""
    http = ctx.http
    st = ctx.status(SECRET_TLV_URL, SECRET_TLV_NAME, "סריקת לוח (HTML) + עמוד משרה (JSON-LD)")
    if http.out_of_time():
        st.fail("לא נסרק - הסתיים זמן הסריקה", "חלקי")
        return
    cards = {}
    for page in range(1, SECRET_TLV_MAX_PAGES + 1):
        try:
            html = http.get_text(SECRET_TLV_URL + (f"page/{page}/" if page > 1 else ""))
        except FetchError as e:
            (st.fail(str(e)) if page == 1 else st.partial(f"עצירה בעמוד {page}: {e}"))
            break
        found = 0
        for row in BeautifulSoup(html, "lxml").select(".wpjb-grid-row"):
            a = row.select_one(".wpjb-col-title a[href]")
            if not a or a["href"] in cards:
                continue
            found += 1
            company = row.select_one(".wpjb-col-title .wpjb-sub")
            location = row.select_one(".wpjb-col-location .wpjb-glyphs")
            cards[a["href"]] = (a.get_text(" ", strip=True), company.get_text(" ", strip=True) if company else "",
                                location.get_text(" ", strip=True) if location else "")
        if not found:
            break
    fails = 0
    for href, (title, company, location) in cards.items():
        if not rules.is_potential(title) or not ctx.first_time(href):
            continue
        try:
            jhtml = http.get_text(href)
        except FetchError:
            fails += 1
            continue
        job = _job_from_page(href, jhtml, fallback_title=title, site=SECRET_TLV_NAME)
        company = company or job.get("company", "")
        ctx.saw_company(company, SECRET_TLV_NAME)
        ctx.add(RawJob(title=title, company=company, source=SECRET_TLV_NAME, url=href,
                       description=job.get("description", ""), location=location or job.get("location", ""),
                       posted_raw=job.get("posted", ""), updated_raw=job.get("updated", ""),
                       israeli_context=True, listing_url=st.url))
    if fails:
        st.partial(f"{fails} עמודי משרה לא נטענו")


def scan_generic_boards(ctx):
    for name, template in C.GENERIC_BOARDS:
        for q in C.GENERIC_BOARD_QUERIES:
            crawl(ctx, template.format(q=quote_plus(q)), method="חיפוש באתר דרושים (HTML) + עמוד משרה",
                  site=name, israeli_context=True)
