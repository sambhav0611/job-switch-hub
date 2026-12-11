"""Review site (runs on Render). It only reads/writes the Google Sheet; the VM worker does all Gmail work."""
from __future__ import annotations

import hmac
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from worker.jobhub import bizdays, contacts as contactlib, planner
from worker.jobhub.store import SheetStore

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
app = FastAPI()
templates.env.globals["asset_v"] = int(max((HERE / "static" / f).stat().st_mtime for f in ("app.js", "app.css")))
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SESSION_SECRET") or uuid.uuid4().hex,
                   max_age=7 * 86400, https_only=bool(os.environ.get("RENDER")), same_site="lax")


class CachedStore:
    """Reads are cached ~10s to stay inside the Sheets quota; any write clears the cache."""

    def __init__(self, inner, ttl=10):
        self.inner, self.ttl, self.cache = inner, ttl, {}

    def read(self, tab):
        hit = self.cache.get(tab)
        if hit and time.time() - hit[0] < self.ttl:
            return [dict(r) for r in hit[1]]
        rows = self.inner.read(tab)
        self.cache[tab] = (time.time(), rows)
        return [dict(r) for r in rows]

    def __getattr__(self, name):
        fn = getattr(self.inner, name)

        def wrapped(*a, **k):
            self.cache.clear()
            return fn(*a, **k)
        return wrapped


_store = None


