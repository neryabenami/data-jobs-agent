"""English job descriptions of data-analyst roles found on LinkedIn, kept for the english-teacher app.

Every run adds the day's LinkedIn jobs whose title is a data / BI / product / business analyst role and whose
description is written in English. The app's daily words job (english-teacher, tools/add-data-words.mjs) reads
data/jd_corpus.json from this public repository and picks the "data world" words out of it.
Only the description text is kept (no URLs or personal details), for KEEP_DAYS days, at most MAX_JOBS jobs.
"""
import json
import os
import re
from datetime import date, timedelta

from . import config as C

FILE = os.path.join(C.DATA_DIR, "jd_corpus.json")
KEEP_DAYS = 60
MAX_JOBS = 400
MAX_CHARS = 8000

ROLE_RE = re.compile(r"(?i)\banaly(?:st|sts|tics)\b|\bbusiness intelligence\b|\bbi\b")
# analyst roles that are not about data (their ads teach other vocabulary)
NOT_DATA_RE = re.compile(r"(?i)\b(?:financial|finance|credit|investment|equity|security|cyber|soc|threat|malware|"
                         r"legal|compliance|aml|fraud investigat\w*|intelligence officer|qa|test)\b")
LATIN_RE = re.compile(r"[A-Za-z]")
HEBREW_RE = re.compile(r"[\u0590-\u05FF]")


def is_english(text):
    latin, hebrew = len(LATIN_RE.findall(text)), len(HEBREW_RE.findall(text))
    return latin > 200 and hebrew < latin * 0.02


def wanted(raw):
    return (raw.source == "LinkedIn" and ROLE_RE.search(raw.title or "") and not NOT_DATA_RE.search(raw.title or "")
            and is_english(raw.description or ""))


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"jobs": []}


def update(raw_jobs, today: date):
    """Add today's English data-analyst descriptions; drop old ones. Returns how many were added."""
    corpus = load()
    jobs = {j["id"]: j for j in corpus.get("jobs", [])}
    added = 0
    for raw in raw_jobs:
        if not wanted(raw):
            continue
        jid = raw.job_id or raw.url
        text = re.sub(r"\n{3,}", "\n\n", raw.description.strip())[:MAX_CHARS]
        if jid in jobs:
            jobs[jid]["text"] = text
            continue
        jobs[jid] = {"id": jid, "title": raw.title.strip(), "company": raw.company.strip(),
                     "seen": today.isoformat(), "text": text}
        added += 1
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    kept = sorted((j for j in jobs.values() if j["seen"] >= cutoff), key=lambda j: j["seen"], reverse=True)[:MAX_JOBS]
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump({"updated": today.isoformat(), "jobs": kept}, f, ensure_ascii=False, indent=0)
    return added
