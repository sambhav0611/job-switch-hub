"""Google Sheets as the database. `MemoryStore` has the same interface for tests."""
from __future__ import annotations

from . import schema

JOB_TYPE_OPTIONS = ["Full time", "Part time", "Contract", "Temporary", "Internship"]
POSTED_OPTIONS = ["Past 6 hours", "Past 12 hours", "Past 24 hours", "Past week", "Past month"]
DROPDOWNS = {"SearchProfiles": {"active": ["TRUE", "FALSE"], "jobType": JOB_TYPE_OPTIONS,
                                 "postedWithin": POSTED_OPTIONS}}


class MemoryStore:
    def __init__(self):
        self.tabs: dict[str, list[dict]] = {}

    def read(self, tab: str) -> list[dict]:
        return [dict(r) for r in self.tabs.get(tab, [])]

    def append(self, tab: str, rows: list[dict]) -> None:
        self.tabs.setdefault(tab, []).extend(dict(r) for r in rows)

    def ensure(self) -> list[str]:
        created = [t for t in schema.TABS if t not in self.tabs]
        for t in created:
            self.tabs[t] = []
        return created

    def create_tab(self, tab: str, headers: list[str]) -> bool:
        if tab in self.tabs:
            return False
        self.tabs[tab] = []
        return True


class SheetStore:
    def __init__(self, service_account_json: str, sheet_id: str):
        import gspread

        self.sh = gspread.service_account(filename=service_account_json).open_by_key(sheet_id)

    def _ws(self, tab: str):
        return self.sh.worksheet(tab)

    def read(self, tab: str) -> list[dict]:
        try:
            return self._ws(tab).get_all_records(default_blank="")
        except Exception as e:  # missing tab -> treat as empty
            if "WorksheetNotFound" in type(e).__name__:
                return []
            raise

    def append(self, tab: str, rows: list[dict]) -> None:
        if not rows:
            return
        headers = [h for h in self._ws(tab).row_values(1) if h]  # sheet order wins, so users can reorder columns
        self._ws(tab).append_rows([[r.get(h, "") for h in headers] for r in rows], value_input_option="USER_ENTERED")

    def create_tab(self, tab: str, headers: list[str]) -> bool:
        if tab in {w.title for w in self.sh.worksheets()}:
            return False
        ws = self.sh.add_worksheet(title=tab, rows=1000, cols=max(len(headers), 8))
        ws.append_row(headers)
        ws.freeze(rows=1)
        return True

    def ensure(self) -> list[str]:
        """Create missing tabs, add missing header columns to existing ones, set dropdowns."""
        created = []
        for tab, headers in schema.TABS.items():
            if self.create_tab(tab, headers):
                created.append(tab)
                continue
            ws = self._ws(tab)
            have = [h for h in ws.row_values(1) if h]
            missing = [h for h in headers if h not in have]
            if missing:
                ws.update(range_name=f"{_col(len(have) + 1)}1", values=[missing])
        self._dropdowns()
        return created

    def _dropdowns(self) -> None:
        reqs = []
        for tab, cols in DROPDOWNS.items():
            ws = self._ws(tab)
            header = ws.row_values(1)
            for col, options in cols.items():
                if col not in header:
                    continue
                i = header.index(col)
                reqs.append({"setDataValidation": {
                    "range": {"sheetId": ws.id, "startRowIndex": 1, "endRowIndex": 200,
                              "startColumnIndex": i, "endColumnIndex": i + 1},
                    "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": o} for o in options]},
                             "showCustomUi": True, "strict": False}}})
        if reqs:
            self.sh.batch_update({"requests": reqs})


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s
