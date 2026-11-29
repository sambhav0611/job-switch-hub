"""One-time Gmail consent.  python -m worker.jobhub.gmail_auth
Needs GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET (an OAuth client of type 'Desktop app').
Prints a URL; open it, approve, then paste the 'code' shown at the end of the redirected URL."""
from __future__ import annotations

import os
import urllib.parse

import requests

from .gmail import SCOPES, TOKEN_URL

REDIRECT = "http://localhost:1"  # the browser fails to load it; the code is in the address bar


def main() -> int:
    cid, secret = os.environ["GMAIL_CLIENT_ID"], os.environ["GMAIL_CLIENT_SECRET"]
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": REDIRECT, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent"})
    print("1) Open this URL in your browser and approve:\n\n" + url + "\n")
    print("2) The browser then shows an error page for http://localhost:1/?code=XXXX&scope=...")
    print("   Copy the value after 'code=' (up to the next '&') and paste it here.")
    code = urllib.parse.unquote(input("code: ").strip())
    r = requests.post(TOKEN_URL, data={"code": code, "client_id": cid, "client_secret": secret,
                                       "redirect_uri": REDIRECT, "grant_type": "authorization_code"}, timeout=30)
    if not r.ok or "refresh_token" not in r.json():
        print("Failed:", r.status_code, r.text[:300])
        return 1
    print("\nAdd this line to /etc/jobhub.env:\nGMAIL_REFRESH_TOKEN=" + r.json()["refresh_token"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
