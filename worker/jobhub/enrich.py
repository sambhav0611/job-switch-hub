"""FullEnrich: find emails for recruiters pasted with a LinkedIn URL.  python -m worker.jobhub.enrich (cron every 20 min)
Only contacts with no email and an empty enrichStatus are submitted, so credits are spent once per person.
Env: FULLENRICH_API_KEY (skips quietly when unset)."""
from __future__ import annotations

import os
import re
from datetime import datetime

import requests

from . import bizdays, contacts as contactlib, planner
from .spec import truthy

BASE = "https://app.fullenrich.com/api/v1/contact/enrich/bulk"
STATUS = {"DELIVERABLE": "VALID", "HIGH_PROBABILITY": "PROBABLE", "CATCH_ALL": "CATCH_ALL", "INVALID": "INVALID"}


def split_name(name: str) -> tuple[str, str]:
    parts = re.sub(r"\(.*?\)", " ", str(name or "")).split()
    return (parts[0], " ".join(parts[1:])) if len(parts) > 1 else (parts[0] if parts else "", "")


def prepare(contacts: list[dict], cfg: dict) -> tuple[list[dict], dict]:
    """Returns (rows needing ids/defaults, submit payload or None)."""
    batch = max(1, min(100, int(planner.num(cfg.get("fullEnrichBatchSize"), 25))))
    datas, submitted = [], []
    for c in contacts:
        rid = str(c.get("recruiterId") or "")
        if (not rid or "@" in str(c.get("email", "")) or str(c.get("enrichStatus", "")).strip()
                or truthy(c.get("hold")) or str(c.get("isRelevant", "Y")).upper() == "N" or len(datas) >= batch):
            continue
        first, last = split_name(c.get("name"))
        url = str(c.get("linkedinUrl") or "").strip()
        if not (url or (first and last and c.get("company"))):
            continue
        d = {"enrich_fields": ["contact.emails"], "custom": {"recruiterId": rid}}
        if url:
            d["linkedin_url"] = url
        if first and last:
            d.update(firstname=first, lastname=last)
        if c.get("company"):
            d["company_name"] = c["company"]
        datas.append(d)
        submitted.append(rid)
    return submitted, ({"name": f"jobhub {datetime.now():%Y-%m-%d %H:%M} ({len(datas)})", "datas": datas} if datas else None)


def apply_result(res: dict, contacts_by_enrichment: list[dict]) -> tuple[dict, int, int]:
    updates, found, missing = {}, 0, 0
    st = str(res.get("status", "")).upper()
    stamp = datetime.now(bizdays.IST).strftime("%Y-%m-%d %H:%M:%S")
    if st == "FINISHED":
        seen = set()
        for d in res.get("datas", []):
            rid = str((d.get("custom") or {}).get("recruiterId", ""))
            ct = d.get("contact") or {}
            emails = ct.get("emails") or []
            email = ct.get("most_probable_email") or next((e.get("email") for e in emails if str(e.get("status", "")).upper() != "INVALID"), "")
            raw = str(ct.get("most_probable_email_status") or next((e.get("status") for e in emails if e.get("email") == email), ""))
            seen.add(rid)
            if email:
                found += 1
                updates[rid] = {"email": email, "emailStatus": STATUS.get(raw.upper(), "PROBABLE"), "enrichStatus": "DONE", "enrichedAt": stamp}
            else:
                missing += 1
                updates[rid] = {"emailStatus": "NOT_FOUND", "enrichStatus": "NOT_FOUND", "enrichedAt": stamp}
        for c in contacts_by_enrichment:
            if str(c["recruiterId"]) not in seen:
                missing += 1
                updates[str(c["recruiterId"])] = {"emailStatus": "NOT_FOUND", "enrichStatus": "NOT_FOUND", "enrichedAt": stamp}
    elif st in ("CREDITS_INSUFFICIENT", "CANCELED", "UNKNOWN"):
        for c in contacts_by_enrichment:
            updates[str(c["recruiterId"])] = {"enrichStatus": "FAILED", "notes": f"FullEnrich {st}"}
    elif st == "RATE_LIMIT":
        for c in contacts_by_enrichment:
            updates[str(c["recruiterId"])] = {"enrichStatus": "", "enrichmentId": ""}
    return updates, found, missing


def run(store, api_key: str, session=None, notify=lambda t: None, log=print) -> dict:
    s = session or requests.Session()
    h = {"Authorization": f"Bearer {api_key}"}
    cfg = planner.cfg_of(store)
    contacts = contactlib.read_all(store)
    tab_of = {str(c.get("recruiterId")): c["_tab"] for c in contacts}
    out = {"submitted": 0, "found": 0, "not_found": 0, "pending": 0}

    for eid in {str(c["enrichmentId"]) for c in contacts if str(c.get("enrichStatus")).upper() == "PENDING" and c.get("enrichmentId")}:
        r = s.get(f"{BASE}/{eid}", headers=h, timeout=60)
        j = r.json() if r.content else {}
        if r.status_code == 400 or str(j.get("status", "")).upper() in ("CREATED", "IN_PROGRESS"):
            out["pending"] += 1
            continue
        waiting = [c for c in contacts if str(c.get("enrichmentId")) == eid and str(c.get("enrichStatus")).upper() == "PENDING"]
        updates, found, missing = apply_result(j, waiting)
        contactlib.update(store, updates, tab_of)
        out["found"] += found
        out["not_found"] += missing

    for t in contactlib.tabs(store):
        store.fill_blank_ids(t, "recruiterId", "R", also_required=("name", "linkedinUrl"))
    contacts = contactlib.read_all(store)
    tab_of = {str(c.get("recruiterId")): c["_tab"] for c in contacts}
    ids, payload = prepare(contacts, cfg)
    if payload:
        r = s.post(BASE, headers=h, json=payload, timeout=60)
        j = r.json() if r.content else {}
        if r.ok and j.get("enrichment_id"):
            contactlib.update(store, {i: {"enrichStatus": "PENDING", "enrichmentId": j["enrichment_id"]} for i in ids}, tab_of)
            out["submitted"] = len(ids)
        else:
            hint = " (out of FullEnrich credits)" if r.status_code == 402 else " (check FULLENRICH_API_KEY)" if r.status_code == 401 else ""
            notify(f"⚠️ FullEnrich rejected the batch: HTTP {r.status_code}{hint}")
    if out["found"] or out["not_found"] or out["submitted"]:
        notify(f"🔍 FullEnrich: submitted {out['submitted']}, found {out['found']} emails, {out['not_found']} not found.")
    store.set_config("lastEnrichAt", datetime.now(bizdays.IST).strftime("%Y-%m-%d %H:%M:%S"))
    log(f"enrich {out}")
    return out


def main() -> int:
    from .store import SheetStore
    from .telegram import Telegram

    e = os.environ
    if not e.get("FULLENRICH_API_KEY"):
        print("FULLENRICH_API_KEY not set: skipping")
        return 0
    store = SheetStore(e["GOOGLE_SERVICE_ACCOUNT_JSON"], e["SHEET_ID"])
    tg = Telegram(e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_CHAT_ID"])
    run(store, e["FULLENRICH_API_KEY"], notify=tg.send)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
