"""Batch resume-vs-job scoring with the Gemini API (one call per run)."""
from __future__ import annotations

import json
import os
import re
import time

import requests

from . import modelpool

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


class Skip(Exception):
    """This model cannot serve the request right now; try the next one."""

    def __init__(self, reason: str, cool: float):
        super().__init__(reason)
        self.reason, self.cool = reason, cool


class Gemini:
    """Calls Gemini through an ordered chain of models. A model that hits its quota rests (even across runs)
    while the next one takes over.  chain=[...] pins the models; GEMINI_MODELS=id1,id2 in the env does the same."""

    def __init__(self, api_key: str, session=None, sleep=time.sleep, log=print, chain: list[str] | None = None, state=None):
        self.log, self._no_thinking, self._no_json = log, set(), set()
        self.key, self.model = api_key, ""
        self.session = session or requests.Session()
        self._sleep, self._chain = sleep, chain or [m.strip() for m in os.environ.get("GEMINI_MODELS", "").split(",") if m.strip()]
        self.state = state or modelpool.State()

    def models(self) -> list[str]:
        if self._chain:
            return self._chain
        avail = self.state.models(lambda: modelpool.list_models(self.session, self.key))
        chain = modelpool.resolve(avail)
        if not chain:
            raise RuntimeError("Gemini: none of the preferred models is available to this key. Models it can use: "
                               + ", ".join(m["id"] for m in avail[:25]) + ". Set GEMINI_MODELS=<id>,<id> in /etc/jobhub.env")
        return chain

    def score(self, template: str, jobs: list, batch: int = 15, **vars) -> dict[str, int]:
        scores: dict[str, int] = {}
        for i in range(0, len(jobs), batch):
            scores.update(self._call(build_prompt(template, jobs[i:i + batch], **vars)))
        return scores

    def _thinking_ok(self, model: str) -> bool:
        return "flash" in model and "2.0" not in model and "lite" not in model and model not in self._no_thinking

    def _call(self, prompt: str) -> dict[str, int]:
        return parse_scores(self.generate_json(prompt))

    def generate_json(self, prompt: str, temperature: float = 0) -> str:
        """Text of the first answer from the chain, skipping models that are resting."""
        chain = self.models()
        live = [m for m in chain if not self.state.cooling(m)]
        if not live:
            wait = min(self.state.cooling(m) for m in chain)
            raise RuntimeError(f"Gemini: every model is out of quota; the next one frees up in {int(wait // 60)} min")
        last = ""
        for model in live:
            try:
                text = self._try(model, prompt, temperature)
                self.model = model
                return text
            except Skip as e:
                last = f"{model}: {e.reason}"
                self.state.cool(model, e.cool)
                self.log(f"gemini {last}; resting it for {int(e.cool // 60)} min")
        raise RuntimeError(f"Gemini unavailable on every model ({last})")

    def _try(self, model: str, prompt: str, temperature: float) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for wait in (0, 5, 5):
            if wait:
                self._sleep(wait)
            gen: dict = {"temperature": temperature}
            if model not in self._no_json:
                gen["responseMimeType"] = "application/json"
            if self._thinking_ok(model):
                gen["thinkingConfig"] = {"thinkingBudget": 0}  # these tasks need no reasoning; thinking made calls time out
            try:
                r = self.session.post(url, headers={"x-goog-api-key": self.key}, timeout=180,
                                      json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen})
            except (requests.Timeout, requests.ConnectionError):
                continue
            self.log(f"gemini {model}: HTTP {r.status_code}")
            if r.status_code == 429:
                raise Skip("quota hit (" + r.text[:120].replace("\n", " ") + ")", modelpool.cooldown_seconds(r.text, time.time()))
            if r.status_code in (500, 503):
                continue
            if r.status_code == 400 and "thinking" in r.text.lower() and self._thinking_ok(model):
                self._no_thinking.add(model)
                continue
            if r.status_code == 400 and "json" in r.text.lower() and model not in self._no_json:
                self._no_json.add(model)  # e.g. Gemma has no JSON mode; our parsers pull the JSON out of plain text
                continue
            if r.status_code == 404:
                raise Skip("not available to this key (404)", 6 * 3600)
            if not r.ok:
                raise Skip(f"HTTP {r.status_code} {r.text[:120]!r}", 3600)
            data = r.json()
            try:
                return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
            except (KeyError, IndexError):
                raise Skip("empty or blocked response", 300) from None
        raise Skip("overloaded or timing out", 120)
