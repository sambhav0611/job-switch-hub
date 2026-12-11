"""Create tabs/headers/dropdowns and seed example searches.   python -m worker.jobhub.init_sheets
Safe to re-run: existing tabs keep their data; only missing tabs and columns are added."""
from __future__ import annotations

import os

from . import contacts as contactlib
from .spec import DEFAULT_PROMPT, DEFAULT_TAILOR_PROMPT

ENGINEER_TITLES = "Software Engineer, Software Development Engineer, SDE, SDE II, SDE 2, Software Engineer II, Backend Engineer, Member of Technical Staff"

SEED = {
    "SearchProfiles": [
        {"profile": "India Big Tech", "active": "TRUE", "location": "India", "title": ENGINEER_TITLES,
         "jobType": "Full time", "postedWithin": "Past 24 hours", "companiesTab": "Companies India", "contactsTab": "Contacts India",
         "minExp": 3, "maxExp": 8, "minScore": 80, "maxScore": 100, "promptCode": "DEFAULT",
         "notes": "Only companies listed in the 'Companies India' tab."},
        {"profile": "Dubai Software", "active": "TRUE", "location": "Dubai, United Arab Emirates",
         "title": ENGINEER_TITLES, "jobType": "Full time", "postedWithin": "Past 24 hours", "companiesTab": "", "contactsTab": "Contacts Dubai",
         "minExp": 3, "maxExp": 8, "minScore": 75, "maxScore": 100, "promptCode": "DEFAULT",
         "notes": "Blank companiesTab = any company."},
    ],
    "Config": [
        {"setting": "resumeUrl", "value": "", "notes": "Public link to your resume (PDF, Google Drive 'anyone with the link', or Google Doc). Used for scoring and later attached to mails."},
        {"setting": "maxNewPerRun", "value": 12, "notes": "Max job pages fetched per run (each ~30s)."},
        {"setting": "senderName", "value": "", "notes": "Your name: shown on mails and used for {{SenderName}}."},
        {"setting": "mode", "value": "DRAFT", "notes": "Mail mode. DRY_RUN = plan only, DRAFT = Gmail drafts, SEND = real sends."},
        {"setting": "dailySendCap", "value": 40, "notes": "Max mails per day across everything. Raise slowly while bounces stay under 3%."},
        {"setting": "newPerJob", "value": 5, "notes": "Fresh recruiters mailed per applied job."},
        {"setting": "maxMailsPerRecruiter", "value": 5, "notes": "Hard cap of mails in one thread."},
        {"setting": "followupGapDays", "value": "2,3,5", "notes": "Business days before follow-up 1, 2, 3."},
        {"setting": "exhaustAfterDays", "value": 7, "notes": "Business days to wait after the last mail before marking the thread EXHAUSTED."},
        {"setting": "sendDays", "value": "1,2,3,4,5", "notes": "Business days (0=Sun ... 6=Sat)."},
        {"setting": "holidays", "value": "", "notes": "Comma separated YYYY-MM-DD dates with no sending."},
        {"setting": "sendWindowStart", "value": "09:00", "notes": "Recruiter local time; mails only go out inside the window."},
        {"setting": "sendWindowEnd", "value": "18:30", "notes": "Anything not sent by then waits for the next business day."},
        {"setting": "jitterMinSec", "value": 60, "notes": "Random pause between sends (seconds)."},
        {"setting": "jitterMaxSec", "value": 180, "notes": ""},
        {"setting": "companyCooldownDays", "value": 7, "notes": "Days between outreach waves to the same company (priority jobs ignore it)."},
        {"setting": "maxJobAgeDays", "value": 5, "notes": "Jobs you applied to but never mailed about expire after this."},
        {"setting": "coldPerDay", "value": 0, "notes": "Cold intros per day. 0 = off."},
        {"setting": "reserveFreshPerCompany", "value": 5, "notes": "Cold outreach never touches a company's last N fresh contacts."},
        {"setting": "coldCompanyQuietDays", "value": 8, "notes": "Cold mails only to companies with no job outreach in this many days."},
        {"setting": "reengageAfterDays", "value": 90, "notes": "An EXHAUSTED recruiter can get one new thread after this many days (0 = never)."},
        {"setting": "sendableEmailStatuses", "value": "VALID,PROBABLE,CATCH_ALL", "notes": "Contacts.emailStatus values that may be mailed (CATCH_ALL is riskier)."},
        {"setting": "replyLookbackDays", "value": 3, "notes": "How far back reply/bounce sync searches Gmail."},
        {"setting": "oooPauseDays", "value": 5, "notes": "Business days to pause a thread after an out-of-office reply."},
        {"setting": "fullEnrichBatchSize", "value": 25, "notes": "Contacts per FullEnrich request (max 100)."},
    ],
    "Templates": [],
    "Prompts": [{"promptCode": "DEFAULT", "prompt": DEFAULT_PROMPT}, {"promptCode": "TAILOR", "prompt": DEFAULT_TAILOR_PROMPT}],
}
SEED["Config"] += [
    {"setting": "tailorEnabled", "value": "TRUE", "notes": "Make a one-page tailored resume (PDF on Drive) for each new matched job."},
    {"setting": "tailorMaxPerRun", "value": 4, "notes": "Resumes made per 10-minute run."},
    {"setting": "tailorRetentionDays", "value": 7, "notes": "Tailored resumes on Drive older than this are deleted."},
    {"setting": "tailoredLinkPublic", "value": "FALSE", "notes": "TRUE = anyone with the link can open the tailored resume."},
]
KEYS = {"Prompts": "promptCode", "Config": "setting"}
_SIGN = "Best regards,\n{{SenderName}}\n[YOUR PHONE]\nLinkedIn: [YOUR LINKEDIN URL]"
_INTRO = "I'm a [YOUR TITLE] at [YOUR COMPANY] with [N]+ years of experience in [YOUR STACK]. Highlights:\n• [ACHIEVEMENT 1]\n• [ACHIEVEMENT 2]\n• [ACHIEVEMENT 3]"
_NOTICE = "[NOTICE PERIOD LINE, e.g. I'm serving my notice period and can join at short notice.]"
# Placeholders: {{FirstName}} {{Company}} {{Role}} {{JobId}} {{JobURL}} {{ApplyPhrase}} {{PitchLine}} {{SenderName}} {{ResumeURL}}
_T = lambda code, lane, subj, body, att, note: {"templateCode": code, "lane": lane, "subject": subj, "body": body,
                                                "attachResume": att, "notes": note}
