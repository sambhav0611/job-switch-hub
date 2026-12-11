"""Reply / bounce / out-of-office sync.  python -m worker.jobhub.replies   (cron hourly)"""
from __future__ import annotations

import os
import re
from datetime import datetime

from . import bizdays, contacts as contactlib, planner
from .telegram import esc

OOO = re.compile(r"out of (the )?office|automatic reply|auto[- ]?reply|autoreply|away from (my )?(desk|email)|on leave", re.I)
BOUNCE_FROM = re.compile(r"mailer-daemon|postmaster|mail delivery", re.I)


def sync(store, gmail, notify=lambda text: None, now: datetime | None = None, log=print) -> dict:
    now = now or datetime.now(bizdays.IST)
    today = now.date()
    cfg = planner.cfg_of(store)
    rows = store.read("Outreach")
    live = [o for o in rows if o.get("state") in ("ACTIVE", "DRAFTED", "DRAFTING", "SENDING") and o.get("threadId")]
    by_thread = {str(o["threadId"]): o for o in live}
    out = {"replied": 0, "bounced": 0, "ooo": 0, "exhausted": 0}
    updates, contact_updates, alerts = {}, {}, []
    maxm = int(planner.num(cfg.get("maxMailsPerRecruiter"), 5))

    if by_thread:
        for m in gmail.recent_inbox(int(planner.num(cfg.get("replyLookbackDays"), 3))):
            o = by_thread.get(str(m["threadId"]))
            if not o or str(o["outreachId"]) in updates:
                continue
            oid, name = str(o["outreachId"]), o.get("recruiterName") or o.get("email")
            if BOUNCE_FROM.search(m["from"]) or BOUNCE_FROM.search(m["subject"]) and "undeliver" in (m["subject"] + m["snippet"]).lower():
                updates[oid] = {"state": "BOUNCED", "endReason": "BOUNCED", "draftId": ""}
                contact_updates[str(o.get("recruiterId"))] = {"emailStatus": "BOUNCED"}
                out["bounced"] += 1
                alerts.append(f"📭 Bounced: {esc(str(name))} @ {esc(str(o.get('company')))}")
            elif OOO.search(m["subject"]) or OOO.search(m["snippet"][:200]):
                if m["id"] in str(o.get("note", "")):
                    continue
                base = max(today, datetime.strptime(str(o.get("nextDueDate") or today.isoformat())[:10], "%Y-%m-%d").date())
                due = bizdays.add_business_days(base, int(planner.num(cfg.get("oooPauseDays"), 5)), cfg)
                updates[oid] = {"nextDueDate": due.isoformat(), "note": f"ooo:{m['id']}"}
                out["ooo"] += 1
            else:
                updates[oid] = {"state": "REPLIED", "endReason": "REPLIED", "draftId": ""}
                out["replied"] += 1
                alerts.append(f"💬 <b>Reply</b> from {esc(str(name))} @ {esc(str(o.get('company')))}: {esc(m['subject'])[:80]}")
                if o.get("draftId"):
                    gmail.delete_draft(str(o["draftId"]))

    for o in rows:
        oid = str(o.get("outreachId"))
        if (oid not in updates and o.get("state") == "ACTIVE" and int(planner.num(o.get("step"), 0)) >= maxm
                and str(o.get("nextDueDate", ""))[:10] and str(o["nextDueDate"])[:10] <= today.isoformat()):
            updates[oid] = {"state": "EXHAUSTED", "endReason": "NO_REPLY"}
            out["exhausted"] += 1
    store.update_rows("Outreach", "outreachId", updates)
    contactlib.update(store, contact_updates)
    for a in alerts:
        notify(a)
    store.set_config("lastSyncAt", now.strftime("%Y-%m-%d %H:%M:%S"))
    log(f"sync {out}")
    return out


def main() -> int:
    from . import gmail as gm
    from .store import SheetStore
    from .telegram import Telegram

    e = os.environ
    store = SheetStore(e["GOOGLE_SERVICE_ACCOUNT_JSON"], e["SHEET_ID"])
    g = gm.Gmail(e["GMAIL_CLIENT_ID"], e["GMAIL_CLIENT_SECRET"], e["GMAIL_REFRESH_TOKEN"])
    tg = Telegram(e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_CHAT_ID"])
    sync(store, g, tg.send)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
