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


def test_no_mail_button_removes_job_from_today_immediately(monkeypatch):
    c, s = client(monkeypatch)
    login(c)
    assert "No mail needed" in c.get("/").text
    r = c.post("/jobs/nomail", data={"jobId": "J1"}, headers={"x-fetch": "1"})
    assert r.json() == {"ok": True}
    assert next(j for j in s.read("Jobs") if j["jobId"] == "J1")["mailStatus"] == "SKIPPED"
    assert "SDE II" not in c.get("/").text
    c.post("/jobs/nomail", data={"jobId": "J1", "undo": "1"}, headers={"x-fetch": "1"})
    assert "SDE II" in c.get("/").text


def test_each_profile_uses_its_own_contacts_tab(monkeypatch):
    from worker.jobhub import planner
    c, s = client(monkeypatch)
    s.append("SearchProfiles", [{"profile": "India", "contactsTab": "Contacts India"},
                                {"profile": "Dubai", "contactsTab": "Contacts Dubai"}])
    s.tabs["Jobs"][0]["profile"] = "Dubai"
    s.append("Contacts India", [{"recruiterId": "RI", "name": "In", "company": "Acme", "email": "i@a.com", "emailStatus": "VALID"}])
    s.append("Contacts Dubai", [{"recruiterId": "RD", "name": "Du", "company": "Acme", "email": "d@a.com", "emailStatus": "VALID"}])
    plan = planner.build_plan(s)
    assert [x["recruiterId"] for x in plan["new"][0]["candidates"]] == ["RD"]
    s.tabs["Jobs"][0]["profile"] = "India"
    assert [x["recruiterId"] for x in planner.build_plan(s)["new"][0]["candidates"]] == ["RI"]
    login(c)
    c.post("/recruiters/add", data={"linkedinUrl": "https://linkedin.com/in/z", "company": "Zed", "tab": "Contacts Dubai"})
    assert any(x["company"] == "Zed" for x in s.read("Contacts Dubai"))
    planner.submit(s, ["J1|RI"], [], [])
    assert s.read("Outreach")[0]["recruiterId"] == "RI"
