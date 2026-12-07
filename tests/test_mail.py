from datetime import date, datetime

from worker.jobhub import bizdays, enrich, mailer, planner, replies, templates, tgbot
from worker.jobhub.store import MemoryStore

MON = datetime(2026, 11, 30, 11, 0, tzinfo=bizdays.IST)  # a Monday, inside the send window


def make_store():
    s = MemoryStore()
    s.ensure()
    s.append("Config", [{"setting": k, "value": v} for k, v in {
        "senderName": "Sam", "resumeUrl": "https://x/cv.pdf", "mode": "SEND", "dailySendCap": 3, "newPerJob": 2,
        "followupGapDays": "2,3,5", "maxMailsPerRecruiter": 3, "jitterMinSec": 0, "jitterMaxSec": 0}.items()])
    s.append("Templates", [
        {"templateCode": "JOB_NEW", "subject": "{{Role}} at {{Company}}", "body": "Hi {{FirstName}}, applied to {{Role}}.", "attachResume": "Y"},
        {"templateCode": "JOB_FU", "subject": "", "body": "Hi {{FirstName}}, following up.", "attachResume": "N"},
        {"templateCode": "JOB_FU2", "subject": "", "body": "Hi {{FirstName}}, again.", "attachResume": "N"},
        {"templateCode": "COLD_NEW", "subject": "Hello {{Company}}", "body": "Hi {{FirstName}}, any roles?", "attachResume": "Y"},
    ])
    s.append("Jobs", [{"jobId": "J1", "title": "SDE II", "company": "Acme Inc", "url": "http://j/1", "status": "APPLIED"},
                      {"jobId": "J2", "title": "SDE", "company": "Other", "url": "http://j/2", "status": "HIGH"}])
    s.append("Contacts", [
        {"recruiterId": "R1", "name": "Priya Rao", "company": "Acme", "email": "priya@acme.com", "emailStatus": "VALID"},
        {"recruiterId": "R2", "name": "Tom", "company": "Acme Technologies", "email": "tom@acme.com", "emailStatus": "PROBABLE"},
        {"recruiterId": "R3", "name": "Bad", "company": "Acme", "email": "bad@acme.com", "emailStatus": "BOUNCED"},
        {"recruiterId": "R4", "name": "Cold One", "company": "Zeta", "email": "c@zeta.com", "emailStatus": "VALID", "lane": "COLD"},
    ])
    return s


class FakeGmail:
    me = "me@gmail.com"

    def __init__(self):
        self.drafts, self.sent, self.threads, self.inbox, self.deleted = {}, [], {}, [], []

    def create_draft(self, mime, thread_id=""):
        i = f"D{len(self.drafts) + len(self.sent) + 1}"
        self.drafts[i] = (mime, thread_id)
        return {"id": i}

    def draft_exists(self, i):
        return i in self.drafts

    def send_draft(self, i):
        self.sent.append(i)
        t = self.drafts.pop(i)[1] or f"T{len(self.sent)}"
        self.threads.setdefault(t, []).append({"from": self.me, "messageId": f"<m{len(self.sent)}>", "references": ""})
        return {"id": f"M{len(self.sent)}", "threadId": t}

    def delete_draft(self, i):
        self.deleted.append(i)
        self.drafts.pop(i, None)

    def thread_messages(self, t):
        return self.threads.get(t, [])

    def recent_inbox(self, days, limit=200):
        return self.inbox


def run_mailer(s, g, now=MON):
    return mailer.Mailer(s, g, resume_loader=lambda u: b"%PDF-fake", now=lambda: now, sleep=lambda *_: None,
                         log=lambda *_: None).run()


def test_bizdays():
    assert bizdays.add_business_days(date(2026, 11, 27), 2, {}) == date(2026, 12, 1)  # Fri + 2 skips the weekend
    assert bizdays.followup_gap({"followupGapDays": "2,3,5", "maxMailsPerRecruiter": 4, "exhaustAfterDays": 7}, 4) == 7


def test_template_render_and_placeholder_guard():
    assert templates.render("Hi {{FirstName}} at {{Company}}", templates.vars_for("priya rao", "Acme", {})) == "Hi Priya at Acme"
    assert templates.unfilled("I'm a [YOUR TITLE] at x") == ["[YOUR TITLE]"]


def test_plan_picks_only_eligible_contacts_and_prechecks_newPerJob():
    plan = planner.build_plan(make_store(), MON)
    assert len(plan["new"]) == 1  # only the APPLIED job
    assert [c["recruiterId"] for c in plan["new"][0]["candidates"]] == ["R1", "R2"]  # bounced excluded, aliases matched
    assert plan["new"][0]["preselect"] == ["R1", "R2"]