_FU = "Hi {{FirstName}},\n\nFollowing up on my note about the {{Role}} role at {{Company}}. I'm still very keen. " + _NOTICE + "\n\nI'd appreciate a few minutes of your time, or a pointer to the right person.\n\n" + _SIGN
SEED["Templates"] = [
    _T("JOB_NEW", "JOB", "{{Role}} at {{Company}} (Job ID {{JobId}})",
       "Hi {{FirstName}},\n\nI came across the {{Role}} opening at {{Company}} ({{JobURL}}) and wanted to reach out directly. {{ApplyPhrase}}, and I believe my background is a strong fit.\n\n" + _INTRO + "\n\n{{PitchLine}}\n\n" + _NOTICE + "\n\nI've attached my resume. Would you be open to a quick chat, or could you point me to the recruiter handling this role?\n\n" + _SIGN,
       "Y", "First mail of a job thread. Fill the [BRACKETS] before use."),
    _T("JOB_FU", "JOB", "", _FU, "N", "Follow-up 1. Blank subject = reply on the thread."),
    _T("JOB_FU2", "JOB", "", _FU.replace("Following up on my note about", "I wanted to follow up on my earlier message regarding"), "N", "Follow-up 2."),
    _T("JOB_FU3", "JOB", "", "Hi {{FirstName}},\n\nReaching out once more about the {{Role}} opportunity at {{Company}}. I remain very keen, and " + _NOTICE + "\n\nI'd welcome a brief conversation, or an introduction to the relevant person.\n\n" + _SIGN, "N", "Follow-up 3."),
    _T("JOB_FU4", "JOB", "", "Hi {{FirstName}},\n\nOne last follow-up on the {{Role}} role ({{JobURL}}). " + _NOTICE + "\n\nIf the timing isn't right, no worries; I'd be glad to stay connected for future openings. Thanks for your time either way.\n\n" + _SIGN, "N", "Final job follow-up."),
    _T("NEW_ROLE", "JOB", "", "Hi {{FirstName}},\n\nFollowing up on my earlier note: a {{Role}} role just opened at {{Company}} ({{JobURL}}) that matches my background even more closely. {{ApplyPhrase}}.\n\n{{PitchLine}}\n\nResume: {{ResumeURL}}\n\nWould you be open to a quick conversation?\n\n" + _SIGN, "N", "Replaces a due follow-up when the recruiter's company posts a new matching job."),
    _T("COLD_NEW", "COLD", "Exploring {{Company}} opportunities | [YOUR TITLE]",
       "Hi {{FirstName}},\n\nHope you're having a great day!\n\n" + _INTRO + "\n\n{{Company}} is high on my list. I don't see an open role that fits right now, but " + _NOTICE + " I'd be grateful to be considered for any current or upcoming openings. My resume is attached.\n\nWould you keep me in mind, or point me to the right person?\n\n" + _SIGN,
       "Y", "Cold intro."),
    _T("COLD_FU", "COLD", "", "Hi {{FirstName}},\n\nJust bumping this up in case it got buried. If there's a fit at {{Company}}, I'd be happy to share more about my background.\n\n" + _SIGN, "N", "Cold follow-up 1."),
    _T("COLD_FU2", "COLD", "", "Hi {{FirstName}},\n\nA quick final nudge on my note about opportunities at {{Company}}. Happy to share more if useful.\n\n" + _SIGN, "N", "Cold follow-up 2."),
    _T("COLD_FU3", "COLD", "", "Hi {{FirstName}},\n\nLast note from me: I remain interested in {{Company}}. Please keep me in mind for suitable roles.\n\n" + _SIGN, "N", "Cold follow-up 3."),
]
COMPANY_HEADERS = ["Company", "CompanyID", "Active", "Notes"]


