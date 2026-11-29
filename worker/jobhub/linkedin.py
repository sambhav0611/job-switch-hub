"""LinkedIn public (guest) job search: URL building and HTML parsing. No login."""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

SEARCH_PAGE = "https://www.linkedin.com/jobs/search/"  # first page: ~60 cards in one request (what the n8n flow uses)
SEARCH_API = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
POSTING_API = "https://www.linkedin.com/jobs/view/{job_id}"
HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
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
    link: str = ""  # tracked href from the search card; fetched in preference to the bare url


def build_search_params(keywords: str, location: str = "", max_age_seconds: int = 86400,
                        company_ids: list[str] | None = None, start: int = 0,
                        job_types: list[str] | None = None, geo_id: str = "") -> dict:
    p = {"keywords": keywords, "f_TPR": f"r{max_age_seconds}", "sortBy": "DD", "start": start}
    if location:
        p["location"] = location
    if geo_id:
        p["geoId"] = geo_id
    if company_ids:
        p["f_C"] = ",".join(company_ids)
    if job_types:
        p["f_JT"] = ",".join(job_types)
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
        href = link.get("href", "") if link else ""
        jobs.append(Job(
            job_id=job_id,
            title=title.get_text(strip=True),
            company=company.get_text(strip=True) if company else "",
            location=loc.get_text(strip=True) if loc else "",
            url=f"https://www.linkedin.com/jobs/view/{job_id}",
            company_id=cid,
            link=href,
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


class PoliteClient:
    """Rate-limit-aware wrapper: spaced requests, backoff retries, circuit breaker.

    Every request waits `min_gap`..`max_gap` seconds after the previous one
    (the n8n flow used a flat 20s per job page). A 429 or challenge page is
    retried after `backoff` seconds (growing); `max_blocks` consecutive
    failures raise Blocked so the run stops instead of hammering LinkedIn.
    """

    def __init__(self, session=None, min_gap=20.0, max_gap=35.0, backoff=(45, 120, 240),
                 max_blocks=3, sleep=time.sleep, rand=random.uniform, log=print):
        self.session = session or requests.Session()
        self.min_gap, self.max_gap = min_gap, max_gap
        self.backoff, self.max_blocks = backoff, max_blocks
        self._sleep, self._rand, self._log = sleep, rand, log
        self._last = None
        self.blocks = 0
        self.ctx = ""
        self.stats: dict = {}

    def _pace(self):
        """Wait out the gap; return the real seconds since the previous request."""
        if self._last is None:
            return None
        since = time.monotonic() - self._last
        wait = self._rand(self.min_gap, self.max_gap) - since
        if wait > 0:
            self._sleep(wait)
            since += wait
        return since

    def _fetch(self, url, params=None, kind="request"):
        label = f"{kind} [{self.ctx}]" if self.ctx else kind
        for attempt in range(len(self.backoff) + 1):
            gap = self._pace()
            gap_txt = "first request" if gap is None else f"{gap:.0f}s after previous"
            t0 = time.monotonic()
            try:
                text = _get(self.session, url, params)
                self._last = time.monotonic()
                self.blocks = 0
                self._record(kind, True)
                self._log(f"[ok] {label} {self._last - t0:.1f}s, {gap_txt}" + (f", retry {attempt}" if attempt else ""))
                return text
            except Blocked as e:
                self._last = time.monotonic()
                self.blocks += 1
                self._record(kind, False, gap)
                self._log(f"[blocked] {label} {e} after {self._last - t0:.1f}s, {gap_txt}, "
                          f"consecutive blocks {self.blocks}/{self.max_blocks}")
                if self.blocks >= self.max_blocks or attempt == len(self.backoff):
                    raise Blocked(f"{kind} [{self.ctx}] {e}; giving up after {self.blocks} consecutive blocks") from e
                self._log(f"[backoff] {label} waiting {self.backoff[attempt]}s before retry {attempt + 1}")
                self._sleep(self.backoff[attempt])

    def _record(self, kind, ok, gap=None):
        st = self.stats.setdefault(kind, {"ok": 0, "blocked": 0, "blocked_gaps": []})
        st["ok" if ok else "blocked"] += 1
        if not ok and gap is not None:
            st["blocked_gaps"].append(round(gap))

    def summary(self) -> str:
        if not self.stats:
            return "no LinkedIn requests made"
        parts = []
        for kind, st in self.stats.items():
            txt = f"{kind}: {st['ok']} ok, {st['blocked']} blocked"
            if st["blocked_gaps"]:
                txt += f" (gaps before blocks: {st['blocked_gaps']}s)"
            parts.append(txt)
        return "; ".join(parts)

    def search(self, params: dict) -> list[Job]:
        first = not params.get("start")
        return parse_search_results(self._fetch(SEARCH_PAGE if first else SEARCH_API, params, "search"))

    def posting(self, job: Job) -> dict:
        return parse_posting(self._fetch(job.link or POSTING_API.format(job_id=job.job_id), None, "job-page"))
