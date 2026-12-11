"""Decides who to mail today (pure functions over sheet rows) and turns the user's selection into
Outreach + Queue rows. Used by the review site; the worker (mailer.py) then drafts and sends."""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime

from . import bizdays, contacts as contactlib
from .spec import truthy

LIVE = {"DRAFTING", "DRAFTED", "SENDING", "ACTIVE"}
TERMINAL = {"REPLIED", "BOUNCED", "EXHAUSTED", "SKIPPED"}
SUFFIX = {"inc", "llc", "ltd", "limited", "corp", "corporation", "technologies", "technology", "group", "india",
          "pvt", "private", "software", "labs", "co", "company", "the"}


def cfg_of(store) -> dict:
    return {str(r.get("setting")): r.get("value") for r in store.read("Config") if r.get("setting")}


def num(v, d):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def company_key(name: str) -> str:
    words = [w for w in re.sub(r"[^a-z0-9 ]", " ", str(name or "").lower()).split() if w not in SUFFIX]
    return "".join(words)


def new_id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:9]


def sendable_statuses(cfg: dict) -> set[str]:
    return {s.upper() for s in bizdays.parse_list(cfg.get("sendableEmailStatuses"), "VALID,PROBABLE,CATCH_ALL")}


def eligible(contact: dict, cfg: dict) -> bool:
    email = str(contact.get("email", "")).strip()
    if "@" not in email or truthy(contact.get("hold")) or str(contact.get("isRelevant", "Y")).strip().upper() == "N":
        return False
    status = str(contact.get("emailStatus", "")).strip().upper() or "PROBABLE"
    return status in sendable_statuses(cfg)


def why_not(contact: dict, cfg: dict) -> str:
    email = str(contact.get("email", "")).strip()
    if "@" not in email:
        return "no email yet"
    if truthy(contact.get("hold")):
        return "on hold (clear the hold column)"
    if str(contact.get("isRelevant", "Y")).strip().upper() == "N":
        return "isRelevant = N"
    status = str(contact.get("emailStatus", "")).strip().upper() or "PROBABLE"
    if status not in sendable_statuses(cfg):
        return f"email status {status} is not in sendableEmailStatuses"
    return ""


def sent_today(store, today: date) -> int:
    return sum(1 for r in store.read("MailLog") if str(r.get("at", ""))[:10] == today.isoformat()
               and str(r.get("delivery", r.get("note", ""))).upper() != "FAILED")


def followup_template(lane: str, mails_sent: int, templates: dict) -> str:
    prefix = "COLD" if lane == "COLD" else "JOB"
    for n in range(mails_sent, 0, -1):
        code = f"{prefix}_FU" if n == 1 else f"{prefix}_FU{n}"
        if code in templates:
            return code
    return f"{prefix}_FU"


def build_plan(store, now: datetime | None = None) -> dict:
    now = now or datetime.now(bizdays.IST)
    today = now.date()
    cfg = cfg_of(store)
    contacts = contactlib.read_all(store)
    profile_rows = store.read("SearchProfiles")
    outreach = store.read("Outreach")
    jobs = store.read("Jobs")
    templates = {str(t.get("templateCode")): t for t in store.read("Templates")}
    by_tab_company: dict[tuple[str, str], list[dict]] = {}
    for c in contacts:
        by_tab_company.setdefault((c["_tab"], company_key(c.get("company"))), []).append(c)
    live_recruiters = {str(o.get("recruiterId")) for o in outreach if o.get("state") in LIVE | {"REPLIED", "BOUNCED"}}
    done_pairs = {(str(o.get("recruiterId")), str(o.get("jobId"))) for o in outreach if o.get("jobId")}
    per_job = int(num(cfg.get("newPerJob"), 5))

    new = []
    for j in jobs:
        if str(j.get("status")).upper() != "APPLIED" or str(j.get("mailStatus", "")).strip():
            continue
        by_company = {k[1]: v for k, v in by_tab_company.items() if k[0] == contactlib.profile_tab(profile_rows, j.get("profile"))}
        cands = [c for c in by_company.get(company_key(j.get("company")), [])
                 if eligible(c, cfg) and str(c.get("lane", "")).upper() != "COLD"
                 and str(c.get("recruiterId")) not in live_recruiters
                 and (str(c.get("recruiterId")), str(j.get("jobId"))) not in done_pairs]
        mine = by_company.get(company_key(j.get("company")), [])
        pending = [c for c in mine if not str(c.get("email", "")).strip()]
        reasons: dict[str, int] = {}
        for c in mine:
            r = why_not(c, cfg)
            if not r and str(c.get("lane", "")).upper() == "COLD":
                r = "in the cold list (lane = COLD)"
            elif not r and str(c.get("recruiterId")) in live_recruiters:
                r = "already mailed (see Drafts / Outreach tab)"
            elif not r and (str(c.get("recruiterId")), str(j.get("jobId"))) in done_pairs:
                r = "already mailed for this job"
            if r:
                reasons[r] = reasons.get(r, 0) + 1
        new.append({"job": j, "candidates": cands, "preselect": [str(c["recruiterId"]) for c in cands[:per_job]],
                    "awaiting_email": len(pending), "reasons": reasons, "total_contacts": len(mine), "no_contacts": not by_company.get(company_key(j.get("company"))),
                    "contacts_tab": contactlib.profile_tab(profile_rows, j.get("profile"))})

    maxm = int(num(cfg.get("maxMailsPerRecruiter"), 5))
    followups = []
    for o in outreach:
        if o.get("state") != "ACTIVE":
            continue
        due = str(o.get("nextDueDate", ""))[:10]
        step = int(num(o.get("step"), 0))
        if not due or due > today.isoformat() or step >= maxm:
            continue
        code = followup_template(str(o.get("lane", "JOB")), step, templates)
        newer = next((j for j in jobs if str(j.get("status")).upper() == "APPLIED" and str(j.get("jobId")) != str(o.get("jobId"))
                      and company_key(j.get("company")) == company_key(o.get("company"))
                      and (str(o.get("recruiterId")), str(j.get("jobId"))) not in done_pairs), None)
        if newer and "NEW_ROLE" in templates:
            code = "NEW_ROLE"
        followups.append({"outreach": o, "due": due, "template": code, "newer_job": newer})

    cold = []
    cold_n = int(num(cfg.get("coldPerDay"), 0))
    if cold_n > 0:
        quiet = int(num(cfg.get("coldCompanyQuietDays"), 8))
        recent = {company_key(o.get("company")) for o in outreach
                  if o.get("lane") == "JOB" and str(o.get("createdAt", ""))[:10] >= (today.fromordinal(today.toordinal() - quiet)).isoformat()}
        for c in contacts:
            if (str(c.get("lane", "")).upper() == "COLD" and eligible(c, cfg) and str(c.get("recruiterId")) not in live_recruiters
                    and not any(str(o.get("recruiterId")) == str(c.get("recruiterId")) for o in outreach)
                    and company_key(c.get("company")) not in recent):
                cold.append(c)
    return {"today": today.isoformat(), "new": new, "followups": followups, "cold": cold,
            "cold_preselect": [str(c["recruiterId"]) for c in cold[:cold_n]], "cfg": cfg,
            "cap": int(num(cfg.get("dailySendCap"), 40)), "sent_today": sent_today(store, today),
            "mode": str(cfg.get("mode", "DRAFT")).upper()}