def test_full_flow_draft_send_followup_reply():
    s, g = make_store(), FakeGmail()
    planner.submit(s, ["J1|R1", "J1|R2"], [], [], now=MON)
    assert s.read("Jobs")[0]["mailStatus"] == "DONE"
    assert run_mailer(s, g)["drafted"] == 2
    o = {r["recruiterId"]: r for r in s.read("Outreach")}
    assert o["R1"]["state"] == "DRAFTED"
    assert b"SDE II at Acme Inc" in g.drafts[o["R1"]["draftId"]][0]
    assert b"application/pdf" in g.drafts[o["R1"]["draftId"]][0]

    assert planner.request_send(s, [o["R1"]["outreachId"], o["R2"]["outreachId"]], MON) == 2
    assert run_mailer(s, g)["sent"] == 2
    o = {r["recruiterId"]: r for r in s.read("Outreach")}
    assert o["R1"]["state"] == "ACTIVE" and o["R1"]["step"] == 1 and o["R1"]["nextDueDate"] == "2026-12-02"
    assert len(s.read("MailLog")) == 2

    assert planner.build_plan(s, MON)["followups"] == []  # not due on Monday
    wed = datetime(2026, 12, 2, 11, 0, tzinfo=bizdays.IST)
    fu = planner.build_plan(s, wed)["followups"]
    assert {f["template"] for f in fu} == {"JOB_FU"}
    target = fu[0]["outreach"]["outreachId"]
    planner.submit(s, [], [target], [], now=wed)
    run_mailer(s, g, wed)
    f = next(r for r in s.read("Outreach") if r["outreachId"] == target)
    assert f["state"] == "DRAFTED" and f["subject"] == "SDE II at Acme Inc"  # original subject kept
    mime, thread = g.drafts[f["draftId"]]
    assert thread == f["threadId"] and b"Subject: Re: SDE II at Acme Inc" in mime and b"In-Reply-To" in mime

    g.inbox = [{"id": "x1", "threadId": f["threadId"], "from": "priya@acme.com", "subject": "Re: SDE II", "snippet": "Let's talk"}]
    alerts = []
    out = replies.sync(s, g, alerts.append, now=wed, log=lambda *_: None)
    assert out["replied"] == 1 and alerts and f["draftId"] in g.deleted
    assert next(r for r in s.read("Outreach") if r["outreachId"] == target)["state"] == "REPLIED"


def test_send_waits_outside_window():
    s, g = make_store(), FakeGmail()
    planner.submit(s, ["J1|R1"], [], [], now=MON)
    run_mailer(s, g)
    planner.request_send(s, [s.read("Outreach")[0]["outreachId"]], MON)
    sat = datetime(2026, 11, 28, 11, 0, tzinfo=bizdays.IST)
    assert run_mailer(s, g, sat)["waiting"] == 1
    assert [q["status"] for q in s.read("Queue") if q["action"] == "SEND"] == ["PENDING"] and g.sent == []


def test_daily_cap_holds_extra_sends():
    s, g = make_store(), FakeGmail()
    s.set_config("dailySendCap", 1)
    planner.submit(s, ["J1|R1", "J1|R2"], [], [], now=MON)
    run_mailer(s, g)
    planner.request_send(s, [o["outreachId"] for o in s.read("Outreach")], MON)
    out = run_mailer(s, g)
    assert out["sent"] == 1 and out["waiting"] == 1


def test_bracket_placeholders_block_drafting():
    s, g = make_store(), FakeGmail()
    s.update_rows("Templates", "templateCode", {"JOB_NEW": {"body": "I'm a [YOUR TITLE]"}})
    planner.submit(s, ["J1|R1"], [], [], now=MON)
    assert run_mailer(s, g)["failed"] == 1
    assert "placeholders" in s.read("Outreach")[0]["note"]


def test_bounce_and_ooo_handling():
    s, g = make_store(), FakeGmail()
    planner.submit(s, ["J1|R1", "J1|R2"], [], [], now=MON)
    run_mailer(s, g)
    planner.request_send(s, [o["outreachId"] for o in s.read("Outreach")], MON)
    run_mailer(s, g)
    o = {r["recruiterId"]: r for r in s.read("Outreach")}
    g.inbox = [{"id": "b1", "threadId": o["R1"]["threadId"], "from": "mailer-daemon@googlemail.com",
                "subject": "Delivery Status Notification (Failure)", "snippet": ""},
               {"id": "o1", "threadId": o["R2"]["threadId"], "from": "tom@acme.com",
                "subject": "Automatic reply: out of office", "snippet": ""}]
    out = replies.sync(s, g, lambda t: None, now=MON, log=lambda *_: None)
    assert out["bounced"] == 1 and out["ooo"] == 1
    assert next(c for c in s.read("Contacts") if c["recruiterId"] == "R1")["emailStatus"] == "BOUNCED"
    r2 = next(r for r in s.read("Outreach") if r["recruiterId"] == "R2")
    assert r2["state"] == "ACTIVE" and r2["nextDueDate"] > "2026-12-02"


