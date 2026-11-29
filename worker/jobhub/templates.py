"""Mail template rendering. Placeholders: {{FirstName}} {{Company}} {{Role}} {{JobId}} {{JobURL}}
{{ApplyPhrase}} {{PitchLine}} {{SenderName}} {{ResumeURL}}."""
from __future__ import annotations

import re

PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")
DEFAULT_APPLY = "I have applied for the role"


def first_name(name: str) -> str:
    parts = re.sub(r"\(.*?\)", " ", str(name or "")).split()
    return parts[0].capitalize() if parts else "there"


def render(text: str, vars: dict) -> str:
    out = PLACEHOLDER.sub(lambda m: str(vars.get(m.group(1), "")), text or "")
    out = re.sub(r"[ \t]+\n", "\n", out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def unfilled(text: str) -> list[str]:
    """[BRACKET] placeholders left from the seed templates, so we never mail them."""
    return re.findall(r"\[[A-Z][A-Z0-9 ,./'-]{3,}[^\]]*\]", text or "")


def vars_for(contact_name: str, company: str, cfg: dict, job: dict | None = None) -> dict:
    job = job or {}
    return {"FirstName": first_name(contact_name), "Company": company, "Role": job.get("title", ""),
            "JobId": job.get("jobId", ""), "JobURL": job.get("url", ""),
            "ApplyPhrase": cfg.get("applyPhrase") or DEFAULT_APPLY, "PitchLine": job.get("pitch", ""),
            "SenderName": cfg.get("senderName", ""), "ResumeURL": cfg.get("resumeUrl", "")}