def setup(store) -> dict:
    created = store.ensure()
    for tab, rows in SEED.items():
        if tab in created:
            store.append(tab, rows, raw=True)  # RAW: Sheets must not turn '09:00' or '1,2,3' into times/numbers
        elif tab in KEYS:  # existing tab: add only rows whose key is missing, never touch the user's values
            have = {str(r.get(KEYS[tab], "")).strip() for r in store.read(tab)}
            store.append(tab, [r for r in rows if r[KEYS[tab]] not in have], raw=True)
    made = store.create_tab("Companies India", COMPANY_HEADERS)
    default_tab = {r["profile"]: r["contactsTab"] for r in SEED["SearchProfiles"]}
    fill = {str(r.get("profile")): {"contactsTab": default_tab[str(r.get("profile"))]}
            for r in store.read("SearchProfiles")
            if str(r.get("profile")) in default_tab and not str(r.get("contactsTab", "")).strip()}
    store.update_rows("SearchProfiles", "profile", fill)
    contact_tabs = contactlib.ensure_tabs(store)
    return {"created": created, "companies_tab_created": made, "contact_tabs_created": contact_tabs}


def main() -> None:
    from .store import SheetStore

    r = setup(SheetStore(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"], os.environ["SHEET_ID"]))
    print(r)
    print("Next: set resumeUrl in 'Config' and paste companies into 'Companies India' "
          "(Company, CompanyID, Active). Edit searches in 'SearchProfiles'.")


if __name__ == "__main__":
    main()
