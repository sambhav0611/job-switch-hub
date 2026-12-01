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

    def append(self, tab: str, rows: list[dict], raw: bool = False) -> None:
        self.tabs.setdefault(tab, []).extend(dict(r) for r in rows)

    def update_rows(self, tab: str, key_col: str, updates: dict) -> int:
        """Set fields on rows whose `key_col` equals a key in `updates` ({key: {col: value}})."""
        n = 0
        for r in self.tabs.get(tab, []):
            k = str(r.get(key_col, ""))
            if k in updates:
                r.update(updates[k])
                n += 1
        return n

    def set_config(self, key: str, value) -> None:
        if not self.update_rows("Config", "setting", {key: {"value": value}}):
            self.append("Config", [{"setting": key, "value": value, "notes": ""}])

    def fill_blank_ids(self, tab: str, col: str, prefix: str, also_required=()) -> int:
        import uuid

        n = 0
        for r in self.tabs.get(tab, []):
            if not str(r.get(col, "")).strip() and any(str(r.get(c, "")).strip() for c in also_required):
                r[col] = prefix + uuid.uuid4().hex[:9]
                n += 1
        return n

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


def _retry(fn):
    """Back off and retry when the Sheets API answers 429 (per-minute quota)."""
    import functools
    import time

    @functools.wraps(fn)
    def wrapper(*a, **k):
        for attempt in range(4):
            try:
                return fn(*a, **k)
            except Exception as e:  # noqa: BLE001
                if "429" in str(e) and attempt < 3:
                    time.sleep(20 * (attempt + 1))
                    continue
                raise
    return wrapper


class SheetStore:
    def __init__(self, service_account_json: str, sheet_id: str):
        """`service_account_json` is a file path, or the JSON text itself (for hosts like Render)."""
        import json

        import gspread

        if service_account_json.lstrip().startswith("{"):
            gc = gspread.service_account_from_dict(json.loads(service_account_json))
        else:
            gc = gspread.service_account(filename=service_account_json)
        self.sh = gc.open_by_key(sheet_id)

    def _ws(self, tab: str):
        return self.sh.worksheet(tab)

    @_retry
    def read(self, tab: str) -> list[dict]:
        try:
            return self._ws(tab).get_all_records(default_blank="")
        except Exception as e:  # missing tab -> treat as empty
            if "WorksheetNotFound" in type(e).__name__:
                return []
            raise

    @_retry
    def append(self, tab: str, rows: list[dict], raw: bool = False) -> None:
        if not rows:
            return
        headers = [h for h in self._ws(tab).row_values(1) if h]  # sheet order wins, so users can reorder columns
        self._ws(tab).append_rows([[r.get(h, "") for h in headers] for r in rows], value_input_option="RAW" if raw else "USER_ENTERED")

    @_retry
    def update_rows(self, tab: str, key_col: str, updates: dict) -> int:
        if not updates:
            return 0
        ws = self._ws(tab)
        vals = ws.get_all_values()
        if not vals or key_col not in vals[0]:
            return 0
        header, ki = vals[0], vals[0].index(key_col)
        data = []
        for ri, row in enumerate(vals[1:], start=2):
            fields = updates.get(row[ki] if ki < len(row) else "")
            for col, v in (fields or {}).items():
                if col in header:
                    data.append({"range": f"{_col(header.index(col) + 1)}{ri}", "values": [["" if v is None else v]]})
        if data:
            ws.batch_update(data, value_input_option="USER_ENTERED")
        return len(data)

    def set_config(self, key: str, value) -> None:
        if not self.update_rows("Config", "setting", {key: {"value": value}}):
            self.append("Config", [{"setting": key, "value": value, "notes": ""}])

    @_retry
    def fill_blank_ids(self, tab: str, col: str, prefix: str, also_required=()) -> int:
        """Give rows that have data but no id a fresh id (the user may paste rows straight into the sheet)."""
        import uuid

        ws = self._ws(tab)
        vals = ws.get_all_values()
        if not vals or col not in vals[0]:
            return 0
        header = vals[0]
        ci = header.index(col)
        req = [header.index(c) for c in also_required if c in header]
        data = []
        for ri, row in enumerate(vals[1:], start=2):
            row = row + [""] * (len(header) - len(row))
            if not row[ci].strip() and any(row[i].strip() for i in req):
                data.append({"range": f"{_col(ci + 1)}{ri}", "values": [[prefix + uuid.uuid4().hex[:9]]]})
        if data:
            ws.batch_update(data)
        return len(data)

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
