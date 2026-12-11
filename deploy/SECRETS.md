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

## 6. Gmail (drafts + sending), one time
1. In the same Google Cloud project: **Library -> Gmail API -> Enable**.
2. **APIs & Services -> OAuth consent screen**: External, add yourself as a **Test user**. (Publish to "In production" later so the token doesn't expire after 7 days; for personal use you can ignore the "unverified app" warning.)
3. **Credentials -> Create credentials -> OAuth client ID -> Desktop app**. Copy the client ID and secret.
4. On the VM:
```bash
GMAIL_CLIENT_ID=... GMAIL_CLIENT_SECRET=... .venv/bin/python -m worker.jobhub.gmail_auth
```
Open the printed URL, approve, your browser then shows an error page at `http://localhost:1/?code=...`. Copy the `code` value from the address bar and paste it back. Put the three printed values (`GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`) into `/etc/jobhub.env`.

## 7. FullEnrich (optional)
Put `FULLENRICH_API_KEY` in `/etc/jobhub.env`. Without it, add emails by hand in the Contacts tab.

## 8. Review site on Render (free)
1. Push the repo to GitHub, then on render.com: **New -> Blueprint** -> pick the repo (it reads `render.yaml`).
2. Set the env vars it asks for: `GOOGLE_SERVICE_ACCOUNT_JSON` (paste the **whole JSON text**), `SHEET_ID`, `SITE_PASSWORD` (choose a long one).
3. Open the `onrender.com` URL and log in. The free plan sleeps after 15 min idle, so the first load takes ~30 s.
Gmail credentials are NOT on Render; only the VM can touch your mailbox.

## 9. Before the first real send
- **Templates** tab: replace every `[BRACKET]` placeholder (drafts are refused while any remain).
- **Config** tab: `mode` starts as `DRAFT` (nothing is sent). Switch to `SEND` when you trust the drafts.
- Re-run `init_sheets` after `git pull` (adds new columns) and `sudo -E bash deploy/oracle/setup.sh` (adds crons and the Telegram button service).

## Tailored resumes (one-page ATS PDF per matched job, stored on Drive)

1. In the same Google Cloud project as Gmail: APIs & Services > Library > enable **Google Drive API**.
2. Re-run `python -m worker.jobhub.gmail_auth` (it now asks for Gmail + Drive access, `drive.file` only: the app sees just the files it creates). Put the new `GMAIL_REFRESH_TOKEN` in `/etc/jobhub.env`.
3. `git pull`, `sudo bash deploy/oracle/setup.sh` (installs reportlab, adds the 10-minute `tailor` cron), then `python -m worker.jobhub.init_sheets` (adds the Jobs columns and the JD tab).
4. The worker creates a Drive folder "JobHub Tailored Resumes" itself and saves its id in Config `resumeFolderId`.

Config: `tailorEnabled` (TRUE), `tailorMaxPerRun` (4), `tailorRetentionDays` (7), `tailoredLinkPublic` (FALSE = only your Google account can open the link), `resumeFolderName`. Prompts tab: add promptCode `TAILOR` to override the default tailoring prompt. Mails always attach the base resume from `resumeUrl`.

## Gemini models

The app asks your key which models it can call and uses, in order: Gemini 3.8 Flash, 3.6 Flash, 4 Hydrogen, 3 Flash, 3.5 Flash Lite, 3.1 Flash Lite, 2.5 Flash Lite, Gemma 4 31B, Gemma 4 26B (those the key has). A model that hits its quota rests until the quota resets (state in `~/jobhub-data/gemini_state.json`) and the next one takes over.
Check the chain: `python -m worker.jobhub.gemini_probe` (add `--test` to send one request to each). Pin your own order with `GEMINI_MODELS=id1,id2` in `/etc/jobhub.env` (`GEMINI_MODEL` is no longer used).

## Contacts per profile
Each row in `SearchProfiles` has a `contactsTab` (e.g. `Contacts India`, `Contacts Dubai`; blank = `Contacts`). A job only picks recruiters from its own profile's tab. `init_sheets` creates the tabs and fills the two default profiles. Move any existing rows out of `Contacts` into the right tab (same columns). Cold-lane contacts can live in any tab.