def test_cold_lane_and_discard():
    s, g = make_store(), FakeGmail()
    s.set_config("coldPerDay", 1)
    assert planner.build_plan(s, MON)["cold_preselect"] == ["R4"]
    planner.submit(s, [], [], ["R4"], now=MON)
    run_mailer(s, g)
    o = s.read("Outreach")[0]
    assert o["lane"] == "COLD" and o["state"] == "DRAFTED"
    planner.request_discard(s, [o["outreachId"]], MON)
    run_mailer(s, g)
    assert s.read("Outreach")[0]["state"] == "SKIPPED" and g.deleted


def test_telegram_buttons_update_jobs():
    s = make_store()

    class TG:
        def answer(self, i, t):
            pass

        def edit(self, c, m, t):
            pass

    def upd(data, chat=5):
        return {"update_id": 1, "callback_query": {"id": "c", "data": data,
                                                    "message": {"chat": {"id": chat}, "message_id": 9, "text": "💼 SDE\nmore"}}}

    assert tgbot.handle(s, TG(), upd("A:J2"), "5") == "✅ Applied"
    j = next(j for j in s.read("Jobs") if j["jobId"] == "J2")
    assert j["status"] == "APPLIED" and j["applied"] == "Y"
    assert tgbot.handle(s, TG(), upd("S:J1"), "5") == "⏭ Skipped"
    assert tgbot.handle(s, TG(), upd("A:J1", chat=99), "5") is None  # other chats ignored


def test_enrichment_prepare_and_apply():
    cs = [{"recruiterId": "R9", "name": "Asha Nair", "company": "Acme", "linkedinUrl": "https://linkedin.com/in/asha", "email": ""},
          {"recruiterId": "R8", "name": "Has Email", "email": "a@b.com"},
          {"recruiterId": "R7", "name": "Done", "enrichStatus": "NOT_FOUND"}]
    ids, payload = enrich.prepare(cs, {})
    assert ids == ["R9"] and payload["datas"][0]["linkedin_url"].endswith("/asha")
    up, found, _ = enrich.apply_result({"status": "FINISHED", "datas": [{"custom": {"recruiterId": "R9"}, "contact": {
        "most_probable_email": "asha@acme.com", "most_probable_email_status": "DELIVERABLE"}}]}, [cs[0]])
    assert found == 1 and up["R9"]["emailStatus"] == "VALID" and up["R9"]["email"] == "asha@acme.com"


def test_sheet_mangled_config_values_still_work():
    cfg = {"sendDays": 12345, "sendWindowStart": "9:00:00 AM", "sendWindowEnd": "6:30:00 PM", "followupGapDays": "235"}
    assert bizdays.is_business_day(date(2026, 12, 1), cfg)
    assert bizdays.in_send_window(datetime(2026, 12, 1, 16, 22, tzinfo=bizdays.IST), cfg)
    assert not bizdays.in_send_window(datetime(2026, 12, 1, 19, 0, tzinfo=bizdays.IST), cfg)
    assert bizdays.in_send_window(datetime(2026, 12, 1, 12, 0, tzinfo=bizdays.IST), {"sendWindowStart": 0.375, "sendWindowEnd": 0.7708})
    assert bizdays.followup_gap(cfg, 1) == 2 and bizdays.followup_gap(cfg, 2) == 3


def test_send_reports_why_it_waits():
    s, g = make_store(), FakeGmail()
    planner.submit(s, ["J1|R1"], [], [], now=MON)
    run_mailer(s, g)
    planner.request_send(s, [s.read("Outreach")[0]["outreachId"]], MON)
    s.set_config("mode", "DRAFT")
    logs = []
    m = mailer.Mailer(s, g, resume_loader=lambda u: b"x", now=lambda: MON, sleep=lambda *_: None, log=logs.append)
    assert m.run()["waiting"] == 1 and "mode" in logs[-1] and g.sent == []


def test_plan_explains_why_no_recruiters_are_eligible():
    s = make_store()
    s.append("Jobs", [{"jobId": "J9", "title": "SDE", "company": "Zeta", "url": "u", "status": "APPLIED"}])
    s.update_rows("Contacts", "recruiterId", {"R4": {"lane": "", "hold": "Y"}})
    n = next(x for x in planner.build_plan(s, MON)["new"] if x["job"]["jobId"] == "J9")
    assert n["candidates"] == [] and n["reasons"] == {"on hold (clear the hold column)": 1}
