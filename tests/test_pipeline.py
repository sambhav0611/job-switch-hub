from datetime import datetime

from worker.jobhub import filters, gemini, linkedin as li, pipeline
from worker.jobhub.store import MemoryStore


def test_title_filter():
    ph = filters.title_phrases('"SDE II" OR "backend engineer"')
    assert filters.title_ok("Senior Backend Engineer - Payments", ph)
    assert not filters.title_ok("Data Analyst", ph)


def test_experience_filter():
    ok = filters.experience_ok
    assert ok("We need 4-6 years of experience in Java", 3, 8)
    assert not ok("Minimum 12+ years of experience", 3, 8)       # too senior
    assert not ok("0-2 years of experience required", 3, 8)      # too junior
    assert ok("Company founded 25 years ago. 5+ years experience", 3, 8)
    assert ok("No numbers here", 3, 8)


def test_parse_scores_tolerates_noise():
    assert gemini.parse_scores('```json\n[{"jobid":"1","score":88},{"jobid":"2","score":"x"}]```') == {"1": 88}


class FakeClient:
    def __init__(self, jobs, desc="5+ years of experience in Java and distributed systems", block_posting_after=None):
        self.jobs, self.desc, self.limit = jobs, desc, block_posting_after
        self.searches, self.postings = [], 0

    def search(self, params):
        self.searches.append(params)
        return self.jobs if params["start"] == 0 else []

    def posting(self, job):
        if self.limit is not None and self.postings >= self.limit:
            raise li.Blocked("429")
        self.postings += 1
        return {"description": self.desc, "closed": False}


class FakeGemini:
    def __init__(self, scores=None, fail=False):
        self.scores, self.fail, self.calls = scores or {}, fail, 0

    def score(self, template, jobs, **vars):
        self.calls += 1
        self.last = (template, vars)
        if self.fail:
            raise RuntimeError("down")
        return {j.job_id: self.scores.get(j.job_id, 10) for j in jobs}


class FakeTG:
    def __init__(self):
        self.sent, self.jobs = [], []

    def send(self, t):
        self.sent.append(t)

    def send_job(self, text, job_id, url):
        self.jobs.append((text, job_id, url))


def J(i, title="Backend Engineer", company="Acme"):
    return li.Job(i, title, company, "Dubai", f"https://www.linkedin.com/jobs/view/{i}", company_id="acme")


def store_with(profile_extra=None):
    s = MemoryStore()
    s.ensure()
    prof = {"profile": "Dubai", "active": "TRUE", "location": "Dubai", "title": "Backend Engineer",
            "jobType": "Full time", "postedWithin": "Past 24 hours", "companiesTab": "",
            "minExp": 3, "maxExp": 8, "minScore": 75, "maxScore": 100, "promptCode": ""}
    prof.update(profile_extra or {})
    s.append("SearchProfiles", [prof])
    s.tabs["Resume"] = [{"text": "Java engineer"}]
    return s


NOW = datetime(2026, 11, 29, 12, 0)


def test_run_scores_saves_and_digests():
    s, tg = store_with(), FakeTG()
    client = FakeClient([J("1"), J("2"), J("3", title="Data Analyst")])
    out = pipeline.run(s, client, FakeGemini({"1": 90, "2": 40}), tg, NOW, log=lambda *_: None)
    assert out["new"] == 2 and out["high"] == 1 and out["low"] == 1
    assert {r["jobId"]: r["status"] for r in s.read("Jobs")} == {"1": "HIGH", "2": "LOW", "3": "FILTERED"}
    assert "Backend Engineer" in tg.jobs[0][0] and "linkedin.com/jobs/view/1" in tg.jobs[0][2]
    assert [c["company"] for c in s.read("Discovered Companies")] == ["Acme"]  # discovered, needs recruiters


def test_dedup_second_run_is_quiet():
    s, tg = store_with(), FakeTG()
    pipeline.run(s, FakeClient([J("1")]), FakeGemini({"1": 90}), tg, NOW, log=lambda *_: None)
    tg.sent.clear(); tg.jobs.clear()
    g = FakeGemini()
    out = pipeline.run(s, FakeClient([J("1")]), g, tg, NOW, log=lambda *_: None)
    assert out["new"] == 0 and g.calls == 0 and tg.sent == [] and tg.jobs == []


