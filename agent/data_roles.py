"""The second search: "data" roles (BI / SQL / ETL / data engineering ...), configured in config/data_roles.yaml.

Rule based (no language model):
  family   - the job title must match one of the families' title variants (the longest match wins)
  filters  - senior words, years required above the family's ceiling, "junior only" families,
             at least one data tool in the description
  score    - base, minus blockers / learnable gaps that are requirements, plus known tools, plus finance bonus
"""
import os
import re
from dataclasses import dataclass, field
from datetime import date

import yaml

from .textutil import norm, norm_he_gender

CONFIG_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "data_roles.yaml")

with open(CONFIG_FILE, encoding="utf-8") as _f:
    CFG = yaml.safe_load(_f)

FAMILIES = CFG["families"]
SCORING = CFG["scoring"]
PROFILE = CFG["profile"]
BOARD_QUERIES = list(CFG.get("board_queries") or [])

# ----------------------------------------------------------------------------- tool patterns
# Each tool name used in the YAML -> how it is found in a description (case-insensitive).
# A name without an entry here is matched as a whole word.
_W = r"(?<![a-zא-ת])"   # word start
_E = r"(?![a-zא-ת])"    # word end
TOOL_PATTERNS = {
    "SQL": _W + r"(?:t-|pl/|ms|my|postgre)?sql" + _E,
    "BI": _W + r"bi" + _E + r"|business intelligence|בינה עסקית",
    "DWH": _W + r"dwh" + _E + r"|data\s?-?warehous\w*|מחסני?\s?(?:ה)?נתונים",
    "ETL": _W + r"(?:etl|elt)" + _E,
    "Power BI": r"power\s?-?bi",
    "Tableau": _W + r"tableau" + _E,
    "DAX": _W + r"dax" + _E,
    "Excel": _W + r"excel" + _E + r"|אקסל",
    "Stored Procedures": r"stored\s+procedures?|פרוצדורות",
    "Data Quality": r"data\s+quality|איכות\s+(?:ה)?נתונים",
    "SSIS": _W + r"ssis" + _E,
    "Junior": _W + r"junior" + _E,
    "ג׳וניור": r"ג['׳]וניור",
    "Entry level": r"entry[\s-]level",
    "Scala": _W + r"scala" + _E,
    "Java": _W + r"java" + _E,
    "Spark": _W + r"(?:py)?spark" + _E,
    "Kafka": _W + r"kafka" + _E,
    "Kubernetes": _W + r"(?:kubernetes|k8s)" + _E,
    "Terraform": _W + r"terraform" + _E,
    "Airflow": _W + r"airflow" + _E,
    "Python ברמה גבוהה": (r"(?:strong|advanced|expert|extensive|excellent|deep|solid)\s+(?:[\w-]+\s+){0,2}python|"
                          r"python\s+(?:expert|expertise)|(?:python|פייתון)\s+ברמה\s+גבוהה|"
                          r"שליטה\s+(?:מלאה|גבוהה)\s+ב-?(?:python|פייתון)"),
    "ניסיון בפיתוח תוכנה": (r"software\s+(?:development|engineering)\s+experience|"
                            r"experience\s+(?:in|with|as)\s+(?:a\s+)?software\s+(?:development|engineer\w*)|"
                            r"ניסיון\s+(?:ב|כ)?(?:פיתוח\s+תוכנה|מפתח\s+תוכנה)"),
    "dbt": _W + r"dbt" + _E,
    "BigQuery": r"big\s?query",
    "Snowflake": _W + r"snowflake" + _E,
    "Python בסיסי": _W + r"python" + _E + r"|פייתון",
}


def _tool_re(name):
    pat = TOOL_PATTERNS.get(name) or (_W + re.escape(name.lower()) + _E)
    return re.compile(pat, re.I)


BLOCKERS = [(n, _tool_re(n)) for n in SCORING["blockers_if_required"]]
LEARNABLE = [(n, _tool_re(n)) for n in SCORING["learnable_gaps"]]
PLUS = [(n, _tool_re(n)) for n in SCORING["plus"]]
REQUIRED_TOOLS = [(n, _tool_re(n)) for n in CFG["filters"]["required_data_tools"]]

# ----------------------------------------------------------------------------- titles
_HE_FEM = [("מפתחת", "מפתח"), ("מהנדסת", "מהנדס"), ("מיישמת", "מיישם"), ("בקרית", "בקר"), ("מנהלת", "מנהל")]
_SENIOR_STRIP = re.compile(r"\b(?:sr|snr|jr|senior|junior|lead|principal|staff|mid|mid level|entry level|head)\b")


