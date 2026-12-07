"""Scrape -> filter -> score -> save -> Telegram digest, driven entirely by the sheet.

  python -m worker.jobhub.pipeline            # normal run (cron, every 2h)
Env: GOOGLE_SERVICE_ACCOUNT_JSON, SHEET_ID, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GEMINI_API_KEY
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

from . import filters, linkedin as li, resume as resumemod, spec as specmod
from .spec import Spec, truthy
from .telegram import chunk, esc

IST = timezone(timedelta(hours=5, minutes=30))


def chunks(items: list, n: int):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def num(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def collect(client, sp: Spec, ids: list[str], seen: set[str], limit: int, pages: int = 1, log=print,
            rejected: list | None = None) -> list[li.Job]:
    """New, title-matching jobs for one search (descriptions not fetched yet)."""
    found: list[li.Job] = []
    groups = list(chunks(ids, 80)) or [None]
    ngroups = len(groups)
    for gi, group in enumerate(groups, 1):
        for page in range(pages):
            params = li.build_search_params(sp.keywords, sp.location, sp.posted_seconds, group,
                                            start=page * 10, job_types=sp.job_types, geo_id=sp.geo_id)
            client.ctx = f"{sp.name} / companies group {gi}/{ngroups} / page {page + 1}"
            batch = client.search(params)
            log(f"    -> {len(batch)} jobs on this page")
            if not batch:
                break
            for j in batch:
                if j.job_id in seen or any(j.job_id == f.job_id for f in found):
                    continue
                if filters.title_ok(j.title, sp.phrases):
                    found.append(j)
                else:
                    log(f"    skip {j.job_id}: title '{j.title}' @ {j.company} matches none of the profile titles")
                    if rejected is not None:
                        rejected.append((j, sp, "title does not match profile"))
            if len(found) >= limit:
                return found[:limit]
    return found


def load_resume(store, cfg: dict, env_url: str = "", loader=None) -> tuple[str, str]:
    """(text, problem). URL from env RESUME_URL or Config 'resumeUrl'; the Resume tab is the fallback."""
    url = (env_url or str(cfg.get("resumeUrl") or "")).strip()
    problem = ""
    if url:
        try:
            return (loader or resumemod.load)(url), ""
        except Exception as e:  # noqa: BLE001
            problem = f"could not read resumeUrl ({e})"
    tab = "\n".join(str(r.get("text", "")) for r in store.read("Resume")).strip()
    if tab:
        return tab, problem
    return "", problem or "no resume: set resumeUrl in the Config tab"


def run(store, client, gemini, telegram, now: datetime | None = None, log=print,
        resume_loader=None, resume_url: str = "") -> dict:
    now = now or datetime.now(IST)
    summary = {"new": 0, "high": 0, "low": 0, "blocked": False, "ai_failed": False, "config_errors": 0}
    cfg = {str(r.get("setting")): r.get("value") for r in store.read("Config")}
    resume, resume_problem = load_resume(store, cfg, resume_url, resume_loader)
    if not resume:
        telegram.send(f"⚠️ Job scan skipped: {esc(resume_problem)}.")
        return summary
    max_new = int(num(cfg.get("maxNewPerRun"), 12))
    prompts = {str(r.get("promptCode", "")).strip(): str(r.get("prompt", "")) for r in store.read("Prompts")}
    seen = {str(r["jobId"]) for r in store.read("Jobs") if r.get("jobId")}
    known = {str(r.get("company", "")).strip().lower() for r in store.read("Discovered Companies")}

    scored: list[tuple[li.Job, Spec, int | None]] = []
    rejected: list[tuple[li.Job, Spec, str]] = []
    problems: list[str] = [f"resume: {resume_problem} (using the Resume tab instead)"] if resume_problem else []
    for row in store.read("SearchProfiles"):
        if not truthy(row.get("active")):
            continue
        sp = specmod.parse_profile(row)
        if sp.errors:
            problems.append(f"{sp.name}: " + "; ".join(sp.errors))
            continue
        ids: list[str] = []
        if sp.companies_tab:
            try:
                rows = store.read(sp.companies_tab)
            except Exception as e:  # noqa: BLE001
                problems.append(f"{sp.name}: cannot read companies tab '{sp.companies_tab}' ({e})")
                continue
            ids, names = specmod.company_ids(rows)
            known |= names
            if not ids:
                problems.append(f"{sp.name}: tab '{sp.companies_tab}' has no active companies with a CompanyID")
                continue
        fresh: list[li.Job] = []
        blocked = False
        log(f"[{sp.name}] searching: keywords='{sp.keywords}' location='{sp.location}' companies={len(ids) or 'any'}")
        try:
            for j in collect(client, sp, ids, seen, max_new, log=log, rejected=rejected):
                if len(fresh) >= max_new:
                    break
                client.ctx = f"{sp.name} / job {j.job_id} '{j.title[:40]}' @ {j.company}"
                d = client.posting(j)
                seen.add(j.job_id)
                if d["closed"]:
                    log(f"    skip {j.job_id}: posting closed")
                    rejected.append((j, sp, "posting closed"))
                    continue
                j.description = d["description"]
                if filters.experience_ok(j.description, sp.min_exp, sp.max_exp):
                    fresh.append(j)
                    log(f"    keep {j.job_id}: {j.title} @ {j.company} ({len(fresh)}/{max_new})")
                else:
                    log(f"    skip {j.job_id}: experience outside {sp.min_exp}-{sp.max_exp}")
                    rejected.append((j, sp, f"experience outside {sp.min_exp}-{sp.max_exp}"))
        except li.Blocked as e:
            log(f"[{sp.name}] BLOCKED, stopping this run: {e}")
            blocked = summary["blocked"] = True
        scores, failed = {}, False
        if fresh:  # score whatever we managed to fetch, even after a block
            template = prompts.get(sp.prompt_code) or prompts.get("DEFAULT") or specmod.DEFAULT_PROMPT
            try:
                scores = gemini.score(template, fresh, resume=resume, profile=sp.name, location=sp.location,
                                      minExp=sp.min_exp, maxExp="" if sp.max_exp is None else sp.max_exp)
            except Exception as e:  # noqa: BLE001
                log(f"[{sp.name}] AI scoring failed: {e}")
                failed = summary["ai_failed"] = True
        scored += [(j, sp, None if failed else scores.get(j.job_id)) for j in fresh]
        if blocked:
            break  # stop hammering; unsaved jobs are retried next run

    if hasattr(client, "summary"):
        log("LinkedIn summary: " + client.summary())
    rows, high, new_companies = [], [], []
    stamp = now.strftime("%Y-%m-%d %H:%M")
    for j, sp, score in scored:
        is_high = score is None or sp.min_score <= score <= sp.max_score  # AI down: show rather than lose
        rows.append({"jobId": j.job_id, "profile": sp.name, "title": j.title, "company": j.company,
                     "location": j.location, "url": j.url, "score": "" if score is None else score,
                     "status": "HIGH" if is_high else "LOW", "foundAt": stamp,
                     "notes": "AI unavailable" if score is None else ""})
        summary["high" if is_high else "low"] += 1
        if is_high:
            high.append((score if score is not None else -1, j, sp))
        if not sp.companies_tab and j.company.strip().lower() not in known:
            known.add(j.company.strip().lower())
            new_companies.append({"company": j.company, "slug": j.company_id, "profile": sp.name,
                                  "needsRecruiters": "Y", "foundAt": stamp})
    summary["new"] = len(rows)
    done = {r["jobId"] for r in rows}
    rows += [{"jobId": j.job_id, "profile": sp.name, "title": j.title, "company": j.company, "location": j.location,
              "url": j.url, "score": "", "status": "FILTERED", "foundAt": stamp, "notes": why}
             for j, sp, why in rejected if j.job_id not in done]
    summary["config_errors"] = len(problems)
    store.append("Jobs", rows)
    store.append("JD", [{"jobId": j.job_id, "description": j.description[:12000]} for _, j, _ in high], raw=True)
    store.append("Discovered Companies", new_companies)
    send_digest(telegram, high, summary, new_companies, problems, now)
    return summary


def send_digest(telegram, high, summary, new_companies, problems, now):
    if not (high or summary["new"] or summary["blocked"] or summary["ai_failed"] or problems):
        return  # nothing new: stay quiet
    rule = "━" * 20
    blocks = [f"🎯 <b>Job scan</b> · {now.strftime('%d %b %H:%M')}\n{rule}\n"
              f"{len(high)} match{'es' if len(high) != 1 else ''} below, each with Applied / Skip buttons.\n\n" if high else
              f"🎯 <b>Job scan</b> · {now.strftime('%d %b %H:%M')}\n{rule}\n"]
    if new_companies:
        blocks.append("🆕 <b>New companies (add recruiters):</b> " + ", ".join(esc(c["company"]) for c in new_companies) + "\n\n")
    if problems:
        blocks.append("⚠️ <b>Fix in SearchProfiles:</b>\n" + "\n".join("• " + esc(p) for p in problems) + "\n\n")
    if not high and summary["new"]:
        blocks.append("No matches in your score range this cycle.\n\n")
    foot = ""
    if summary["low"]:
        foot += f"📄 {summary['low']} outside your score range, saved to the sheet.\n"
    if summary["blocked"]:
        foot += "⚠️ LinkedIn throttled this run; will retry next scan.\n"
    if summary["ai_failed"]:
        foot += "⚠️ AI scoring was unavailable for some jobs.\n"
    for msg in chunk(blocks + [foot], ""):
        telegram.send(msg)
    for score, j, sp in sorted(high, key=lambda x: -x[0]):
        sc = "AI unavailable" if score < 0 else f"{score}/100 {'🔥' if score >= 80 else '⭐'}"
        telegram.send_job(f"💼 <b>{esc(j.title)}</b>\n🏢 {esc(j.company)}  📍 {esc(j.location)}\n"
                          f"🏷 {esc(sp.name)} · 🤖 {sc}", j.job_id, j.url)


def stamped(msg: str) -> None:
    print(f"{datetime.now(IST).strftime('%H:%M:%S')} {msg}", flush=True)


def main() -> int:
    from .gemini import Gemini
    from .store import SheetStore
    from .telegram import Telegram

    e = os.environ
    store = SheetStore(e["GOOGLE_SERVICE_ACCOUNT_JSON"], e["SHEET_ID"])
    tg = Telegram(e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_CHAT_ID"])
    try:
        s = run(store, li.PoliteClient(log=stamped), Gemini(e["GEMINI_API_KEY"], e.get("GEMINI_MODEL", "gemini-3-flash-preview"), log=stamped), tg,
                log=stamped, resume_url=e.get("RESUME_URL", ""))
        print("done", s)
        return 0
    except Exception as ex:  # noqa: BLE001
        try:
            tg.send(f"❌ Job scan crashed: {esc(repr(ex))[:500]}")
        finally:
            raise


if __name__ == "__main__":
    sys.exit(main())
