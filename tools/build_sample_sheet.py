"""Build an importable .xlsx with every tab, header, dropdown and seed row the code expects.

  python tools/build_sample_sheet.py --companies-from "n8n - Switch.xlsx" --out ~/Documents/job-switch-hub-sample.xlsx
Keep the output out of git: it contains your company list and, later, recruiter data.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import openpyxl
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from worker.jobhub import init_sheets, schema, store  # noqa: E402

HEAD_FILL = PatternFill("solid", fgColor="DDE7F7")
HINTS = {
    "Resume": {"text": "OPTIONAL fallback only. The resume is normally read from Config > resumeUrl."},
    "SearchProfiles": {"companiesTab": "Name of a tab with the companies for this search. Blank = any company.",
                       "maxScore": "Blank = 100. Only scores between minScore and maxScore go to Telegram.",
                       "geoId": "Optional LinkedIn geoId; overrides location."},
    "Contacts": {"linkedinUrl": "Paste a recruiter's LinkedIn URL; enrichment fills the rest.",
                 "linkedinCompanyId": "CompanyID from the company tab (optional)."},
}


def read_companies(path: str) -> list[list]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = []
    for r in list(wb["Companies"].iter_rows(values_only=True))[1:]:
        if not r or not r[0]:
            continue
        name, cid, _bucket, active, notes = (list(r) + [None] * 5)[:5]
        out.append([name, int(cid) if str(cid).strip().isdigit() else cid,
                    "FALSE" if str(active).strip().upper() in ("FALSE", "0", "N", "NO") else "TRUE", notes or ""])
    return out


def sheet(wb, title: str, headers: list[str], rows: list[list], widths: dict | None = None):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), HEAD_FILL
        hint = HINTS.get(title, {}).get(c.value)
        if hint:
            c.comment = Comment(hint, "job-switch-hub")
    ws.freeze_panes = "A2"
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(h, max(14, min(36, len(h) + 6)))
    return ws


def dropdown(ws, header: str, options: list[str]):
    col = get_column_letter([c.value for c in ws[1]].index(header) + 1)
    dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True, showErrorMessage=False)
    ws.add_data_validation(dv)
    dv.add(f"{col}2:{col}200")


def build(out: str, companies: list[list]) -> None:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for tab, headers in schema.TABS.items():
        seed = init_sheets.SEED.get(tab, [])
        ws = sheet(wb, tab, headers, [[r.get(h, "") for h in headers] for r in seed],
                   {"title": 48, "keywords": 40, "prompt": 90, "notes": 40, "text": 100, "location": 28,
                    "profile": 18, "body": 80})
        if tab == "SearchProfiles":
            dropdown(ws, "active", ["TRUE", "FALSE"])
            dropdown(ws, "jobType", store.JOB_TYPE_OPTIONS)
            dropdown(ws, "postedWithin", store.POSTED_OPTIONS)
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    c.alignment = Alignment(wrap_text=True, vertical="top")
        if tab in ("Prompts", "Resume"):
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    c.alignment = Alignment(wrap_text=True, vertical="top")
    ws = sheet(wb, "Companies India", init_sheets.COMPANY_HEADERS, companies,
               {"Company": 30, "CompanyID": 14, "Notes": 40})
    dropdown(ws, "Active", ["TRUE", "FALSE"])
    wb.save(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--companies-from", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    cos = read_companies(a.companies_from)
    build(str(Path(a.out).expanduser()), cos)
    print(f"wrote {a.out}: {len(cos)} companies ({sum(c[2] == 'TRUE' for c in cos)} active)")
