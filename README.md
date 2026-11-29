# job-switch-hub

Free, automated job hunt: LinkedIn scrape -> Gemini resume match -> Telegram digest,
plus a review-first recruiter outreach site. Google Sheets is the database.

- `worker/` Python workers run by GitHub Actions cron (cloud, Mac not needed)
- `web/` FastAPI review site (added later)

## Step 1: LinkedIn probe

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m worker.jobhub.probe        # locally
```
Or run the **LinkedIn probe** workflow from the repo's Actions tab to see if GitHub's
runners are allowed. Posting pages need ~40s spacing between requests or LinkedIn
serves a challenge page (the client raises `Blocked` and the worker must back off).

Tests: `.venv/bin/python -m pytest -q`
