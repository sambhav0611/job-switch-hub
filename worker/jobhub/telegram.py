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


    def _call(self, method: str, **payload):
        r = self.session.post(f"https://api.telegram.org/bot{self.token}/{method}", timeout=payload.pop("_timeout", 30), json=payload)
        r.raise_for_status()
        return r.json().get("result")

    def send_job(self, text: str, job_id: str, url: str) -> None:
        """A job card with Applied / Skip buttons (handled by tgbot) and a link to the posting."""
        self._call("sendMessage", chat_id=self.chat_id, text=text, parse_mode="HTML", disable_web_page_preview=True,
                   reply_markup={"inline_keyboard": [[{"text": "✅ Applied", "callback_data": f"A:{job_id}"},
                                                      {"text": "⏭ Skip", "callback_data": f"S:{job_id}"}],
                                                     [{"text": "🔗 Open job", "url": url}]]})

    def get_updates(self, offset: int, timeout: int = 50) -> list[dict]:
        return self._call("getUpdates", offset=offset, timeout=timeout, allowed_updates=["callback_query"],
                          _timeout=timeout + 15) or []

    def answer(self, callback_id: str, text: str) -> None:
        self._call("answerCallbackQuery", callback_query_id=callback_id, text=text)

    def edit(self, chat_id, message_id, text: str) -> None:
        self._call("editMessageText", chat_id=chat_id, message_id=message_id, text=text, parse_mode="HTML",
                   disable_web_page_preview=True, reply_markup={"inline_keyboard": []})


esc = html.escape
