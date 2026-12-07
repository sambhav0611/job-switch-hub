"""Minimal Gmail REST client (drafts, send, replies) using an OAuth refresh token.
Env: GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN."""
from __future__ import annotations

import base64
import email.utils
import time
from email.message import EmailMessage

import requests

API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = "https://www.googleapis.com/auth/gmail.modify https://www.googleapis.com/auth/drive.file"


class GmailError(Exception):
    pass


def build_mime(sender: str, to: str, subject: str, body: str, attachment: tuple[str, bytes] | None = None,
               in_reply_to: str = "", references: str = "") -> bytes:
    m = EmailMessage()
    m["To"], m["From"], m["Subject"] = to, sender, subject
    if in_reply_to:
        m["In-Reply-To"], m["References"] = in_reply_to, references or in_reply_to
    m.set_content(body)
    if attachment:
        name, data = attachment
        m.add_attachment(data, maintype="application", subtype="pdf" if name.lower().endswith(".pdf") else "octet-stream",
                         filename=name)
    return m.as_bytes()


class Gmail:
    def __init__(self, client_id: str, client_secret: str, refresh_token: str, session=None, sleep=time.sleep):
        self.cid, self.secret, self.refresh = client_id, client_secret, refresh_token
        self.s = session or requests.Session()
        self._tok, self._exp, self._sleep = "", 0.0, sleep
        self._me = ""

    def _token(self) -> str:
        if self._tok and time.time() < self._exp - 60:
            return self._tok
        r = self.s.post(TOKEN_URL, data={"client_id": self.cid, "client_secret": self.secret,
                                         "refresh_token": self.refresh, "grant_type": "refresh_token"}, timeout=30)
        if not r.ok:
            raise GmailError(f"token refresh failed: HTTP {r.status_code} {r.text[:200]}")
        j = r.json()
        self._tok, self._exp = j["access_token"], time.time() + int(j.get("expires_in", 3600))
        return self._tok

    def _call(self, method: str, path: str, **kw):
        for attempt in range(3):
            r = self.s.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {self._token()}"},
                               timeout=60, **kw)
            if r.status_code in (429, 500, 503) and attempt < 2:
                self._sleep(5 * (attempt + 1))
                continue
            if r.status_code == 404:
                raise GmailError("not found")
            if not r.ok:
                raise GmailError(f"Gmail {method} {path}: HTTP {r.status_code} {r.text[:200]}")
            return r.json() if r.content else {}

    @property
    def me(self) -> str:
        if not self._me:
            self._me = self._call("GET", "/profile")["emailAddress"].lower()
        return self._me

    @staticmethod
    def _raw(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).decode()

    def create_draft(self, mime: bytes, thread_id: str = "") -> dict:
        msg = {"raw": self._raw(mime)}
        if thread_id:
            msg["threadId"] = thread_id
        return self._call("POST", "/drafts", json={"message": msg})

    def send_draft(self, draft_id: str) -> dict:
        return self._call("POST", "/drafts/send", json={"id": draft_id})

    def delete_draft(self, draft_id: str) -> None:
        try:
            self._call("DELETE", f"/drafts/{draft_id}")
        except GmailError:
            pass

    def draft_exists(self, draft_id: str) -> bool:
        try:
            self._call("GET", f"/drafts/{draft_id}?format=minimal")
            return True
        except GmailError:
            return False

    def thread_messages(self, thread_id: str) -> list[dict]:
        t = self._call("GET", f"/threads/{thread_id}?format=metadata&metadataHeaders=From&metadataHeaders=Subject"
                              "&metadataHeaders=Message-ID&metadataHeaders=References")
        return [self._simplify(m) for m in t.get("messages", [])]

    def recent_inbox(self, days: int, limit: int = 200) -> list[dict]:
        out, token = [], ""
        while len(out) < limit:
            q = f"/messages?q={requests.utils.quote(f'newer_than:{days}d -from:me')}&maxResults=100" + (f"&pageToken={token}" if token else "")
            j = self._call("GET", q)
            out += j.get("messages", [])
            token = j.get("nextPageToken", "")
            if not token:
                break
        res = []
        for m in out[:limit]:
            full = self._call("GET", f"/messages/{m['id']}?format=metadata&metadataHeaders=From&metadataHeaders=Subject")
            res.append(self._simplify(full))
        return res

    @staticmethod
    def _simplify(m: dict) -> dict:
        h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
        return {"id": m.get("id"), "threadId": m.get("threadId"), "from": email.utils.parseaddr(h.get("from", ""))[1].lower(),
                "subject": h.get("subject", ""), "messageId": h.get("message-id", ""), "references": h.get("references", ""),
                "snippet": m.get("snippet", ""), "labels": m.get("labelIds", [])}
