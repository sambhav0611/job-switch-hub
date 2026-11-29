"""LinkedIn public (guest) job search: URL building and HTML parsing. No login."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

SEARCH_API = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
POSTING_API = "https://www.linkedin.com/jobs/view/{job_id}"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


class Blocked(Exception):
    """LinkedIn answered with a rate-limit / auth wall."""


@dataclass
class Job:
    job_id: str
    title: str
    company: str
    location: str
    url: str
    description: str = ""
    company_id: str = ""


def build_search_params(keywords: str, geo_id: str, max_age_seconds: int,
                        company_ids: list[str] | None = None, start: int = 0) -> dict:
    p = {
        "keywords": keywords,
        "geoId": geo_id,
        "f_TPR": f"r{max_age_seconds}",
        "sortBy": "DD",
        "start": start,
    }
    if company_ids:
        p["f_C"] = ",".join(company_ids)
    return p


def is_challenge(html: str) -> bool:
    """Throttled clients get a tiny JS/meta-refresh page with HTTP 200."""
    return len(html) < 60000 and 'http-equiv="refresh"' in html[:600]


def _get(session: requests.Session, url: str, params: dict | None = None) -> str:
    r = session.get(url, params=params, headers=HEADERS, timeout=20)
    if r.status_code in (429, 999, 401, 403):
        raise Blocked(f"HTTP {r.status_code} from LinkedIn")
    r.raise_for_status()
    if is_challenge(r.text):
        raise Blocked("LinkedIn served an anti-bot challenge page")
    return r.text


def parse_search_results(html: str) -> list[Job]:
    soup = BeautifulSoup(html, "lxml")
    jobs: list[Job] = []
    for li in soup.select("li"):
        card = li.select_one("div.base-card")
        if not card:
            continue
        urn = card.get("data-entity-urn", "")
        job_id = urn.split(":")[-1] if urn else ""
        link = li.select_one("a.base-card__full-link")
        title = li.select_one(".base-search-card__title")
        company = li.select_one(".base-search-card__subtitle")
        loc = li.select_one(".job-search-card__location")
        if not job_id or not title:
            continue
        company_link = company.select_one("a") if company else None
        cid = ""
        if company_link and company_link.get("href"):
            m = re.search(r"/company/([^/?]+)", company_link["href"])
            cid = m.group(1) if m else ""
        jobs.append(Job(
            job_id=job_id,
            title=title.get_text(strip=True),
            company=company.get_text(strip=True) if company else "",
            location=loc.get_text(strip=True) if loc else "",
            url=f"https://www.linkedin.com/jobs/view/{job_id}",
            company_id=cid,
        ))
    return jobs


def parse_posting(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    desc = soup.select_one("div.description__text") or soup.select_one(".show-more-less-html__markup")
    text = re.sub(r"\s+", " ", desc.get_text(" ", strip=True)) if desc else ""
    closed = bool(re.search(r"no longer accepting applications", html, re.I))
    return {"description": text, "closed": closed}


def search(session: requests.Session, params: dict) -> list[Job]:
    return parse_search_results(_get(session, SEARCH_API, params))


def fetch_description(session: requests.Session, job_id: str, delay: float = 0) -> dict:
    if delay:
        time.sleep(delay)
    return parse_posting(_get(session, POSTING_API.format(job_id=job_id)))
