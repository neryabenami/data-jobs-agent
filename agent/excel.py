"""Section 11: the .xlsx report - 4 sheets: new / cumulative for the analyst search and for the data-roles search."""
import os

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

SHEETS = ["חדשות אנליסט", "מצטבר אנליסט", "חדשות דאטה", "מצטבר דאטה"]
JOB_HEADERS = ["תפקיד", "סוג חברה", "חברה", "מקור", "מיקום", "ניסיון", "סיבה להתאמה", "קישור ישיר למשרה",
               "תאריך פרסום המשרה"]
JOB_WIDTHS = [38, 20, 24, 18, 24, 22, 60, 55, 22]
LINK_COL = JOB_HEADERS.index("קישור ישיר למשרה") + 1
# data-roles sheets: score first, then the same columns, plus what is missing
DATA_HEADERS = ["תפקיד", "ציון", "קטגוריה", "משפחה", "סוג חברה", "חברה", "מקור", "מיקום", "ניסיון",
                "סיבה להתאמה", "מה חסר", "קישור ישיר למשרה", "תאריך פרסום המשרה"]
DATA_WIDTHS = [38, 8, 11, 18, 20, 24, 18, 24, 22, 60, 40, 55, 22]
CATEGORY_FILL = {"להגיש": "E2EFDA", "מתיחה": "FFF2CC"}

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
LINK_FONT = Font(color="0563C1", underline="single")
THIN = Border(bottom=Side(style="thin", color="D9D9D9"))


def _sheet(ws, headers, widths, freeze="A2"):
    ws.sheet_view.rightToLeft = True
    ws.append(headers)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
        c = ws.cell(row=1, column=i)
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.freeze_panes = freeze
    ws.row_dimensions[1].height = 30


def _jobs(ws, jobs, data=False):
    # the first columns stay in view when scrolling sideways; the header row stays when scrolling down
    headers = DATA_HEADERS if data else JOB_HEADERS
    _sheet(ws, headers, DATA_WIDTHS if data else JOB_WIDTHS, freeze="D2" if data else "C2")
    link_col = headers.index("קישור ישיר למשרה") + 1
    for j in jobs:
        if data:
            ws.append([j.title, j.score, j.category, j.family, j.company_type, j.company, j.source, j.location,
                       j.experience, j.reason, j.missing, j.url, j.date_display])
        else:
            ws.append([j.title, j.company_type, j.company, j.source, j.location, j.experience, j.reason, j.url,
                       j.date_display])
        r = ws.max_row
        if data and j.category in CATEGORY_FILL:
            ws.cell(row=r, column=3).fill = PatternFill("solid", fgColor=CATEGORY_FILL[j.category])
        link = ws.cell(row=r, column=link_col)
        if j.url.startswith("http"):
            link.hyperlink, link.font = j.url, LINK_FONT
        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=r, column=col)
            # centered, one line per row: long text is clipped, never widens the row
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
            cell.border = THIN
    if ws.max_row > 1:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{ws.max_row}"


OPEN_ALL_FILL = PatternFill("solid", fgColor="1D5FA8")
OPEN_ALL_FONT = Font(bold=True, underline="single", color="FFFFFF", size=12)


OPEN_ALL_PREFIX = "🔗 לפתוח את כל"


def open_all_label(n):
    return f"{OPEN_ALL_PREFIX} {n} המשרות ב-Chrome"


def add_open_all(ws, n, link):
    """A blue row under the jobs (one empty row between) that opens all of them - see config.OPEN_LINK_SCHEME."""
    r = ws.max_row + 2
    c = ws.cell(row=r, column=1, value=open_all_label(n))
    c.hyperlink, c.font, c.fill = link, OPEN_ALL_FONT, OPEN_ALL_FILL
    c.alignment = Alignment(horizontal="right", vertical="center")
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=4)
    ws.row_dimensions[r].height = 26
    return r


def build(path, new_jobs, cumulative, data_new=(), data_cumulative=(), open_link=None):
    wb = Workbook()
    ws_new = wb.active
    ws_new.title = SHEETS[0]
    _jobs(ws_new, new_jobs)
    if open_link and new_jobs:
        add_open_all(ws_new, len(new_jobs), open_link)
    _jobs(wb.create_sheet(SHEETS[1]), cumulative)
    _jobs(wb.create_sheet(SHEETS[2]), data_new, data=True)
    _jobs(wb.create_sheet(SHEETS[3]), data_cumulative, data=True)

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    wb.save(path)
    return path


def verify(path, expected_new, expected_data_new=None):
    """Sanity check before sending (section 12.3): real xlsx, exactly the 4 sheets, row counts match."""
    wb = load_workbook(path, read_only=True)
    names = wb.sheetnames
    if names != SHEETS:
        raise ValueError(f"גליונות לא תקינים: {names}")
    # job rows only (the "open all" row under them is not a job)
    rows_new = sum(1 for row in wb[SHEETS[0]].iter_rows(min_row=2, values_only=True)
                   if row and row[0] and not str(row[0]).startswith(OPEN_ALL_PREFIX))
    if rows_new != expected_new:
        raise ValueError(f"מספר משרות חדשות בקובץ ({rows_new}) לא תואם ({expected_new})")
    if expected_data_new is not None and wb[SHEETS[2]].max_row - 1 != expected_data_new:
        raise ValueError(f"מספר משרות דאטה חדשות בקובץ ({wb[SHEETS[2]].max_row - 1}) לא תואם ({expected_data_new})")
    wb.close()
    return True
