import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from pypdf import PdfReader

from worker.jobhub import resume_pdf, tailor
from worker.jobhub.drive import Drive
from worker.jobhub.store import MemoryStore

BASE = ("Asha Rao asha@example.com +91 99999 99999 Bengaluru\nExperience\nSenior Engineer, Acme Corp 2021-2025\n"
        "Built Java Spring Boot microservices on AWS handling 2M requests/day. Mentored 3 engineers.\n"
        "B.Tech Computer Science, NIT Trichy 2016-2020 " + "padding " * 40)


def resume_json(**kw):
    d = {"name": "Asha Rao", "contact": ["asha@example.com", "+91 99999 99999"], "headline": "Backend Engineer, 4 years",
         "summary": "Backend engineer building Java microservices on AWS.",
         "skills": [{"group": "Languages", "items": ["Java", "SQL"]}, {"group": "Cloud", "items": ["Amazon Web Services (AWS)"]}],
         "experience": [{"company": "Acme Corp", "title": "Senior Engineer", "location": "Bengaluru", "dates": "2021 - 2025",
                         "bullets": [f"Built Java Spring Boot microservices on AWS serving 2M requests per day, item {i}" for i in range(6)]}],
         "projects": [], "education": [{"school": "NIT Trichy", "degree": "B.Tech Computer Science", "dates": "2016 - 2020", "details": ""}],
         "certifications": [], "jd_keywords": {"hard": ["Java", "AWS", "Kafka"], "soft": ["mentoring"]}, "gaps": ["Kafka"]}
    d.update(kw)
    return d


class FakeGemini:
    def __init__(self, data):
        self.data, self.prompts = data, []

    def generate_json(self, prompt, temperature=0, fallback=False):
        self.prompts.append(prompt)
        return json.dumps(self.data) if isinstance(self.data, dict) else self.data


class FakeDrive:
    def __init__(self):
        self.uploads, self.deleted = [], []

    def ensure_folder(self, name, folder_id=""):
        return folder_id or "FOLDER1"

    def upload_pdf(self, name, data, folder, public=False):
        self.uploads.append((name, data, folder, public))
        return {"id": f"F{len(self.uploads)}", "url": f"https://drive.google.com/file/d/F{len(self.uploads)}/view"}

    def delete_file(self, file_id):
        self.removed = getattr(self, "removed", []) + [file_id]

    def delete_older_than(self, folder, days, now=None):
        return list(self.deleted)


def store_with_job(**job):
    s = MemoryStore()
    s.tabs["Config"] = []
    s.tabs["Resume"] = [{"text": BASE}]
    s.tabs["Jobs"] = [{"jobId": "1", "title": "Backend Engineer", "company": "Zeta", "location": "Dubai", "status": "HIGH",
                       "foundAt": "2026-12-06 10:00", **job}]
    s.tabs["JD"] = [{"jobId": "1", "description": "Need Java, AWS, Kafka. Mentoring juniors."}]
    return s


def test_pdf_is_one_page_and_extractable():
    data = resume_json()
    pdf, _ = resume_pdf.one_page(data)
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) == 1
    text = reader.pages[0].extract_text()
    assert "Asha Rao" in text and "Amazon Web Services (AWS)" in text and "EXPERIENCE" in text


def test_long_resume_is_trimmed_to_one_page():
    data = resume_json()
    data["experience"][0]["bullets"] = [f"Delivered feature number {i} using Java and AWS across several teams with measurable impact on latency and cost" for i in range(60)]
    pdf, trimmed = resume_pdf.one_page(data)
    assert len(PdfReader(io.BytesIO(pdf)).pages) == 1 and trimmed > 0


def test_coverage_and_grounding():
    pct, missing = resume_pdf.coverage(resume_json(), ["Java", "AWS", "Kafka", "mentoring"])
    assert pct == 50 and missing == ["Kafka", "mentoring"]
    assert resume_pdf.grounded(resume_json(), BASE) == []
    fake = resume_json(experience=[{"company": "Google", "title": "x", "bullets": ["y"]}])
    assert resume_pdf.grounded(fake, BASE) == ["Google"]


def test_run_tailors_and_links_job():
    s, d, g = store_with_job(), FakeDrive(), FakeGemini(resume_json())
    out = tailor.run(s, g, d)
    assert out["made"] == 1
    job = s.read("Jobs")[0]
    assert job["tailoredUrl"].endswith("/view") and job["tailoredFileId"] == "F1" and job["atsMatch"] == "50%"
    assert "Kafka" in job["tailorNote"]
    assert d.uploads[0][0].endswith(".pdf") and d.uploads[0][2] == "FOLDER1"
    assert "Zeta" in g.prompts[0] and "Need Java" in g.prompts[0] and "Asha Rao" in g.prompts[0]
    assert {r["setting"]: r["value"] for r in s.read("Config")}["resumeFolderId"] == "FOLDER1"
    assert tailor.run(s, g, d)["made"] == 0  # already has a resume


def test_invented_employer_is_rejected_and_retries_are_capped():
    s, d = store_with_job(), FakeDrive()
    g = FakeGemini(resume_json(experience=[{"company": "Google", "title": "x", "dates": "", "bullets": ["y"]}]))
    for _ in range(5):
        tailor.run(s, g, d)
    job = s.read("Jobs")[0]
    assert not d.uploads and job["tailorNote"].startswith("FAILED 3/3") and len(g.prompts) == 3


