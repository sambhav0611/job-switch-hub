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


DEFAULT_TAILOR_PROMPT = """You are an expert resume writer and ATS (applicant tracking system) specialist. Rewrite the candidate's BASE RESUME into a one-page resume tailored to the JOB DESCRIPTION below.

TRUTH RULES (never break these)
- Use ONLY facts in the base resume. Never invent employers, titles, dates, degrees, certifications, metrics, tools or skills.
- If the JD asks for a skill the base resume does not show, do NOT add it. List it in "gaps" instead.
- Keep employers, job titles, dates and education exactly as in the base resume. You may reorder, merge, shorten and rephrase bullets.

ATS RULES
- Mirror the JD's exact wording for skills and tools that the candidate really has (e.g. write "Kubernetes", not "container orchestration"). Spell out an acronym once with the short form, e.g. "Amazon Web Services (AWS)", when both forms appear in the JD.
- Put the JD's most important hard skills first in "skills", grouped under plain headings (Languages, Backend, Cloud and DevOps, Databases, Tools).
- Use JD keywords inside experience bullets, in context, and not only in the skills list.
- Open each bullet with a strong past-tense action verb, keep one idea per bullet, and keep every real number or metric. No first-person pronouns.
- Soft skills (ownership, collaboration, leadership, mentoring, communication) do NOT need their own bullets. Either add the JD's wording into an existing bullet where the base resume already shows it (e.g. "Mentored 3 engineers" becomes "Mentored and led 3 engineers, collaborating with product and QA"), or list them as a comma-separated "Soft Skills" group inside "skills". Only include soft skills the base resume supports.
- "headline" is a plain title close to the JD's role title that the candidate can truthfully hold, plus years of experience. "summary" is 2 or 3 lines aimed at this JD.
- It must fit on ONE page: at most about 14 bullets in total, the most JD-relevant roles and bullets first. Drop what is least relevant.
- Plain text only: no tables, icons, emojis or special characters.

Return ONLY a JSON object with exactly these keys:
{
 "name": "", "contact": ["email", "phone", "city", "linkedin url", "github url"],
 "headline": "", "summary": "",
 "skills": [{"group": "", "items": [""]}],
 "experience": [{"company": "", "title": "", "location": "", "dates": "", "bullets": [""]}],
 "projects": [{"name": "", "bullets": [""]}],
 "education": [{"school": "", "degree": "", "dates": "", "details": ""}],
 "certifications": [""],
 "jd_keywords": {"hard": ["tools, languages, frameworks, domains the JD requires"], "soft": ["soft skills the JD asks for"]},
 "gaps": ["important JD requirements the base resume does not show"]
}
"contact" must come from the base resume. Use [] for sections the base resume does not have.

## JOB
Title: {{title}}
Company: {{company}}
Location: {{location}}

{{description}}

## BASE RESUME
{{resume}}"""