def get_store():
    global _store
    if _store is None:
        _store = CachedStore(SheetStore(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"], os.environ["SHEET_ID"]))
    return _store


def authed(request: Request) -> bool:
    return bool(request.session.get("ok"))


def page(request: Request, name: str, **ctx):
    ctx.update(request=request, msg=request.query_params.get("msg", ""), path=request.url.path)
    return templates.TemplateResponse(request, name, ctx)


def back(path: str, msg: str):
    return RedirectResponse(f"{path}?msg={msg}", status_code=303)


@app.get("/login")
def login_form(request: Request):
    return page(request, "login.html")


@app.post("/login")
def login(request: Request, password: str = Form("")):
    expected = os.environ.get("SITE_PASSWORD", "")
    if expected and hmac.compare_digest(password.encode(), expected.encode()):
        request.session["ok"] = True
        return RedirectResponse("/", status_code=303)
    return back("/login", "Wrong password")


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def today(request: Request):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    return page(request, "today.html", plan=planner.build_plan(get_store()))


@app.post("/create-drafts")
async def create_drafts(request: Request):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    f = await request.form()
    plan = planner.build_plan(get_store())
    pairs = f.getlist("new")
    chosen_jobs = {p.split("|", 1)[0] for p in pairs}
    skip = [n["job"]["jobId"] for n in plan["new"] if n["job"]["jobId"] not in chosen_jobs and f.get(f"skip_{n['job']['jobId']}")]
    r = planner.submit(get_store(), pairs, f.getlist("fu"), f.getlist("cold"), skip)
    return back("/drafts", f"Queued {r['drafts_queued']} drafts. The VM creates them within a few minutes.")


@app.post("/jobs/nomail")
def no_mail(request: Request, jobId: str = Form(...), undo: str = Form("")):
    if not authed(request):
        return JSONResponse({"ok": False}, status_code=401) if request.headers.get("x-fetch") else RedirectResponse("/login", status_code=303)
    get_store().update_rows("Jobs", "jobId", {jobId: {"mailStatus": "" if undo else "SKIPPED"}})
    return JSONResponse({"ok": True}) if request.headers.get("x-fetch") else RedirectResponse("/today", status_code=303)


@app.get("/drafts")
def drafts(request: Request):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    s = get_store()
    out = s.read("Outreach")
    queue = [q for q in s.read("Queue") if q.get("status") in ("PENDING", "FAILED")][-30:]
    return page(request, "drafts.html", drafted=[o for o in out if o.get("state") == "DRAFTED"],
                busy=[o for o in out if o.get("state") in ("DRAFTING", "SENDING")],
                errors=[o for o in out if o.get("state") == "ERROR"], queue=queue,
                plan=planner.build_plan(s))


@app.post("/send")
async def send(request: Request):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    f = await request.form()
    ids = f.getlist("id")
    if f.get("action") == "discard":
        return back("/drafts", f"Discarding {planner.request_discard(get_store(), ids)} drafts")
    return back("/drafts", f"Queued {planner.request_send(get_store(), ids)} mails for sending")


JOB_VIEWS = [("new", "New (HIGH)"), ("applied", "Applied"), ("skipped", "Skipped"), ("low", "Low score"), ("filtered", "Filtered out"), ("all", "All")]
JOB_STATUS = {"new": {"HIGH"}, "applied": {"APPLIED"}, "skipped": {"SKIPPED"}, "low": {"LOW"}, "filtered": {"FILTERED"}}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return -1.0


@app.get("/jobs")
def jobs(request: Request, view: str = "new", q: str = "", profile: str = "", sort: str = "found", p: int = 1):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    s = get_store()
    allrows = s.read("Jobs")
    counts = {v: 0 for v, _ in JOB_VIEWS}
    for j in allrows:
        st = str(j.get("status", "")).upper()
        counts["all"] += 1
        for v, sts in JOB_STATUS.items():
            if st in sts:
                counts[v] += 1
    rows = [j for j in allrows if view == "all" or str(j.get("status", "")).upper() in JOB_STATUS.get(view, set())]
    if profile:
        rows = [j for j in rows if j.get("profile") == profile]
    if q.strip():
        needle = q.strip().lower()
        rows = [j for j in rows if needle in f"{j.get('title')} {j.get('company')} {j.get('location')} {j.get('notes')}".lower()]
    rows.sort(key=(lambda j: _num(j.get("score"))) if sort == "score" else (lambda j: str(j.get("foundAt", ""))), reverse=True)
    mail: dict[str, list[str]] = {}
    for o in s.read("Outreach"):
        if o.get("jobId"):
            mail.setdefault(str(o["jobId"]), []).append(str(o.get("state", "")))
    per = 40
    pages = max(1, -(-len(rows) // per))
    p = min(max(p, 1), pages)
    return page(request, "jobs.html", jobs=rows[(p - 1) * per:p * per], views=JOB_VIEWS, view=view, counts=counts, q=q,
                profile=profile, sort=sort, p=p, pages=pages, total=len(rows), mail=mail,
                profiles=sorted({j.get("profile") for j in allrows if j.get("profile")}))


@app.post("/jobs/mark")
def mark_job(request: Request, jobId: str = Form(...), to: str = Form(...), back_to: str = Form("/jobs")):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    stamp = datetime.now(bizdays.IST).strftime("%Y-%m-%d %H:%M:%S")
    upd = {"APPLIED": {"status": "APPLIED", "applied": "Y", "appliedAt": stamp},
           "SKIPPED": {"status": "SKIPPED", "mailStatus": "SKIPPED"},
           "HIGH": {"status": "HIGH", "applied": "", "appliedAt": "", "mailStatus": ""},
           "LOW": {"status": "LOW", "applied": "", "appliedAt": "", "mailStatus": ""}}.get(to)
    if upd is None:
        return back("/jobs", "Unknown action")
    get_store().update_rows("Jobs", "jobId", {jobId: upd})
    if request.headers.get("x-fetch"):
        return JSONResponse({"ok": True, "status": upd["status"]})
    return RedirectResponse(back_to if back_to.startswith("/jobs") else "/jobs", status_code=303)


@app.post("/jobs/skills")
def job_skills(request: Request, jobId: str = Form(...), skills: list[str] = Form(default=[]), extra: str = Form(""),
               back_to: str = Form("/jobs")):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    store = get_store()
    row = next((r for r in store.read("Jobs") if str(r.get("jobId")) == jobId), None)
    chosen = [x.strip() for x in [*skills, *extra.split(",")] if x.strip()]
    target = back_to if back_to.startswith("/jobs") else "/jobs"
    if row is None or not chosen:
        return RedirectResponse(target, status_code=303)
    approved = list(dict.fromkeys([x.strip() for x in str(row.get("approvedSkills") or "").split(",") if x.strip()] + chosen))
    store.update_rows("Jobs", "jobId", {jobId: {"approvedSkills": ", ".join(approved), "tailorRedo": "Y",
                                                "tailorNote": "regenerating with: " + ", ".join(chosen)}})
    return RedirectResponse(target, status_code=303)


@app.post("/jobs/note")
def job_note(request: Request, jobId: str = Form(...), notes: str = Form(""), back_to: str = Form("/jobs")):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    get_store().update_rows("Jobs", "jobId", {jobId: {"notes": notes.strip()}})
    if request.headers.get("x-fetch"):
        return JSONResponse({"ok": True})
    return RedirectResponse(back_to if back_to.startswith("/jobs") else "/jobs", status_code=303)


@app.get("/recruiters")
def recruiters(request: Request):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    s = get_store()
    rows = contactlib.read_all(s)
    return page(request, "recruiters.html", contacts=rows[-60:][::-1], total=len(rows), tabs=contactlib.tabs(s))


@app.post("/recruiters/add")
def add_recruiter(request: Request, linkedinUrl: str = Form(""), company: str = Form(""), name: str = Form(""),
                  email: str = Form(""), lane: str = Form("JOB"), tab: str = Form("Contacts")):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    urls = [u.strip() for u in linkedinUrl.replace(",", "\n").splitlines() if u.strip()] or [""]
    if not company.strip() or (not any(urls) and not email.strip()):
        return back("/recruiters", "Company and a LinkedIn URL (or email) are required")
    stamp = datetime.now(bizdays.IST).strftime("%Y-%m-%d")
    rows = [{"recruiterId": "R_" + uuid.uuid4().hex[:8], "name": name, "company": company.strip(), "linkedinUrl": u,
             "email": email.strip(), "emailStatus": "PROBABLE" if email.strip() else "", "lane": "COLD" if lane == "COLD" else "",
             "addedAt": stamp} for u in urls]
    s = get_store()
    if tab not in contactlib.tabs(s):
        return back("/recruiters", "Unknown contacts tab")
    s.append(tab, rows)
    return back("/recruiters", f"Added {len(rows)} to {tab}. Emails get found automatically within ~20 min.")


@app.get("/status")
def status(request: Request):
    if not authed(request):
        return RedirectResponse("/login", status_code=303)
    s = get_store()
    cfg = planner.cfg_of(s)
    counts: dict[str, int] = {}
    for o in s.read("Outreach"):
        counts[o.get("state", "")] = counts.get(o.get("state", ""), 0) + 1
    plan = planner.build_plan(s)
    return page(request, "status.html", cfg=cfg, counts=counts, sent_today=plan["sent_today"], cap=plan["cap"], mode=plan["mode"],
                beats={k: cfg.get(k, "never") for k in ("lastMailerAt", "lastSyncAt", "lastEnrichAt", "lastTailorAt")})