def norm_title(t):
    t = norm_he_gender(t or "")
    for fem, masc in _HE_FEM:
        t = re.sub(fem + r"(?![א-ת])", masc, t)
    t = norm(t)
    t = _SENIOR_STRIP.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _phrases_re(phrases):
    normed = sorted({norm_title(p) for p in phrases if norm_title(p)}, key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(p) for p in normed) + r")(?!\w)")


FAMILY_RES = {k: _phrases_re(f["titles"]) for k, f in FAMILIES.items()}


def family_of(title):
    """The family whose title variant matches the title (the longest matching variant wins), or None."""
    t = norm_title(title)
    best, best_len = None, 0
    for k, rx in FAMILY_RES.items():
        for m in rx.finditer(t):
            if len(m.group(0)) > best_len:
                best, best_len = k, len(m.group(0))
    return best


def _senior_re(words):
    parts = []
    for w in words:
        w = norm(w)
        if re.search(r"[א-ת]", w):
            parts.append(re.escape(w) + r"(?:ה|ת|ים|ות)?")
        else:
            parts.append(re.escape(w))
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)")


SENIOR_RE = _senior_re(CFG["filters"]["senior_words"])


def is_senior_title(title):
    return bool(SENIOR_RE.search(norm(norm_he_gender(title or ""))))


# ----------------------------------------------------------------------------- years
def _months_between(a, b):
    return (b.year - a.year) * 12 + (b.month - a.month)


def _ym(v):
    m = re.match(r"^\s*(\d{4})-(\d{1,2})", str(v or ""))
    return date(int(m.group(1)), int(m.group(2)), 1) if m else None


def total_years(today):
    """Years per role in the profile, counted up to `today`."""
    out = {}
    for e in PROFILE["experience"]:
        start, end = _ym(e.get("start")), _ym(e.get("end")) or today
        if start:
            out[e["role"]] = out.get(e["role"], 0) + max(0, _months_between(start, end)) / 12
    return out


def relevant_years(family, today):
    w = CFG["weights"]
    return sum(y * (w.get(role) or {}).get(family, 0) for role, y in total_years(today).items())


def ceiling(family, today):
    return relevant_years(family, today) + float(PROFILE.get("margin_years", 1))


_NUM_WORDS = {"שנה": 1, "שנתיים": 2, "שלוש": 3, "שלושה": 3, "ארבע": 4, "ארבעה": 4, "חמש": 5, "חמישה": 5,
              "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_YEARS_RES = [
    re.compile(r"(\d{1,2})\s*(?:-|–|to|עד)\s*\d{1,2}\s*\+?\s*(?:years?|yrs?|שנים|שנות)", re.I),
    re.compile(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I),
    re.compile(r"(\d{1,2})\s*\+?\s*(?:שנות|שנים)"),
    re.compile(r"(?:ניסיון\s+של|לפחות|מינימום)\s*(\d{1,2})\s*שנ"),
    re.compile(r"(?<![א-ת])(שנתיים|שלוש|שלושה|ארבע|ארבעה|חמש|חמישה)\s+(?:שנות|שנים)"),
    re.compile(r"ניסיון\s+(?:של\s+)?(?:לפחות\s+)?(שנתיים|שנה)(?![א-ת])"),
    re.compile(r"(?<![א-ת])(שנת)\s+ניסיון"),
    re.compile(r"\b(one|two|three|four|five|six)\s*\+?\s*years?", re.I),
]
_EXPERIENCE_WORD = re.compile(r"experience|ניסיון|background", re.I)


def min_years(description):
    """The smallest number of years of experience the description asks for, or None when none is stated."""
    text = description or ""
    found = []
    for rx in _YEARS_RES:
        for m in rx.finditer(text):
            window = text[max(0, m.start() - 80): m.end() + 80]
            if not _EXPERIENCE_WORD.search(window):
                continue  # "founded 10 years ago" is not a requirement
            v = m.group(1)
            n = 1 if v == "שנת" else (_NUM_WORDS.get(v.lower()) if not v.isdigit() else int(v))
            if n is not None and 0 < n <= 15:
                found.append(n)
    return min(found) if found else None


_JUNIOR_RE = re.compile(r"(?<![a-z])junior(?![a-z])|entry[\s-]level|ג['׳]וניור|ללא\s+ניסיון|no (?:prior )?experience",
                        re.I)


def is_junior_job(title, description, years):
    if _JUNIOR_RE.search(title or "") or _JUNIOR_RE.search(description or ""):
        return True
    return years is not None and years <= CFG.get("junior_max_years", 2)


# ----------------------------------------------------------------------------- requirement vs advantage
_ADV_WORD = re.compile(r"advantage|nice[\s-]to[\s-]have|(?<![a-z])plus(?![a-z])|bonus|preferred|desirable|"
                       r"יתרון|יתרונות|רצוי", re.I)
