"""Recruiter contacts live in one tab per search profile (SearchProfiles.contactsTab; blank = 'Contacts')."""
from __future__ import annotations

from . import schema

BASE = "Contacts"


def profile_tab(profile_rows: list[dict], profile: str) -> str:
    for p in profile_rows:
        if str(p.get("profile", "")).strip() == str(profile or "").strip():
            return str(p.get("contactsTab", "")).strip() or BASE
    return BASE


def tabs(store) -> list[str]:
    out = [BASE]
    for p in store.read("SearchProfiles"):
        t = str(p.get("contactsTab", "")).strip()
        if t and t not in out:
            out.append(t)
    return out


def read_all(store) -> list[dict]:
    """Every contact, each tagged with the tab it lives in (`_tab`)."""
    rows = []
    for t in tabs(store):
        rows += [{**r, "_tab": t} for r in store.read(t)]
    return rows


def update(store, updates: dict, tab_of: dict | None = None) -> None:
    """updates: {recruiterId: {col: value}}. Writes only to the tab holding each id."""
    if not updates:
        return
    if tab_of is None:
        tab_of = {str(c.get("recruiterId")): c["_tab"] for c in read_all(store)}
    by_tab: dict[str, dict] = {}
    for rid, fields in updates.items():
        if rid in tab_of:
            by_tab.setdefault(tab_of[rid], {})[rid] = fields
    for t, u in by_tab.items():
        store.update_rows(t, "recruiterId", u)


def ensure_tabs(store) -> list[str]:
    return [t for t in tabs(store) if store.create_tab(t, schema.TABS["Contacts"])]
