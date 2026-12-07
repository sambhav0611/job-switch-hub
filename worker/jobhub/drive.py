"""Minimal Google Drive client for tailored resumes. Uses the drive.file scope, so it only ever sees files this app created."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import requests

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"


class DriveError(Exception):
    pass


class Drive:
    def __init__(self, token_fn, session=None):
        self._token, self.s = token_fn, session or requests.Session()

    def _req(self, method: str, url: str, **kw):
        r = self.s.request(method, url, headers={"Authorization": "Bearer " + self._token()}, timeout=90, **kw)
        if r.status_code == 403 and "insufficient" in r.text.lower():
            raise DriveError("Drive permission missing: re-run gmail_auth to grant Drive access and update GMAIL_REFRESH_TOKEN")
        if r.status_code == 403 and "has not been used" in r.text.lower():
            raise DriveError("Google Drive API is not enabled in the Cloud project (APIs & Services > Library > Google Drive API)")
        if not r.ok:
            raise DriveError(f"Drive {method} HTTP {r.status_code}: {r.text[:200]}")
        return r.json() if r.content else {}

    def ensure_folder(self, name: str, folder_id: str = "") -> str:
        """The configured folder if it still exists, else the app's folder with this name, else a new one."""
        if folder_id:
            try:
                f = self._req("GET", f"{API}/files/{folder_id}", params={"fields": "id,trashed"})
                if not f.get("trashed"):
                    return f["id"]
            except DriveError:
                pass
        q = f"name = '{name}' and mimeType = '{FOLDER_MIME}' and trashed = false"
        found = self._req("GET", f"{API}/files", params={"q": q, "fields": "files(id)", "pageSize": 1}).get("files")
        if found:
            return found[0]["id"]
        return self._req("POST", f"{API}/files", json={"name": name, "mimeType": FOLDER_MIME})["id"]

    def upload_pdf(self, name: str, data: bytes, folder_id: str, public: bool = False) -> dict:
        meta = json.dumps({"name": name, "parents": [folder_id], "mimeType": "application/pdf"})
        body = (b"--jhb7f3a91\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n" + meta.encode() +
                b"\r\n--jhb7f3a91\r\nContent-Type: application/pdf\r\n\r\n" + data + b"\r\n--jhb7f3a91--")
        f = self._multipart(body)
        if public:
            self._req("POST", f"{API}/files/{f['id']}/permissions", json={"role": "reader", "type": "anyone"})
        return {"id": f["id"], "url": f.get("webViewLink") or f"https://drive.google.com/file/d/{f['id']}/view"}

    def _multipart(self, body: bytes) -> dict:
        r = self.s.post(UPLOAD, params={"uploadType": "multipart", "fields": "id,webViewLink"}, data=body, timeout=90,
                        headers={"Authorization": "Bearer " + self._token(), "Content-Type": "multipart/related; boundary=jhb7f3a91"})
        if not r.ok:
            raise DriveError(f"Drive upload HTTP {r.status_code}: {r.text[:200]}")
        return r.json()

    def delete_file(self, file_id: str) -> None:
        try:
            self._req("DELETE", f"{API}/files/{file_id}")
        except DriveError:
            pass

    def delete_older_than(self, folder_id: str, days: int, now: datetime | None = None) -> list[str]:
        """Permanently delete files in the folder created more than `days` ago; returns the deleted file ids."""
        cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).astimezone(timezone.utc)
        q = f"'{folder_id}' in parents and trashed = false and createdTime < '{cutoff.strftime('%Y-%m-%dT%H:%M:%SZ')}'"
        deleted, token = [], ""
        while True:
            params = {"q": q, "fields": "nextPageToken,files(id)", "pageSize": 100}
            if token:
                params["pageToken"] = token
            j = self._req("GET", f"{API}/files", params=params)
            for f in j.get("files", []):
                self._req("DELETE", f"{API}/files/{f['id']}")
                deleted.append(f["id"])
            token = j.get("nextPageToken", "")
            if not token:
                return deleted
