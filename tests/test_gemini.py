import json as jsonlib

import requests

from worker.jobhub import modelpool
from worker.jobhub.gemini import Gemini


class Resp:
    def __init__(self, code, body=None, text="err"):
        self.status_code, self._b, self.ok, self.text = code, body or {}, code < 400, text

    def json(self):
        return self._b


def good(text='[{"jobid":"1","score":77}]'):
    return Resp(200, {"candidates": [{"content": {"parts": [{"text": text}]}}]})


class Sess:
    """Replies by model id: {model: [responses...]}."""

    def __init__(self, plan):
        self.plan, self.calls = plan, []

    def post(self, url, headers=None, json=None, timeout=0):
        model = url.split("/models/")[1].split(":")[0]
        self.calls.append((model, headers, json))
        r = self.plan[model].pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def make(plan, chain=("m1", "m2"), tmp=None):
    state = modelpool.State(str(tmp / "s.json"), clock=lambda: 1000.0)
    return Gemini("SECRETKEY", session=Sess(plan), sleep=lambda *_: None, log=lambda *_: None, chain=list(chain), state=state)


def test_404_skips_the_model_and_key_stays_out_of_url(tmp_path):
    g = make({"m1": [Resp(404)], "m2": [good()]}, tmp=tmp_path)
    assert g._call("p") == {"1": 77}
    assert [c[0] for c in g.session.calls] == ["m1", "m2"] and g.model == "m2"
    assert all(h["x-goog-api-key"] == "SECRETKEY" for _, h, _ in g.session.calls)
    assert g.state.cooling("m1") > 0  # not asked again for hours


def test_429_moves_on_at_once_and_daily_quota_rests_until_tomorrow(tmp_path):
    g = make({"m1": [Resp(429, text='{"quotaId":"GenerateRequestsPerDayPerProjectPerModel"}')], "m2": [good()]}, tmp=tmp_path)
    g._call("p")
    assert len(g.session.calls) == 2
    assert g.state.cooling("m1") > 3600
    g2 = make({"m2": [good()]}, tmp=tmp_path)  # a later run reuses the saved state and never calls m1
    g2.state.d = g.state.d
    g2._call("p")
    assert [c[0] for c in g2.session.calls] == ["m2"]


def test_per_minute_429_rests_briefly(tmp_path):
    g = make({"m1": [Resp(429, text='{"retryDelay":"23s"}')], "m2": [good()]}, tmp=tmp_path)
    g._call("p")
    assert 20 < g.state.cooling("m1") < 40


def test_all_resting_gives_clear_error(tmp_path):
    g = make({"m1": [Resp(429)], "m2": [Resp(429)]}, tmp=tmp_path)
    for _ in range(2):
        try:
            g._call("p")
            raise AssertionError
        except RuntimeError as e:
            assert "every model" in str(e)


def test_503_is_retried_then_next_model(tmp_path):
    g = make({"m1": [Resp(503)] * 3, "m2": [good()]}, tmp=tmp_path)
    assert g._call("p") == {"1": 77} and len(g.session.calls) == 4


def test_timeout_is_retried_and_thinking_disabled(tmp_path):
    g = make({"gemini-3-flash": [requests.Timeout(), good('[{"jobid":"1","score":5}]')]}, chain=("gemini-3-flash",), tmp=tmp_path)
    assert g._call("p") == {"1": 5}
    assert g.session.calls[1][2]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}


def test_model_without_json_mode_is_retried_in_plain_text(tmp_path):
    g = make({"gemma": [Resp(400, text="JSON mode is not enabled for this model"), good()]}, chain=("gemma",), tmp=tmp_path)
    g._call("p")
    assert "responseMimeType" in g.session.calls[0][2]["generationConfig"]
    assert "responseMimeType" not in g.session.calls[1][2]["generationConfig"]


AVAILABLE = [{"id": i, "displayName": d} for i, d in [
    ("gemini-3.8-flash", "Gemini 3.8 Flash"), ("gemini-3.8-flash-lite-tts", "Gemini 3.8 Flash Lite TTS"),
    ("gemini-3-flash-preview", "Gemini 3 Flash Preview"), ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite"),
    ("gemini-4-neon", "Gemini 4 Neon"), ("gemma-4-31b-it", "Gemma 4 31B IT"), ("gemini-2.5-flash-lite", "Gemini 2.5 Flash Lite")]]


def test_chain_resolves_only_models_the_key_has_in_preference_order():
    chain = modelpool.resolve(AVAILABLE)
    assert chain == ["gemini-3.8-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemma-4-31b-it"]
    assert "gemini-3.8-flash-lite-tts" not in chain and "gemini-4-neon" not in chain  # TTS and zero-quota models are never chosen


def test_stable_model_beats_its_preview():
    avail = [{"id": "gemini-3-flash-preview", "displayName": "Gemini 3 Flash Preview"}, {"id": "gemini-3-flash", "displayName": "Gemini 3 Flash"}]
    assert modelpool.resolve(avail, ["Gemini 3 Flash"]) == ["gemini-3-flash"]


def test_model_list_is_cached(tmp_path):
    clock = [1000.0]
    st = modelpool.State(str(tmp_path / "s.json"), clock=lambda: clock[0])
    calls = []
    fetch = lambda: calls.append(1) or AVAILABLE  # noqa: E731
    st.models(fetch)
    st.models(fetch)
    assert len(calls) == 1
    clock[0] += modelpool.LIST_TTL + 1
    st.models(fetch)
    assert len(calls) == 2
