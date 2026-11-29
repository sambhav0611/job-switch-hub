"""Cheap pre-AI filters: title vocabulary and years-of-experience band."""
from __future__ import annotations

import re


def norm(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip() + " "


def title_phrases(keywords: str) -> list[str]:
    """Quoted phrases of the LinkedIn keyword string, e.g. '"SDE II" OR "backend engineer"'."""
    return [m.strip() for m in re.findall(r'"([^"]+)"', keywords or "") if m.strip()]


def title_ok(title: str, phrases: list[str]) -> bool:
    if not phrases:
        return True
    t = norm(title)
    return any(norm(p) in t for p in phrases)


_RANGE = re.compile(r"(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)")
_SINGLE = re.compile(r"(\d{1,2})\s*(\+)?\s*(?:years?|yrs?)")


def exp_mentions(text: str) -> list[tuple[int, int | None]]:
    """(minimum, maximum-or-None) for each experience requirement in the text."""
    t = " " + str(text).lower().replace("–", "-").replace("—", "-") + " "
    t = re.sub(r"\s+", " ", t)
    out: list[tuple[int, int | None]] = []
    taken: list[tuple[int, int]] = []
    for rx, is_range in ((_RANGE, True), (_SINGLE, False)):
        for m in rx.finditer(t):
            if any(a <= m.start() < b for a, b in taken):
                continue
            after = t[m.end(): m.end() + 30].split(".")[0]
            before = t[max(0, m.start() - 25): m.start()].split(".")[-1]
            if not (re.search(r"experience|exp\b|expertise|hands-on", after)
                    or re.search(r"experience|minimum|at least|min\b", before)):
                continue  # e.g. "founded 25 years ago"
            taken.append((m.start(), m.end()))
            out.append((int(m.group(1)), int(m.group(2)) if is_range else None))
    return out


def experience_ok(text: str, min_exp: float, max_exp: float | None) -> bool:
    """Keep unless the posting clearly asks for more than max_exp or less than min_exp."""
    ms = exp_mentions(text)
    if not ms:
        return True
    required = max(lo for lo, _ in ms)
    if max_exp is not None and required > max_exp:
        return False
    if all(hi is not None and hi < min_exp for _, hi in ms):
        return False
    return True
