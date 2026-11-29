"""Turn a SearchProfiles sheet row into a validated search spec."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import filters

JOB_TYPES = {"full time": "F", "full-time": "F", "fulltime": "F", "part time": "P", "part-time": "P",
             "contract": "C", "temporary": "T", "internship": "I", "volunteer": "V", "other": "O"}
POSTED = {"past 6 hours": 21600, "past 12 hours": 43200, "past 24 hours": 86400, "24 hours": 86400,
          "past day": 86400, "past week": 604800, "week": 604800, "past month": 2592000, "month": 2592000}

DEFAULT_PROMPT = """You are a rigorous technical recruiting analyst. Score how well the candidate's resume matches each job, independently.
- Be calibrated: 50 is a coin flip, 85+ is a near-perfect match, below 40 means significant gaps.
- Consider skills, seniority and years of experience ({{minExp}}-{{maxExp}} years is the target band), and domain.
- Search profile: {{profile}} ({{location}}).

## CANDIDATE RESUME
{{resume}}

## JOBS
{{jobs}}"""


@dataclass
class Spec:
    name: str
    location: str
    geo_id: str
    keywords: str
    phrases: list[str]
    job_types: list[str]
    posted_seconds: int
    companies_tab: str
    min_exp: float
    max_exp: float | None
    min_score: float
    max_score: float
    prompt_code: str
    errors: list[str] = field(default_factory=list)


def truthy(v) -> bool:
    return str(v).strip().upper() in ("TRUE", "Y", "YES", "1")


def _num(v, default):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return default


def titles_to_keywords(title: str) -> str:
    """'Software engineer, SDE II' -> '"Software engineer" OR "SDE II"'. Quoted/OR strings pass through."""
    t = str(title or "").strip()
    if '"' in t or re.search(r"\bOR\b", t):
        return t
    parts = [x.strip() for x in re.split(r"[,;\n|]", t) if x.strip()]
    return " OR ".join(f'"{x}"' for x in parts)


def parse_profile(row: dict) -> Spec:
    errs: list[str] = []
    name = str(row.get("profile", "")).strip() or "(unnamed)"
    keywords = titles_to_keywords(row.get("title", ""))
    if not keywords:
        errs.append("title is empty")
    location = str(row.get("location", "")).strip()
    geo = str(row.get("geoId", "")).strip()
    if not location and not geo:
        errs.append("location is empty")
    types = []
    for t in re.split(r"[,;/]", str(row.get("jobType", "")).strip().lower()):
        t = t.strip()
        if not t:
            continue
        if t in JOB_TYPES:
            types.append(JOB_TYPES[t])
        else:
            errs.append(f"unknown jobType '{t}' (use: Full time, Part time, Contract, Temporary, Internship)")
    posted_raw = str(row.get("postedWithin", "")).strip().lower()
    posted = POSTED.get(posted_raw) if posted_raw else 86400
    if posted is None:
        errs.append(f"unknown postedWithin '{posted_raw}' (use: Past 24 hours, Past week, Past month)")
        posted = 86400
    max_exp = _num(row.get("maxExp"), None)
    return Spec(name=name, location=location, geo_id=geo, keywords=keywords,
                phrases=filters.title_phrases(keywords), job_types=sorted(set(types)), posted_seconds=posted,
                companies_tab=str(row.get("companiesTab", "")).strip(), min_exp=_num(row.get("minExp"), 0),
                max_exp=max_exp, min_score=_num(row.get("minScore"), 80), max_score=_num(row.get("maxScore"), 100),
                prompt_code=str(row.get("promptCode", "")).strip() or "DEFAULT", errors=errs)


def company_ids(rows: list[dict]) -> tuple[list[str], set[str]]:
    """Reads a company tab shaped like the reference sheet (Company, CompanyID, Active, Notes).
    A blank Active counts as active; only FALSE/N/NO switches a company off."""
    ids, names = [], set()
    for r in rows:
        low = {str(k).strip().lower(): v for k, v in r.items()}
        name = str(low.get("company", "")).strip()
        cid = str(low.get("companyid", low.get("linkedincompanyid", ""))).strip()
        if name:
            names.add(name.lower())
        if str(low.get("active", "")).strip().upper() in ("FALSE", "N", "NO", "0"):
            continue
        if cid:
            ids.append(cid)
    return ids, names
