"""Telegram button handler (Applied / Skip), long-polling.  python -m worker.jobhub.tgbot  (systemd service)"""
from __future__ import annotations

import os
import time

from . import bizdays
from .telegram import esc


def handle(store, tg, update: dict, chat_id: str, now=None) -> str | None:
    cb = update.get("callback_query")
    if not cb:
        return None
    msg = cb.get("message") or {}
    if str((msg.get("chat") or {}).get("id")) != str(chat_id):
        return None  # ignore anyone else who finds the bot
    action, _, job_id = str(cb.get("data", "")).partition(":")
    stamp = (now or __import__("datetime").datetime.now(bizdays.IST)).strftime("%Y-%m-%d %H:%M")
    if action == "A":
        store.update_rows("Jobs", "jobId", {job_id: {"status": "APPLIED", "applied": "Y", "appliedAt": stamp}})
        label, note = "✅ Applied", "Marked applied. It will show on the review site."
    elif action == "S":
        store.update_rows("Jobs", "jobId", {job_id: {"status": "SKIPPED", "mailStatus": "SKIPPED"}})
        label, note = "⏭ Skipped", "Skipped."
    else:
        return None
    tg.answer(cb["id"], note)
    text = (msg.get("text") or "").split("\n")[0]
    tg.edit(msg["chat"]["id"], msg["message_id"], f"{esc(text)}\n{label}")
    return label


def main(once: bool = False) -> int:
    from .store import SheetStore
    from .telegram import Telegram

    e = os.environ
    store = SheetStore(e["GOOGLE_SERVICE_ACCOUNT_JSON"], e["SHEET_ID"])
    tg = Telegram(e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_CHAT_ID"])
    offset = 0
    while True:
        try:
            for u in tg.get_updates(offset, timeout=0 if once else 50):
                offset = max(offset, u["update_id"] + 1)
                try:
                    print(handle(store, tg, u, e["TELEGRAM_CHAT_ID"]), flush=True)
                except Exception as ex:  # noqa: BLE001
                    print("handler error:", ex, flush=True)
        except Exception as ex:  # noqa: BLE001
            print("poll error:", ex, flush=True)
            time.sleep(10)
        if once:
            return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(main(once="--once" in sys.argv))
