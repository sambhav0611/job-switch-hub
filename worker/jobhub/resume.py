"""Load the resume text from a public URL (PDF, Google Drive/Docs share link, or plain text/HTML)."""
from __future__ import annotations

import io
import re

import requests


def normalize_url(url: str) -> str:
    """Turn Google share links into direct-download links; leave everything else alone."""
    u = url.strip()
    m = re.search(r"drive\.google\.com/file/d/([\w-]+)", u) or re.search(r"drive\.google\.com/.*[?&]id=([\w-]+)", u)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    m = re.search(r"docs\.google\.com/document/d/([\w-]+)", u)
    if m:
        return f"https://docs.google.com/document/d/{m.group(1)}/export?format=txt"
    return u


def fetch(url: str, session=None) -> tuple[bytes, str]:
    r = (session or requests).get(normalize_url(url), timeout=60, allow_redirects=True,
                                  headers={"User-Agent": "Mozilla/5.0 job-switch-hub"})
    r.raise_for_status()
    return r.content, r.headers.get("content-type", "").lower()


def to_text(data: bytes, content_type: str = "") -> str:
    if data[:5] == b"%PDF-" or "pdf" in content_type:
        from pypdf import PdfReader

        text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    else:
        text = data.decode("utf-8", errors="ignore")
        if "html" in content_type or text.lstrip().lower().startswith(("<!doctype", "<html")):
            from bs4 import BeautifulSoup

            text = BeautifulSoup(text, "lxml").get_text("\n")
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def load(url: str, session=None) -> str:
    text = to_text(*fetch(url, session))
    if len(text) < 200:
        raise ValueError(f"resume at the URL has only {len(text)} readable characters "
                         "(is the link public, and is the PDF text-based rather than a scan?)")
    return text