def submit(store, new_pairs: list[str], followup_ids: list[str], cold_ids: list[str], skip_jobs: list[str] | None = None,
           now: datetime | None = None) -> dict:
    """new_pairs: 'jobId|recruiterId'. Creates Outreach rows (state DRAFTING) and Queue DRAFT rows."""
    now = now or datetime.now(bizdays.IST)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    plan = build_plan(store, now)
    contacts = {str(c.get("recruiterId")): c for c in contactlib.read_all(store)}
    jobs = {str(j.get("jobId")): j for j in store.read("Jobs")}
    outreach_rows, queue, job_marks, updates = [], [], {}, {}

    def enqueue(oid, code):
        queue.append({"queueId": new_id("Q"), "createdAt": stamp, "action": "DRAFT", "outreachId": oid,
                      "templateCode": code, "status": "PENDING"})

    for pair in new_pairs:
        jid, rid = pair.split("|", 1)
        c, j = contacts.get(rid), jobs.get(jid)
        if not c or not j:
            continue
        oid = new_id("O")
        outreach_rows.append({"outreachId": oid, "recruiterId": rid, "company": j.get("company"), "lane": "JOB", "jobId": jid,
                              "state": "DRAFTING", "step": 0, "recruiterName": c.get("name"), "email": c.get("email"),
                              "role": j.get("title"), "jobUrl": j.get("url"), "templateCode": "JOB_NEW", "createdAt": stamp})
        enqueue(oid, "JOB_NEW")
        job_marks[jid] = {"mailStatus": "DONE"}
    for jid in skip_jobs or []:
        job_marks[jid] = {"mailStatus": "SKIPPED"}
    for f in plan["followups"]:
        o = f["outreach"]
        if str(o.get("outreachId")) in followup_ids:
            upd = {"state": "DRAFTING", "templateCode": f["template"]}
            if f["template"] == "NEW_ROLE" and f["newer_job"]:
                nj = f["newer_job"]
                upd.update({"jobId": nj.get("jobId"), "role": nj.get("title"), "jobUrl": nj.get("url")})
            updates[str(o["outreachId"])] = upd
            enqueue(o["outreachId"], f["template"])
    for rid in cold_ids:
        c = contacts.get(rid)
        if not c:
            continue
        oid = new_id("O")
        outreach_rows.append({"outreachId": oid, "recruiterId": rid, "company": c.get("company"), "lane": "COLD", "state": "DRAFTING",
                              "step": 0, "recruiterName": c.get("name"), "email": c.get("email"), "templateCode": "COLD_NEW",
                              "createdAt": stamp})
        enqueue(oid, "COLD_NEW")
    store.append("Outreach", outreach_rows)
    store.update_rows("Outreach", "outreachId", updates)
    store.update_rows("Jobs", "jobId", job_marks)
    store.append("Queue", queue)
    return {"drafts_queued": len(queue)}


def request_send(store, outreach_ids: list[str], now: datetime | None = None) -> int:
    stamp = (now or datetime.now(bizdays.IST)).strftime("%Y-%m-%d %H:%M:%S")
    rows = {str(o["outreachId"]): o for o in store.read("Outreach")}
    ids = [i for i in outreach_ids if rows.get(i, {}).get("state") == "DRAFTED"]
    store.update_rows("Outreach", "outreachId", {i: {"state": "SENDING"} for i in ids})
    store.append("Queue", [{"queueId": new_id("Q"), "createdAt": stamp, "action": "SEND", "outreachId": i, "status": "PENDING"} for i in ids])
    return len(ids)


def request_discard(store, outreach_ids: list[str], now: datetime | None = None) -> int:
    stamp = (now or datetime.now(bizdays.IST)).strftime("%Y-%m-%d %H:%M:%S")
    rows = {str(o["outreachId"]): o for o in store.read("Outreach")}
    ids = [i for i in outreach_ids if rows.get(i, {}).get("state") == "DRAFTED"]
    store.append("Queue", [{"queueId": new_id("Q"), "createdAt": stamp, "action": "DISCARD", "outreachId": i, "status": "PENDING"} for i in ids])
    return len(ids)
