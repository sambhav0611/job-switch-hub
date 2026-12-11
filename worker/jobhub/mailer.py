"""Worker for the Queue tab: creates Gmail drafts (DRAFT), sends reviewed drafts (SEND), discards (DISCARD).
  python -m worker.jobhub.mailer        # cron every 5 min under flock
Env: GOOGLE_SERVICE_ACCOUNT_JSON, SHEET_ID, GMAIL_CLIENT_ID/SECRET/REFRESH_TOKEN, optional TELEGRAM_*."""
from __future__ import annotations

import os
import random
import time
from datetime import datetime

from . import bizdays, contacts as contactlib, gmail as gm, planner, resume as resumemod, templates as tpl
from .spec import truthy


class Mailer:
    def __init__(self, store, gmail, resume_loader=None, now=None, sleep=time.sleep, rand=random.uniform, log=print):
        self.store, self.gmail, self.log = store, gmail, log
        self._now, self._sleep, self._rand = now, sleep, rand
        self._resume_loader, self._resume_cache = resume_loader or self._load_resume, None

    def now(self) -> datetime:
        return self._now() if self._now else datetime.now(bizdays.IST)

    def _load_resume(self, url: str) -> bytes:
        return resumemod.fetch(url)[0]

    def _resume(self, cfg) -> tuple[str, bytes]:
        if self._resume_cache is None:
            url = os.environ.get("RESUME_URL") or str(cfg.get("resumeUrl") or "")
            if not url:
                raise ValueError("resumeUrl is not set in Config, so the resume can't be attached")
            self._resume_cache = (str(cfg.get("resumeFileName") or "Resume.pdf"), self._resume_loader(url))
        return self._resume_cache

    def run(self) -> dict:
        cfg = planner.cfg_of(self.store)
        queue = [q for q in self.store.read("Queue") if str(q.get("status")) == "PENDING"]
        queue.sort(key=lambda q: str(q.get("createdAt")))
        out = {"drafted": 0, "sent": 0, "discarded": 0, "failed": 0, "waiting": 0}
        sent_in_run = 0
        self.wait_reason = ""
        if not queue:
            self.store.set_config("lastMailerAt", self.now().strftime("%Y-%m-%d %H:%M:%S"))
            return out
        # one read per tab per run: the Sheets API allows only ~60 reads/min
        self._templates = {str(t.get("templateCode")): t for t in self.store.read("Templates")}
        self._contacts = {str(c.get("recruiterId")): c for c in contactlib.read_all(self.store)}
        self._sent_today = planner.sent_today(self.store, self.now().date())
        rows = {str(r.get("outreachId")): r for r in self.store.read("Outreach")}
        self.log(f"run start: {len(queue)} pending queue item(s)")
        for q in queue:
            oid = str(q.get("outreachId"))
            o = rows.get(oid)
            action = str(q.get("action")).upper()
            try:
                if o is None:
                    raise ValueError("outreach row not found")
                if action == "DRAFT":
                    self.draft(o, str(q.get("templateCode") or o.get("templateCode")), cfg)
                    out["drafted"] += 1
                elif action == "SEND":
                    if sent_in_run:
                        self._sleep(self._rand(float(planner.num(cfg.get("jitterMinSec"), 60)),
                                               float(planner.num(cfg.get("jitterMaxSec"), 180))))
                    status = self.send(o, cfg)
                    if status == "WAIT":
                        out["waiting"] += 1
                        continue  # stays PENDING for the next window / day
                    sent_in_run += status == "SENT"
                    out["sent"] += status == "SENT"
                elif action == "DISCARD":
                    self.discard(o)
                    out["discarded"] += 1
                result = "ok"
                status_val = "DONE"
                self.log(f"{action} ok: {o.get('recruiterName')} <{o.get('email')}> @ {o.get('company')}")
            except Exception as e:  # noqa: BLE001
                self.log(f"[queue {q.get('queueId')}] {action} failed: {e}")
                result, status_val = str(e)[:300], "FAILED"
                out["failed"] += 1
                self._on_failure(oid, action, o, result)
            self.store.update_rows("Queue", "queueId", {str(q["queueId"]): {
                "status": status_val, "result": result, "doneAt": self.now().strftime("%Y-%m-%d %H:%M:%S")}})
        self.log(f"run end: {out}")
        if out["waiting"]:
            self.log(f"{out['waiting']} send(s) waiting: {self.wait_reason}")
        self.store.set_config("lastMailerAt", self.now().strftime("%Y-%m-%d %H:%M:%S"))
        return out

    def _on_failure(self, oid, action, o, msg):
        if o is None:
            return
        if action == "DRAFT":
            back = "ACTIVE" if int(planner.num(o.get("step"), 0)) > 0 else "ERROR"
        elif action == "SEND":
            back = "DRAFTED"
        else:
            back = o.get("state")
        self.store.update_rows("Outreach", "outreachId", {oid: {"state": back, "note": f"{action} failed: {msg}"[:300]}})

    def draft(self, o: dict, code: str, cfg: dict) -> None:
        t = self._templates.get(code)
        if not t:
            raise ValueError(f"template {code} not found in the Templates tab")
        contact = self._contacts.get(str(o.get("recruiterId")), {})
        job = {"title": o.get("role", ""), "jobId": o.get("jobId", ""), "url": o.get("jobUrl", "")}
        vars = tpl.vars_for(o.get("recruiterName") or contact.get("name"), o.get("company", ""), cfg, job)
        body = tpl.render(str(t.get("body", "")), vars)
        step = int(planner.num(o.get("step"), 0))
        thread_id, in_reply, refs = "", "", ""
        if step > 0:
            thread_id = str(o.get("threadId") or "")
            msgs = self.gmail.thread_messages(thread_id) if thread_id else []
            if any(m["from"] and m["from"] != self.gmail.me for m in msgs):
                self.store.update_rows("Outreach", "outreachId", {str(o["outreachId"]): {"state": "REPLIED", "endReason": "REPLIED"}})
                raise ValueError("the recruiter has already replied, so no follow-up was drafted")
            if msgs:
                in_reply, refs = msgs[-1]["messageId"], (msgs[-1]["references"] + " " + msgs[-1]["messageId"]).strip()
        subject = tpl.render(str(t.get("subject") or ""), vars)
        if not subject:
            base = str(o.get("subject") or "")
            subject = base if base.lower().startswith("re:") else f"Re: {base}"
        left = tpl.unfilled(body + " " + subject)
        if left:
            raise ValueError(f"template {code} still has placeholders to fill: {', '.join(left[:3])}")
        attach = self._resume(cfg) if truthy(t.get("attachResume")) else None
        mime = gm.build_mime(self.gmail.me, str(o.get("email")), subject, body, attach, in_reply, refs)
        d = self.gmail.create_draft(mime, thread_id)
        self.store.update_rows("Outreach", "outreachId", {str(o["outreachId"]): {
            "state": "DRAFTED", "draftId": d["id"], "subject": (o.get("subject") if step > 0 and not t.get("subject") else subject),
            "body": body[:40000], "templateCode": code, "threadId": thread_id or o.get("threadId", ""), "note": ""}})

    def send(self, o: dict, cfg: dict) -> str:
        today = self.now().date()
        if str(cfg.get("mode", "DRAFT")).strip().upper() != "SEND":
            self.wait_reason = f"Config mode is '{cfg.get('mode') or 'blank'}': set it to SEND to send for real"
            return "WAIT"
        why = bizdays.window_problem(self.now(), cfg)
        if why:
            self.wait_reason = why
            return "WAIT"
        cap = int(planner.num(cfg.get("dailySendCap"), 40))
        if self._sent_today >= cap:
            self.wait_reason = f"daily cap reached ({self._sent_today}/{cap} sent today)"
            return "WAIT"
        draft_id = str(o.get("draftId") or "")
        if not draft_id or not self.gmail.draft_exists(draft_id):
            raise ValueError("the Gmail draft no longer exists (deleted or already sent)")
        sent = self.gmail.send_draft(draft_id)
        self._sent_today += 1
        step = int(planner.num(o.get("step"), 0)) + 1
        due = bizdays.add_business_days(today, bizdays.followup_gap(cfg, step), cfg)
        stamp = self.now().strftime("%Y-%m-%d %H:%M:%S")
        self.store.update_rows("Outreach", "outreachId", {str(o["outreachId"]): {
            "state": "ACTIVE", "step": step, "lastSentAt": stamp, "nextDueDate": due.isoformat(),
            "threadId": sent.get("threadId") or o.get("threadId", ""), "lastMessageId": sent.get("id", ""),
            "draftId": "", "note": ""}})
        self.store.append("MailLog", [{"logId": planner.new_id("L"), "at": stamp, "outreachId": o.get("outreachId"),
                                       "recruiterId": o.get("recruiterId"), "jobId": o.get("jobId", ""),
                                       "templateCode": o.get("templateCode", ""), "kind": o.get("lane", ""),
                                       "email": o.get("email"), "threadId": sent.get("threadId", ""),
                                       "messageId": sent.get("id", ""), "draftId": draft_id, "delivery": "SENT", "note": f"step {step}"}])
        return "SENT"

    def discard(self, o: dict) -> None:
        if o.get("draftId"):
            self.gmail.delete_draft(str(o["draftId"]))
        back = "ACTIVE" if int(planner.num(o.get("step"), 0)) > 0 else "SKIPPED"
        self.store.update_rows("Outreach", "outreachId", {str(o["outreachId"]): {"state": back, "draftId": "", "body": ""}})


def main() -> int:
    from .store import SheetStore

    e = os.environ
    store = SheetStore(e["GOOGLE_SERVICE_ACCOUNT_JSON"], e["SHEET_ID"])
    g = gm.Gmail(e["GMAIL_CLIENT_ID"], e["GMAIL_CLIENT_SECRET"], e["GMAIL_REFRESH_TOKEN"])
    from .pipeline import stamped

    Mailer(store, g, log=stamped).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
