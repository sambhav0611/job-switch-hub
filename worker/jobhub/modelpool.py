"""Which Gemini models to use, in order, and which of them are cooling down after a quota hit.

The model list comes from the key itself (ListModels), so a model the key cannot see is never called (no 404s).
Preferences are display names, best quality first; a model is skipped when it is missing from the key.
Cooldowns live in a small file so separate cron runs do not keep hitting an exhausted model."""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

BASE = "https://generativelanguage.googleapis.com/v1beta"
LIST_TTL = 6 * 3600

# Full-size Flash models first (best rewriting quality, ~20 requests/day each), then the Lite models
# (500/day), then Gemma (14.4K/day, small per-minute token budget, no JSON mode).
PREFERENCE = ["Gemini 3.8 Flash", "Gemini 3.6 Flash", "Gemini 4 Hydrogen", "Gemini 3 Flash",
              "Gemini 3.5 Flash Lite", "Gemini 3.1 Flash Lite", "Gemini 2.5 Flash Lite",
              "Gemma 4 31B", "Gemma 4 26B"]


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower().replace("models/", ""))


def resolve(available: list[dict], preference: list[str] = PREFERENCE) -> list[str]:
    """Model ids (best first) for the preferred display names that the key can really call."""
    chain: list[str] = []
    for pref in preference:
        pat = re.compile(re.escape(norm(pref)) + r"(preview|latest|exp|it|instruct|\d+)*")
        hits = [m for m in available if pat.fullmatch(norm(m.get("displayName", ""))) or pat.fullmatch(norm(m["id"]))]
        hits.sort(key=lambda m: "preview" in m["id"] or "exp" in m["id"])  # a stable model beats its preview
        if hits and hits[0]["id"] not in chain:
            chain.append(hits[0]["id"])
    return chain


def next_pacific_midnight(now: float) -> float:
    """Daily quotas reset at midnight US Pacific."""
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo("America/Los_Angeles")
        n = datetime.fromtimestamp(now, tz)
        return (n.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
    except Exception:  # noqa: BLE001
        return now + 6 * 3600


def cooldown_seconds(body: str, now: float) -> float:
    """How long to leave a model alone after a 429: until tomorrow for a daily quota, else the advised delay."""
    low = body.lower()
    if "perday" in low or "per day" in low or "daily" in low:
        return next_pacific_midnight(now) - now
    m = re.search(r'retrydelay"?\s*:\s*"?(\d+(?:\.\d+)?)s', low)
    return (float(m.group(1)) + 2) if m else 90.0


class State:
    def __init__(self, path: str | None = None, clock=time.time):
        base = Path(os.environ.get("JOBHUB_DATA") or "~/jobhub-data").expanduser()
        self.path, self.clock = Path(path) if path else base / "gemini_state.json", clock
        try:
            self.d = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.d = {}
        self.d.setdefault("cool", {})
        self.d.setdefault("models", {"at": 0, "list": []})

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.d))
        except OSError:
            pass

    def cooling(self, model: str) -> float:
        return max(0.0, self.d["cool"].get(model, 0) - self.clock())

    def cool(self, model: str, seconds: float) -> None:
        self.d["cool"][model] = self.clock() + seconds
        self.save()

    def models(self, fetch) -> list[dict]:
        """Cached ListModels result (generateContent models only)."""
        m = self.d["models"]
        if m["list"] and self.clock() - m["at"] < LIST_TTL:
            return m["list"]
        got = fetch()
        self.d["models"] = {"at": self.clock(), "list": got}
        self.save()
        return got


def list_models(session, key: str) -> list[dict]:
    out, token = [], ""
    while True:
        r = session.get(f"{BASE}/models", headers={"x-goog-api-key": key}, timeout=30,
                        params={"pageSize": 200, **({"pageToken": token} if token else {})})
        if not r.ok:
            raise RuntimeError(f"Gemini ListModels HTTP {r.status_code}: {r.text[:200]}")
        j = r.json()
        out += [{"id": m["name"].split("/")[-1], "displayName": m.get("displayName", "")} for m in j.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]
        token = j.get("nextPageToken", "")
        if not token:
            return out
