"""Check which Gemini models your key can actually use.   python -m worker.jobhub.gemini_probe
Prints the models the key can see, then sends a tiny request to the likely candidates (status + seconds)."""
from __future__ import annotations

import os
import sys
import time

import requests

BASE = "https://generativelanguage.googleapis.com/v1beta"
CANDIDATES = ["gemini-3-flash-preview", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash",
              "gemini-flash-latest", "gemini-flash-lite-latest"]


def main() -> int:
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        print("GEMINI_API_KEY is not set (run: set -a; . /etc/jobhub.env; set +a)")
        return 2
    print(f"key prefix: {key[:4]}... (a normal AI Studio key starts with 'AIza')")
    h = {"x-goog-api-key": key}
    r = requests.get(f"{BASE}/models?pageSize=200", headers=h, timeout=30)
    print(f"list models: HTTP {r.status_code}")
    names = []
    if r.ok:
        names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        print("usable for generateContent:", ", ".join(n for n in names if "gemini" in n) or "none")
    else:
        print(r.text[:300])
    best = None
    for m in [c for c in CANDIDATES if not names or c in names]:
        t0 = time.monotonic()
        try:
            body = {"contents": [{"parts": [{"text": 'Reply with the JSON [{"jobid":"1","score":50}]'}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
            if "flash" in m and "2.0" not in m:
                body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
            x = requests.post(f"{BASE}/models/{m}:generateContent", headers=h, json=body, timeout=60)
            print(f"  {m}: HTTP {x.status_code} in {time.monotonic() - t0:.1f}s" + ("" if x.ok else f"  {x.text[:120]!r}"))
            if x.ok and best is None:
                best = m
        except requests.RequestException as e:
            print(f"  {m}: {type(e).__name__} after {time.monotonic() - t0:.1f}s")
    if best:
        print(f"\nSet in /etc/jobhub.env:  GEMINI_MODEL={best}")
    return 0 if best else 1


if __name__ == "__main__":
    sys.exit(main())
