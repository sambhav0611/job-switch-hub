"""Create tabs/headers/dropdowns and seed example searches.   python -m worker.jobhub.init_sheets
Safe to re-run: existing tabs keep their data; only missing tabs and columns are added."""
from __future__ import annotations

import os

from .spec import DEFAULT_PROMPT

ENGINEER_TITLES = "Software Engineer, Software Development Engineer, SDE, SDE II, SDE 2, Software Engineer II, Backend Engineer, Member of Technical Staff"

SEED = {
    "SearchProfiles": [
        {"profile": "India Big Tech", "active": "TRUE", "location": "India", "title": ENGINEER_TITLES,
         "jobType": "Full time", "postedWithin": "Past 24 hours", "companiesTab": "Companies India",
         "minExp": 3, "maxExp": 8, "minScore": 80, "maxScore": 100, "promptCode": "DEFAULT",
         "notes": "Only companies listed in the 'Companies India' tab."},
        {"profile": "Dubai Software", "active": "TRUE", "location": "Dubai, United Arab Emirates",
         "title": ENGINEER_TITLES, "jobType": "Full time", "postedWithin": "Past 24 hours", "companiesTab": "",
         "minExp": 3, "maxExp": 8, "minScore": 75, "maxScore": 100, "promptCode": "DEFAULT",
         "notes": "Blank companiesTab = any company."},
    ],
    "Config": [
        {"setting": "resumeUrl", "value": "", "notes": "Public link to your resume (PDF, Google Drive 'anyone with the link', or Google Doc). Used for scoring and later attached to mails."},
        {"setting": "maxNewPerRun", "value": 12, "notes": "Max job pages fetched per run (each ~30s)."},
    ],
    "Prompts": [{"promptCode": "DEFAULT", "prompt": DEFAULT_PROMPT}],
}
COMPANY_HEADERS = ["Company", "CompanyID", "Active", "Notes"]


def setup(store) -> dict:
    created = store.ensure()
    for tab, rows in SEED.items():
        if tab in created:
            store.append(tab, rows)
    made = store.create_tab("Companies India", COMPANY_HEADERS)
    return {"created": created, "companies_tab_created": made}


def main() -> None:
    from .store import SheetStore

    r = setup(SheetStore(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"], os.environ["SHEET_ID"]))
    print(r)
    print("Next: set resumeUrl in 'Config' and paste companies into 'Companies India' "
          "(Company, CompanyID, Active). Edit searches in 'SearchProfiles'.")


if __name__ == "__main__":
    main()