def test_only_new_jobs_and_off_switch():
    s = store_with_job(status="LOW")
    assert tailor.run(s, FakeGemini(resume_json()), FakeDrive())["made"] == 0
    s = store_with_job()
    s.tabs["Config"] = [{"setting": "tailorEnabled", "value": "FALSE"}]
    assert tailor.run(s, FakeGemini(resume_json()), FakeDrive())["skipped"]


def test_cleanup_clears_links_of_deleted_files():
    s, d = store_with_job(tailoredUrl="u", tailoredFileId="F9"), FakeDrive()
    d.deleted = ["F9"]
    tailor.run(s, FakeGemini(resume_json()), d)
    job = s.read("Jobs")[0]
    assert job["tailoredUrl"] == "" and job["tailorNote"].startswith("resume expired")


class Resp:
    def __init__(self, j, ok=True, status=200):
        self.j, self.ok, self.status_code, self.text, self.content = j, ok, status, json.dumps(j), b"1"

    def json(self):
        return self.j


class FakeSession:
    def __init__(self, files):
        self.calls, self.files = [], files

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw.get("params")))
        if method == "GET":
            return Resp({"files": self.files})
        return Resp({})


def test_drive_deletes_only_files_older_than_cutoff():
    sess = FakeSession([{"id": "a"}, {"id": "b"}])
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    assert Drive(lambda: "tok", sess).delete_older_than("FOLD", 7, now) == ["a", "b"]
    q = sess.calls[0][2]["q"]
    assert "'FOLD' in parents" in q and "createdTime < '2026-12-03T00:00:00Z'" in q
    assert [c[0] for c in sess.calls] == ["GET", "DELETE", "DELETE"]


def test_mailer_still_uses_base_resume_url():
    from worker.jobhub import mailer
    src = open(mailer.__file__).read()
    assert "tailored" not in src.lower()


def test_missing_skills_are_offered_then_approved_skills_regenerate():
    s, d, g = store_with_job(), FakeDrive(), FakeGemini(resume_json())
    tailor.run(s, g, d)
    job = s.read("Jobs")[0]
    assert "Kafka" in job["missingSkills"] and "mentoring" in job["missingSkills"]
    s.update_rows("Jobs", "jobId", {"1": {"approvedSkills": "Kafka", "tailorRedo": "Y"}})
    g2 = FakeGemini(resume_json(skills=[{"group": "Languages", "items": ["Java", "Kafka"]}, {"group": "Cloud", "items": ["AWS"]}]))
    out = tailor.run(s, g2, d)
    job = s.read("Jobs")[0]
    assert out["made"] == 1 and len(d.uploads) == 2 and d.removed == ["F1"]
    assert "USER-CONFIRMED SKILLS" in g2.prompts[0] and "Kafka" in g2.prompts[0].split("USER-CONFIRMED")[1]
    assert job["tailoredFileId"] == "F2" and job["tailorRedo"] == "" and "Kafka" not in job["missingSkills"]
    assert job["atsMatch"] == "75%" and "added by you: Kafka" in job["tailorNote"]


def test_redo_failure_keeps_old_resume_and_stops_after_three():
    s, d = store_with_job(tailoredUrl="old", tailoredFileId="F0", tailorRedo="Y", approvedSkills="Kafka"), FakeDrive()
    g = FakeGemini("not json")
    for _ in range(5):
        tailor.run(s, g, d)
    job = s.read("Jobs")[0]
    assert job["tailoredUrl"] == "old" and job["tailorRedo"] == "" and len(g.prompts) == 3 and not d.uploads


class Flaky:
    """Primary model always 429s; the next one answers."""
    def __init__(self):
        self.urls = []

    def post(self, url, **kw):
        self.urls.append(url)
        if "gemini-3-flash-preview" in url:
            return Resp({"error": "quota"}, ok=False, status=429)
        return Resp({"candidates": [{"content": {"parts": [{"text": "{}"}]}}]})


def test_tailor_falls_back_to_another_model_on_429_but_scoring_does_not():
    from worker.jobhub.gemini import Gemini
    g = Gemini("k", session=Flaky(), sleep=lambda s: None, log=lambda m: None)
    assert g.generate_json("p", fallback=True) == "{}"
    assert "gemini-2.5-flash" in g.session.urls[-1]
    g2 = Gemini("k", session=Flaky(), sleep=lambda s: None, log=lambda m: None)
    with pytest.raises(RuntimeError):
        g2.generate_json("p")


def test_gemini_outage_pauses_the_worker():
    s, d = store_with_job(), FakeDrive()

    class Down:
        def generate_json(self, *a, **k):
            raise RuntimeError("Gemini unavailable")

    now = datetime(2026, 12, 7, 19, 0)
    assert tailor.run(s, Down(), d, now=now)["skipped"]
    g = FakeGemini(resume_json())
    assert "paused" in tailor.run(s, g, d, now=now + timedelta(minutes=10))["skipped"] and not g.prompts
    assert tailor.run(s, g, d, now=now + timedelta(minutes=31))["made"] == 1