_REQ_HEADER = re.compile(r"requirement|qualification|must[\s-]have|what you.?ll need|what we.?re looking for|"
                         r"you have|you bring|about you|responsibilit|what you.?ll do|the role|דרישות|כישורים|"
                         r"תיאור\s+(?:ה)?תפקיד|תחומי\s+אחריות|מה\s+(?:את|אתה|את/ה)", re.I)


def _segments(description):
    """[(text, is_advantage)] - a line is an advantage if it says so, or sits under an 'advantages' heading."""
    out, in_adv = [], False
    for line in re.split(r"\n+", description or ""):
        line = line.strip()
        if not line:
            continue
        short = len(line) <= 60
        if short and _ADV_WORD.search(line):
            in_adv = True
            out.append((line, True))
            continue
        if short and _REQ_HEADER.search(line):
            in_adv = False
        for sent in re.split(r"(?<=[.;])\s+", line):
            out.append((sent, in_adv or bool(_ADV_WORD.search(sent))))
    return out


def _found(items, segments):
    """Names of the tools that appear in a requirement line ("required") and only in advantage lines ("advantage")."""
    required, advantage = [], []
    for name, rx in items:
        hits = [adv for text, adv in segments if rx.search(text)]
        if not hits:
            continue
        (advantage if all(hits) else required).append(name)
    return required, advantage


# ----------------------------------------------------------------------------- evaluation
@dataclass
class DataMatch:
    family: str
    family_name: str
    years: object                 # min years asked (int) or None
    ceiling: float
    score: int = 0                # before the finance bonus
    blockers: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    plus: list = field(default_factory=list)

    def missing(self):
        parts = []
        if self.blockers:
            parts.append("חוסם: " + ", ".join(self.blockers))
        if self.gaps:
            parts.append("ללמוד: " + ", ".join(self.gaps))
        return "; ".join(parts)

    def reason(self):
        bits = [f"משפחה: {self.family_name}"]
        if self.plus:
            bits.append("כלים מוכרים: " + ", ".join(self.plus[:6]))
        bits.append(f"ניסיון נדרש: {self.years}" if self.years is not None else "ניסיון נדרש לא צוין")
        bits.append(f"תקרה: {self.ceiling:.1f}")
        return "; ".join(bits)


def category(score):
    if score >= SCORING["apply"]:
        return "להגיש"
    if score >= SCORING["stretch"]:
        return "מתיחה"
    return "לדלג"


def match(title, description, today):
    """Stages 1-4 of the data search (title, seniority, years, data tool, score).

    Returns (DataMatch, "") or (None, rejection reason). Location and date are checked by the pipeline.
    """
    fam = family_of(title)
    if not fam:
        return None, "דאטה: הכותרת לא שייכת לאף משפחה"
    rel = relevant_years(fam, today)
    if is_senior_title(title) and rel < float(PROFILE.get("senior_unlock_years", 5)):
        return None, "דאטה: כותרת בכירה"
    if not description or len(description) < 80:
        return None, "דאטה: תיאור משרה מלא לא זמין"
    if not any(rx.search(description) for _, rx in REQUIRED_TOOLS):
        return None, "דאטה: אין כלי דאטה בתיאור"
    years = min_years(description)
    ceil = ceiling(fam, today)
    if FAMILIES[fam].get("search") == "junior_only":
        # junior jobs are fair game up to the junior limit even when the weighted ceiling is lower
        ceil = max(ceil, float(CFG.get("junior_max_years", 2)))
    if years is not None and years > ceil:
        return None, "דאטה: שנות ניסיון מעל התקרה"
    if FAMILIES[fam].get("search") == "junior_only" and not is_junior_job(title, description, years):
        return None, "דאטה: משפחה לג'וניור בלבד"

    segs = _segments(description)
    blockers, _ = _found(BLOCKERS, segs)
    gaps, _ = _found(LEARNABLE, segs)
    if "Python ברמה גבוהה" in blockers and "Python בסיסי" in gaps:
        gaps.remove("Python בסיסי")
    plus = [n for n, rx in PLUS if rx.search(description) or rx.search(title)]
    score = (SCORING["base"] - SCORING["blocker_penalty"] * len(blockers) - SCORING["learnable_penalty"] * len(gaps)
             + min(SCORING["plus_max"], SCORING["plus_points"] * len(plus)))
    return DataMatch(family=fam, family_name=FAMILIES[fam]["name"], years=years, ceiling=ceil, score=score,
                     blockers=blockers, gaps=gaps, plus=plus), ""


def is_wanted_title(title):
    return family_of(title) is not None
