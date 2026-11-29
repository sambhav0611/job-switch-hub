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


class Gemini:
    def __init__(self, api_key: str, model: str = "gemini-2.5-flash", session=None, sleep=time.sleep):
        self.key, self.model = api_key, model
        self.session = session or requests.Session()
        self._sleep = sleep

    def score(self, template: str, jobs: list, batch: int = 15, **vars) -> dict[str, int]:
        scores: dict[str, int] = {}
        for i in range(0, len(jobs), batch):
            scores.update(self._call(build_prompt(template, jobs[i:i + batch], **vars)))
        return scores

    def _call(self, prompt: str) -> dict[str, int]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
        for attempt, wait in enumerate((0, 20, 60)):
            if wait:
                self._sleep(wait)
            r = self.session.post(url, params={"key": self.key}, json=body, timeout=90)
            if r.status_code in (429, 500, 503):
                continue
            r.raise_for_status()
            data = r.json()
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
            return parse_scores(text)
        raise RuntimeError("Gemini unavailable (rate limited or overloaded)")
