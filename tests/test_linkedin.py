from pathlib import Path

from worker.jobhub import linkedin as li

FX = Path(__file__).parent / "fixtures"


def test_search_params_with_companies():
    p = li.build_search_params("sde", "India", 3600, ["1", "2"], job_types=["F", "C"])
    assert p["f_C"] == "1,2" and p["f_TPR"] == "r3600" and p["location"] == "India" and p["f_JT"] == "F,C"
    assert "geoId" not in p and "f_C" not in li.build_search_params("sde", "India")


def test_parse_search_results():
    jobs = li.parse_search_results((FX / "search.html").read_text())
    assert len(jobs) >= 5
    assert all(j.job_id.isdigit() and j.title and j.url.endswith(j.job_id) for j in jobs)


def test_parse_posting_description():
    d = li.parse_posting((FX / "posting.html").read_text())
    assert len(d["description"]) > 200


def test_challenge_detection():
    assert li.is_challenge('<html><head><meta http-equiv="refresh" content="1;url=x" /></head>')
    assert not li.is_challenge((FX / "posting.html").read_text())


class FakeResp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self, resps):
        self.resps = list(resps)
        self.calls = 0
        self.urls = []

    def get(self, url, *a, **k):
        self.calls += 1
        self.urls.append(url)
        return self.resps.pop(0)


def _client(resps, **kw):
    sleeps = []
    c = li.PoliteClient(FakeSession(resps), sleep=sleeps.append, rand=lambda a, b: a, log=lambda *_: None, **kw)
    return c, sleeps


def test_retries_after_429_then_succeeds():
    ok = (FX / "search.html").read_text()
    c, sleeps = _client([FakeResp(429), FakeResp(200, ok)], backoff=(45, 120))
    assert len(c.search({})) >= 5
    assert 45 in sleeps and c.blocks == 0


def test_circuit_breaker_stops_after_repeated_blocks():
    c, _ = _client([FakeResp(429)] * 5, backoff=(1, 1, 1, 1), max_blocks=3)
    try:
        c.search({})
        raise AssertionError("should have raised")
    except li.Blocked as e:
        assert "giving up" in str(e)
    assert c.session.calls == 3


def test_tracked_link_is_preferred():
    j = li.Job("1", "t", "c", "l", "https://www.linkedin.com/jobs/view/1", link="https://x/y?trackingId=z")
    c, _ = _client([FakeResp(200, (FX / "posting.html").read_text())])
    c.posting(j)
    assert c.session.urls == ["https://x/y?trackingId=z"]


def test_polite_client_logs_context_gaps_and_summary(monkeypatch):
    import requests
    from worker.jobhub import linkedin as li

    seq = iter(["blocked", "ok"])

    def fake_get(session, url, params=None):
        if next(seq) == "blocked":
            raise li.Blocked("HTTP 429 from LinkedIn")
        return "<html></html>"

    monkeypatch.setattr(li, "_get", fake_get)
    logs = []
    c = li.PoliteClient(session=requests.Session(), sleep=lambda *_: None, rand=lambda a, b: a, log=logs.append)
    c.ctx = "India / group 1/2 / page 2"
    c.search({})
    assert any("[blocked] search [India / group 1/2 / page 2]" in m and "first request" in m for m in logs)
    assert any("[backoff]" in m for m in logs) and any(m.startswith("[ok] search") and "retry 1" in m for m in logs)
    assert "search: 1 ok, 1 blocked" in c.summary()
