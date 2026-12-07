"""Batch resume-vs-job scoring with the Gemini API (one call per run)."""
from __future__ import annotations

import json
import re
import time

import requests

MAX_DESC = 1500


FORMAT_RULES = (
    '\n\nRespond with ONLY a JSON array, no markdown: [{"jobid": "<exact id>", "score": <0-100>}, ...]. '
    "Return an entry for EVERY job, using the exact job ids given."
)


def render_jobs(jobs: list) -> str:
    return "\n\n".join(
        f"---JOB [id: {j.job_id}]---\nTitle: {j.title}\nCompany: {j.company}\nLocation: {j.location}\n"
        f"Description:\n{j.description[:MAX_DESC]}\n---END JOB---" for j in jobs)


def build_prompt(template: str, jobs: list, **vars) -> str:
    """Fill {{placeholders}} in the sheet-defined prompt; the JSON output rules are always appended."""
    vars["jobs"] = render_jobs(jobs)
    text = re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(vars.get(m.group(1), "")), template)
    if "{{jobs}}" not in template and "{{ jobs }}" not in template:
        text += "\n\n## JOBS\n" + vars["jobs"]
    return text + FORMAT_RULES


def parse_scores(text: str) -> dict[str, int]:
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return {}
    out = {}
    for item in json.loads(m.group(0)):
        try:
            out[str(item["jobid"]).strip()] = max(0, min(100, int(round(float(item["score"])))))
        except (KeyError, TypeError, ValueError):
            continue
    return out


RETRY_WAITS = (0, 5, 5, 5, 5)  # the n8n flow retries 5 times, 5s apart, on the same call
FALLBACK_MODELS = ["gemini-3-flash-preview", "gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-lite", "gemini-2.0-flash"]


class Gemini:
    def __init__(self, api_key: str, model: str = "gemini-3-flash-preview", session=None, sleep=time.sleep, log=print):
        self.log, self._no_thinking = log, set()
        self.key, self.model = api_key, model
        self.session = session or requests.Session()
        self._sleep = sleep

    def score(self, template: str, jobs: list, batch: int = 15, **vars) -> dict[str, int]:
        scores: dict[str, int] = {}
        for i in range(0, len(jobs), batch):
            scores.update(self._call(build_prompt(template, jobs[i:i + batch], **vars)))
        return scores

    def _thinking_ok(self, model: str) -> bool:
        return "flash" in model and "2.0" not in model and model not in self._no_thinking

    def _call(self, prompt: str) -> dict[str, int]:
        return parse_scores(self.generate_json(prompt))

    def generate_json(self, prompt: str, temperature: float = 0, fallback: bool = False) -> str:
        """Raw JSON text from the first model that answers. fallback=True moves to the next model when one is
        rate limited or overloaded (each model has its own quota); scoring keeps one model for consistent scores."""
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": temperature}}
        thinking = {"thinkingConfig": {"thinkingBudget": 0}}  # scoring needs no reasoning; thinking made calls exceed the timeout
        models = [self.model] + [m for m in FALLBACK_MODELS if m != self.model]
        last = ""
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            for wait in (RETRY_WAITS[:3] if fallback else RETRY_WAITS):
                if wait:
                    self._sleep(wait)
                gen = dict(body["generationConfig"], **thinking) if self._thinking_ok(model) else body["generationConfig"]
                try:
                    r = self.session.post(url, headers={"x-goog-api-key": self.key},
                                          json=dict(body, generationConfig=gen), timeout=180)
                except (requests.Timeout, requests.ConnectionError):
                    continue
                self.log(f"gemini {model}: HTTP {r.status_code}")
                if r.status_code in (429, 500, 503):
                    last = f"HTTP {r.status_code} {r.text[:150]!r}"
                    continue
                if r.status_code == 400 and "thinking" in r.text.lower() and self._thinking_ok(model):
                    self._no_thinking.add(model)
                    continue
                if r.status_code == 404:
                    break  # this model isn't available to the key: try the next one
                if not r.ok:
                    raise RuntimeError(f"Gemini HTTP {r.status_code} ({model}): {r.text[:200]}")
                data = r.json()
                text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
                self.model = model
                return text
            else:
                if not fallback:
                    raise RuntimeError("Gemini unavailable (rate limited or overloaded)")
                self.log(f"gemini {model}: giving up on this model ({last})")
        if last:
            raise RuntimeError(f"Gemini unavailable on every model (rate limited or overloaded): {last}")
        raise RuntimeError("Gemini: no usable model found (tried " + ", ".join(models) + "); set GEMINI_MODEL")
