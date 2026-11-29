from __future__ import annotations

import html

import requests

LIMIT = 3800


def chunk(blocks: list[str], header: str = "", limit: int = LIMIT) -> list[str]:
    msgs, cur = [], header
    for b in blocks:
        if len(cur) + len(b) > limit and cur.strip():
            msgs.append(cur)
            cur = ""
        cur += b
    if cur.strip():
        msgs.append(cur)
    return msgs


class Telegram:
    def __init__(self, token: str, chat_id: str, session=None):
        self.token, self.chat_id = token, chat_id
        self.session = session or requests.Session()

    def send(self, text: str) -> None:
        r = self.session.post(f"https://api.telegram.org/bot{self.token}/sendMessage", timeout=30, json={
            "chat_id": self.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True})
        r.raise_for_status()


esc = html.escape
