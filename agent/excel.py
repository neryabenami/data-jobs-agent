"""Section 11: the .xlsx report with exactly 2 sheets (new jobs, cumulative list)."""
import os

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

SHEETS = ["משרות חדשות", "רשימה מצטברת"]
JOB_HEADERS = ["תפקיד", "סוג חברה", "חברה", "מקור", "מיקום", "ניסיון", "סיבה להתאמה", "קישור ישיר למשרה",
               "תאריך פרסום המשרה"]
JOB_WIDTHS = [38, 20, 24, 18, 24, 22, 60, 55, 22]
LINK_COL = JOB_HEADERS.index("קישור ישיר למשרה") + 1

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


def _jobs(ws, jobs):
    # "תפקיד" and "סוג חברה" stay in view when scrolling sideways; the header row stays when scrolling down
    _sheet(ws, JOB_HEADERS, JOB_WIDTHS, freeze="C2")
    for j in jobs:
        ws.append([j.title, j.company_type, j.company, j.source, j.location, j.experience, j.reason, j.url,
                   j.date_display])
        r = ws.max_row
        link = ws.cell(row=r, column=LINK_COL)
        if j.url.startswith("http"):
            link.hyperlink, link.font = j.url, LINK_FONT
        for col in range(1, len(JOB_HEADERS) + 1):
            cell = ws.cell(row=r, column=col)
            # centered, one line per row: long text is clipped, never widens the row
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
            cell.border = THIN
    if ws.max_row > 1:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(JOB_HEADERS))}{ws.max_row}"


def build(path, new_jobs, cumulative):
    wb = Workbook()
    ws_new = wb.active
    ws_new.title = SHEETS[0]
    _jobs(ws_new, new_jobs)
    _jobs(wb.create_sheet(SHEETS[1]), cumulative)

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    wb.save(path)
    return path


def verify(path, expected_new):
    """Sanity check before sending (section 12.3): real xlsx, exactly the 2 sheets, row counts match."""
    wb = load_workbook(path, read_only=True)
    names = wb.sheetnames
    if names != SHEETS:
        raise ValueError(f"גליונות לא תקינים: {names}")
    rows_new = wb[SHEETS[0]].max_row - 1
    if rows_new != expected_new:
        raise ValueError(f"מספר משרות חדשות בקובץ ({rows_new}) לא תואם ({expected_new})")
    wb.close()
    return True
