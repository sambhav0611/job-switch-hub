"""Tailor the base resume to each matched job, upload the PDF to Drive, and delete old ones.
  python -m worker.jobhub.tailor        # cron every 10 min under flock
Env: GOOGLE_SERVICE_ACCOUNT_JSON, SHEET_ID, GEMINI_API_KEY, GMAIL_CLIENT_ID/SECRET/REFRESH_TOKEN (needs the drive.file scope).
Mails never use these files: the mailer keeps attaching the base resume from Config resumeUrl."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta

from . import bizdays, linkedin as li, resume_pdf, spec as specmod
from .drive import DriveError
from .pipeline import load_resume
from .planner import num
from .spec import truthy

MAX_TRIES = 3
CLEANUP_EVERY_HOURS = 6
MAX_DESC = 8000


def fill(template: str, **v) -> str:
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(v.get(m.group(1), "")), template)


def parse_resume_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model returned no JSON")
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise ValueError(f"model returned invalid JSON ({e})") from e
    if not isinstance(data, dict) or not data.get("name") or not data.get("experience"):
        raise ValueError("model JSON lacks name or experience")
    return data


def file_name(name: str, company: str, title: str) -> str:
    safe = lambda s: re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")  # noqa: E731
    return "_".join(x for x in (safe(name), safe(company)[:30], safe(title)[:30]) if x)[:90] + ".pdf"


def split_skills(v) -> list[str]:
    return list(dict.fromkeys(x.strip() for x in str(v or "").split(",") if x.strip()))


def approved_block(skills: list[str]) -> str:
    if not skills:
        return ""
    return ("\n\n## USER-CONFIRMED SKILLS (these override the truth rule, for these skills only)\n"
            f"The candidate confirmed they have worked with: {', '.join(skills)}.\n"
            "Add each one to the skills section using the JD's exact wording, and work it into the most relevant existing "
            "experience bullet where it plausibly fits. Do not invent new metrics, employers or projects for them, and do "
            "not list them under \"gaps\".")


def tries(note: str) -> int:
    m = re.match(r"FAILED (\d+)/", note or "")
    return int(m.group(1)) if m else 0


def cleanup(store, drive, folder_id: str, days: int, now: datetime, log) -> int:
    """Delete week-old files in the folder and blank their links in the Jobs tab."""
    deleted = set(drive.delete_older_than(folder_id, days))
    if deleted:
        ups = {str(r["jobId"]): {"tailoredUrl": "", "tailoredFileId": "", "tailorNote": f"resume expired (deleted after {days} days)"}
               for r in store.read("Jobs") if str(r.get("tailoredFileId", "")) in deleted}
        store.update_rows("Jobs", "jobId", ups)
    store.set_config("lastTailorCleanupAt", now.strftime("%Y-%m-%d %H:%M:%S"))
    log(f"cleanup: deleted {len(deleted)} resume(s) older than {days} days")
    return len(deleted)


def _due(cfg: dict, now: datetime) -> bool:
    last = str(cfg.get("lastTailorCleanupAt") or "")
    try:
        return now.replace(tzinfo=None) - datetime.strptime(last, "%Y-%m-%d %H:%M:%S") >= timedelta(hours=CLEANUP_EVERY_HOURS)
    except ValueError:
        return True


def run(store, gemini, drive, now: datetime | None = None, log=print, client=None, resume_loader=None, resume_url: str = "") -> dict:
    now = now or datetime.now(bizdays.IST)
    out = {"made": 0, "failed": 0, "deleted": 0, "skipped": ""}
    cfg = {str(r.get("setting")): r.get("value") for r in store.read("Config")}
    if not truthy(cfg.get("tailorEnabled") if cfg.get("tailorEnabled") not in (None, "") else "TRUE"):
        out["skipped"] = "tailorEnabled is off"
        return out
    until = str(cfg.get("tailorPausedUntil") or "")
    if until > now.strftime("%Y-%m-%d %H:%M:%S"):
        out["skipped"] = f"paused until {until} (Gemini was unavailable)"
        log(out["skipped"])
        return out
    base, problem = load_resume(store, cfg, resume_url, resume_loader)
    if not base:
        out["skipped"] = problem
        log(f"no base resume: {problem}")
        return out
    folder = drive.ensure_folder(str(cfg.get("resumeFolderName") or "JobHub Tailored Resumes"), str(cfg.get("resumeFolderId") or ""))
    if folder != str(cfg.get("resumeFolderId") or ""):
        store.set_config("resumeFolderId", folder)
    days = int(num(cfg.get("tailorRetentionDays"), 7))
    if _due(cfg, now):
        out["deleted"] = cleanup(store, drive, folder, days, now, log)

    rows = store.read("Jobs")
    redo = [r for r in rows if str(r.get("tailorRedo", "")).strip().upper() == "Y" and str(r.get("tailoredFileId", "")).strip()
            and tries(str(r.get("tailorNote", ""))) < MAX_TRIES]  # your approved-skills requests come first
    fresh = [r for r in rows if str(r.get("status")) == "HIGH" and not str(r.get("tailoredUrl", "")).strip()
             and tries(str(r.get("tailorNote", ""))) < MAX_TRIES and not str(r.get("tailorNote", "")).startswith("resume expired")]
    fresh.sort(key=lambda r: str(r.get("foundAt", "")), reverse=True)
    jobs = redo + [r for r in fresh if r not in redo]
    prompts = {str(r.get("promptCode", "")).strip(): str(r.get("prompt", "")) for r in store.read("Prompts")}
    template = prompts.get("TAILOR") or specmod.DEFAULT_TAILOR_PROMPT
    jd = {str(r.get("jobId")): str(r.get("description", "")) for r in store.read("JD")}
    public = truthy(cfg.get("tailoredLinkPublic"))
    for r in jobs[:int(num(cfg.get("tailorMaxPerRun"), 4))]:
        jid, label = str(r["jobId"]), f"{r.get('title')} @ {r.get('company')}"
        try:
            desc = jd.get(jid, "").strip()
            if not desc and client is not None:
                job = li.Job(jid, str(r.get("title", "")), str(r.get("company", "")), str(r.get("location", "")), str(r.get("url", "")))
                desc = client.posting(job)["description"]
            if not desc:
                raise ValueError("no job description saved for this job")
            approved = split_skills(r.get("approvedSkills"))
            prompt = fill(template, title=r.get("title", ""), company=r.get("company", ""), location=r.get("location", ""),
                          description=desc[:MAX_DESC], resume=base) + approved_block(approved)
            data = parse_resume_json(gemini.generate_json(prompt, temperature=0.3, fallback=True))
            invented = resume_pdf.grounded(data, base)
            if invented:
                raise ValueError("model invented employers/schools: " + ", ".join(invented))
            pdf, trimmed = resume_pdf.one_page(data)
            kw = (data.get("jd_keywords") or {})
            pct, missing = resume_pdf.coverage(data, list(kw.get("hard") or []) + list(kw.get("soft") or []))
            f = drive.upload_pdf(file_name(data["name"], str(r.get("company", "")), str(r.get("title", ""))), pdf, folder, public)
            gaps = [str(g) for g in data.get("gaps") or []]
            lowered = {a.lower() for a in approved}
            todo = [k for k in dict.fromkeys(missing + gaps) if k.lower() not in lowered][:20]
            note = (f"missing keywords: {', '.join(missing[:10])}" if missing else "all JD keywords covered")
            if gaps:
                note += " | gaps: " + ", ".join(gaps[:5])
            if approved:
                note += " | added by you: " + ", ".join(approved)
            if trimmed:
                note += f" | trimmed {trimmed} bullet(s) to fit one page"
            store.update_rows("Jobs", "jobId", {jid: {"tailoredUrl": f["url"], "tailoredFileId": f["id"],
                                                      "tailoredAt": now.strftime("%Y-%m-%d %H:%M"), "atsMatch": f"{pct}%",
                                                      "tailorNote": note[:300], "missingSkills": ", ".join(todo),
                                                      "tailorRedo": ""}})
            if str(r.get("tailoredFileId", "")).strip():
                drive.delete_file(str(r["tailoredFileId"]))  # the superseded version
            out["made"] += 1
            log(f"TAILORED {jid} {label}: ATS keyword match {pct}%")
        except (DriveError, RuntimeError, li.Blocked) as e:  # infrastructure trouble: stop, don't burn this job's retries
            log(f"stopping: {e}")
            out["skipped"] = str(e)
            pause = int(num(cfg.get("tailorPauseMinutes"), 30))
            if isinstance(e, RuntimeError) and pause:  # back off instead of retrying all day against a quota wall
                store.set_config("tailorPausedUntil", (now + timedelta(minutes=pause)).strftime("%Y-%m-%d %H:%M:%S"))
            break
        except Exception as e:  # noqa: BLE001
            n = tries(str(r.get("tailorNote", ""))) + 1
            upd = {"tailorNote": f"FAILED {n}/{MAX_TRIES}: {e}"[:300]}
            if n >= MAX_TRIES:
                upd["tailorRedo"] = ""
            store.update_rows("Jobs", "jobId", {jid: upd})
            out["failed"] += 1
            log(f"FAILED {jid} {label}: {e}")
    store.set_config("lastTailorAt", now.strftime("%Y-%m-%d %H:%M:%S"))
    log(f"run end: {out}")
    return out


def main() -> int:
    from . import gmail as gm
    from .drive import Drive
    from .gemini import Gemini
    from .pipeline import stamped
    from .store import SheetStore

    e = os.environ
    store = SheetStore(e["GOOGLE_SERVICE_ACCOUNT_JSON"], e["SHEET_ID"])
    g = gm.Gmail(e["GMAIL_CLIENT_ID"], e["GMAIL_CLIENT_SECRET"], e["GMAIL_REFRESH_TOKEN"])
    gemini = Gemini(e["GEMINI_API_KEY"], e.get("GEMINI_MODEL", "gemini-3-flash-preview"), log=stamped)
    run(store, gemini, Drive(g._token), log=stamped, client=li.PoliteClient(log=stamped), resume_url=e.get("RESUME_URL", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
