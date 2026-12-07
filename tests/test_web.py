from fastapi.testclient import TestClient

from tests.test_mail import FakeGmail, make_store, run_mailer
from web import app as webapp


def client(monkeypatch):
    s = make_store()
    monkeypatch.setattr(webapp, "get_store", lambda: s)
    monkeypatch.setenv("SITE_PASSWORD", "pw")
    return TestClient(webapp.app, follow_redirects=False), s


def login(c):
    assert c.post("/login", data={"password": "pw"}).headers["location"] == "/"


def test_requires_login(monkeypatch):
    c, _ = client(monkeypatch)
    assert c.get("/").headers["location"] == "/login"
    assert "Wrong" in c.post("/login", data={"password": "x"}, follow_redirects=True).text


def test_review_flow_through_site(monkeypatch):
    c, s = client(monkeypatch)
    login(c)
    assert "SDE II" in c.get("/").text
    r = c.post("/create-drafts", data={"new": ["J1|R1"]})
    assert r.status_code == 303 and s.read("Queue")[0]["action"] == "DRAFT"
    g = FakeGmail()
    run_mailer(s, g)
    assert "Priya" in c.get("/drafts").text
    oid = s.read("Outreach")[0]["outreachId"]
    c.post("/send", data={"id": [oid], "action": "send"})
    assert s.read("Outreach")[0]["state"] == "SENDING"
    for p in ("/jobs", "/recruiters", "/status"):
        assert c.get(p).status_code == 200


def test_add_recruiter_and_mark_job(monkeypatch):
    c, s = client(monkeypatch)
    login(c)
    c.post("/recruiters/add", data={"linkedinUrl": "https://linkedin.com/in/a\nhttps://linkedin.com/in/b", "company": "Zed"})
    assert sum(1 for x in s.read("Contacts") if x["company"] == "Zed") == 2
    c.post("/jobs/mark", data={"jobId": "J2", "to": "APPLIED"})
    assert next(j for j in s.read("Jobs") if j["jobId"] == "J2")["applied"] == "Y"


def test_jobs_page_views_filters_and_actions(monkeypatch):
    c, s = client(monkeypatch)
    login(c)
    assert "SDE" in c.get("/jobs?view=new").text and "Acme Inc" not in c.get("/jobs?view=new").text
    assert "Acme Inc" in c.get("/jobs?view=applied").text
    assert "Acme Inc" in c.get("/jobs?view=all&q=acme").text
    c.post("/jobs/mark", data={"jobId": "J1", "to": "HIGH"})
    assert next(j for j in s.read("Jobs") if j["jobId"] == "J1")["status"] == "HIGH"
    c.post("/jobs/note", data={"jobId": "J1", "notes": "call back"})
    assert "call back" in c.get("/jobs?view=all").text


def test_approve_missing_skills_queues_regeneration(monkeypatch):
    c, s = client(monkeypatch)
    login(c)
    s.update_rows("Jobs", "jobId", {"J1": {"tailoredUrl": "u", "tailoredFileId": "F1", "missingSkills": "Kafka, Kubernetes"}})
    assert "tick the ones" in c.get("/jobs?view=all").text
    c.post("/jobs/skills", data={"jobId": "J1", "skills": ["Kafka"], "extra": "Redis, Go"})
    j = next(r for r in s.read("Jobs") if r["jobId"] == "J1")
    assert j["approvedSkills"] == "Kafka, Redis, Go" and j["tailorRedo"] == "Y"
    c.post("/jobs/skills", data={"jobId": "J1", "skills": ["Kubernetes"]})
    assert next(r for r in s.read("Jobs") if r["jobId"] == "J1")["approvedSkills"] == "Kafka, Redis, Go, Kubernetes"