def test_ai_failure_still_shows_jobs():
    s, tg = store_with(), FakeTG()
    out = pipeline.run(s, FakeClient([J("1")]), FakeGemini(fail=True), tg, NOW, log=lambda *_: None)
    assert out["ai_failed"] and out["high"] == 1
    assert "AI unavailable" in tg.jobs[0][0]


def test_block_midway_scores_what_was_fetched():
    s, tg = store_with(), FakeTG()
    client = FakeClient([J("1"), J("2"), J("3")], block_posting_after=1)
    out = pipeline.run(s, client, FakeGemini({"1": 90}), tg, NOW, log=lambda *_: None)
    assert out["blocked"] and out["new"] == 1
    assert "throttled" in tg.sent[0]


def test_company_tab_drives_filter_and_search_params():
    s = store_with({"profile": "India", "location": "India", "companiesTab": "Companies India"})
    s.tabs["Companies India"] = [{"Company": "Google", "CompanyID": "1441", "Active": "TRUE"},
                                 {"Company": "Off", "CompanyID": "9", "Active": "FALSE"},
                                 {"Company": "Blank", "CompanyID": "77", "Active": ""}]
    client = FakeClient([J("1")])
    pipeline.run(s, client, FakeGemini({"1": 90}), FakeTG(), NOW, log=lambda *_: None)
    p = client.searches[0]
    assert p["f_C"] == "1441,77" and p["location"] == "India" and p["f_JT"] == "F" and p["f_TPR"] == "r86400"
    assert s.read("Discovered Companies") == []  # company-tab searches don't auto-discover


def test_missing_company_tab_and_bad_values_are_reported_not_crashed():
    s, tg = store_with({"companiesTab": "Nope", "jobType": "Fulltimee"}), FakeTG()
    out = pipeline.run(s, FakeClient([J("1")]), FakeGemini(), tg, NOW, log=lambda *_: None)
    assert out["config_errors"] == 1 and out["new"] == 0
    assert "jobType" in tg.sent[0]


def test_score_range_and_custom_prompt():
    s, tg, g = store_with({"minScore": 60, "maxScore": 85, "promptCode": "STRICT"}), FakeTG(), FakeGemini({"1": 90, "2": 70})
    s.append("Prompts", [{"promptCode": "STRICT", "prompt": "Be harsh. {{resume}} {{jobs}}"}])
    pipeline.run(s, FakeClient([J("1"), J("2")]), g, tg, NOW, log=lambda *_: None)
    assert {r["jobId"]: r["status"] for r in s.read("Jobs")} == {"1": "LOW", "2": "HIGH"}  # 90 is above maxScore
    assert g.last[0].startswith("Be harsh") and g.last[1]["resume"] == "Java engineer"


def test_empty_resume_alerts():
    s, tg = store_with(), FakeTG()
    s.tabs["Resume"] = []
    pipeline.run(s, FakeClient([J("1")]), FakeGemini(), tg, NOW, log=lambda *_: None)
    assert "no resume" in tg.sent[0]


def test_resume_from_url_beats_tab_and_feeds_prompt():
    s, tg, g = store_with(), FakeTG(), FakeGemini({"1": 90})
    s.append("Config", [{"setting": "resumeUrl", "value": "https://example.com/cv.pdf"}])
    pipeline.run(s, FakeClient([J("1")]), g, tg, NOW, log=lambda *_: None, resume_loader=lambda u: f"CV from {u}")
    assert g.last[1]["resume"] == "CV from https://example.com/cv.pdf"


def test_bad_resume_url_falls_back_to_tab_with_warning():
    def boom(u):
        raise ValueError("403")
    s, tg = store_with(), FakeTG()
    s.append("Config", [{"setting": "resumeUrl", "value": "https://x/cv"}])
    out = pipeline.run(s, FakeClient([J("1")]), FakeGemini({"1": 90}), tg, NOW, log=lambda *_: None, resume_loader=boom)
    assert out["new"] == 1 and "could not read resumeUrl" in tg.sent[0]
