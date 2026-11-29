# Getting the secrets (one time)

## 1. Google Sheet + service account (free)
1. Create a new Google Sheet (any name). Copy the ID from its URL: `docs.google.com/spreadsheets/d/<SHEET_ID>/edit`.
2. console.cloud.google.com -> create a project -> **APIs & Services -> Library** -> enable **Google Sheets API** and **Google Drive API**.
3. **IAM & Admin -> Service Accounts -> Create**, any name. Open it -> **Keys -> Add key -> JSON**; a file downloads.
4. Open the Sheet -> **Share** -> paste the service account's email (`...@...iam.gserviceaccount.com`) as **Editor**.
5. Copy the JSON to the VM: `scp -i ~/.ssh/oracle_jobhub ~/Downloads/<file>.json ubuntu@<IP>:~/service-account.json`

## 2. Telegram
1. In Telegram message **@BotFather** -> `/newbot` -> copy the **token**.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `"chat":{"id":<NUMBER>}`.

## 3. Gemini
aistudio.google.com/apikey -> Create API key (free tier).

## 4. Put them on the VM
```bash
sudo nano /etc/jobhub.env       # SHEET_ID, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GEMINI_API_KEY
cd ~/job-switch-hub && git pull
set -a; . /etc/jobhub.env; set +a
.venv/bin/python -m worker.jobhub.init_sheets     # creates tabs and seeds profiles
```
Then in the Sheet:
- **Config** tab, row `resumeUrl`: a public link to your resume. PDF, a Google Drive file shared as "Anyone with the link", or a Google Doc all work (a scanned/image-only PDF doesn't: it needs real text). You can instead set `RESUME_URL` in `/etc/jobhub.env`. The **Resume** tab is only an optional fallback.
- **Companies India** tab: your company list, same format as your old Companies tab (`Company`, `CompanyID`, `Active`). Blank Active counts as active; only FALSE switches a company off. You can import the old tab via File -> Import.
- **SearchProfiles** tab: one row per search (dropdowns for jobType / postedWithin):

| column | meaning |
|---|---|
| `profile` | label shown in Telegram |
| `active` | TRUE / FALSE |
| `location` | e.g. `India`, `Dubai, United Arab Emirates` (optional `geoId` overrides it) |
| `title` | comma separated: `Software Engineer, SDE II, Backend Engineer`. Jobs whose title contains none of these are dropped |
| `jobType` | Full time, Part time, Contract, Temporary, Internship (comma separate several) |
| `postedWithin` | Past 6 hours / 12 hours / 24 hours / week / month |
| `companiesTab` | name of a tab listing companies; blank = any company (new ones land in **Discovered Companies**) |
| `minExp` / `maxExp` | years band; postings asking for more/less are dropped before scoring |
| `minScore` / `maxScore` | only scores inside this range go to Telegram (blank maxScore = 100); the rest are saved as LOW |
| `promptCode` | row in the **Prompts** tab (blank = DEFAULT). Placeholders: `{{resume}} {{jobs}} {{profile}} {{location}} {{minExp}} {{maxExp}}` |

Typos in a row never crash the scan: you get a Telegram note saying what to fix.

## 5. First run
```bash
set -a; . /etc/jobhub.env; set +a
.venv/bin/python -m worker.jobhub.pipeline
```
After that cron runs it every 2 hours (log: `~/jobhub-data/pipeline.log`).
