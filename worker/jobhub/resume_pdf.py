"""Render a structured resume as a one-page, ATS-safe PDF and score its keyword coverage.

ATS-safe means: a single column, a standard font, no tables/images/icons/text boxes, plain bullets, standard
section headings, and real selectable text, so every parser reads it in the right order.
"""
from __future__ import annotations

import io
import re
from xml.sax.saxutils import escape

from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

SIZES = (10.0, 9.5, 9.0, 8.5)  # below 8.5pt a human reader struggles, so trim bullets instead
SECTIONS = (("skills", "TECHNICAL SKILLS"), ("experience", "EXPERIENCE"), ("projects", "PROJECTS"),
            ("education", "EDUCATION"), ("certifications", "CERTIFICATIONS"))


def clean(s) -> str:
    """Latin-1 safe text: Helvetica cannot draw other glyphs, and ATS parsers prefer plain punctuation."""
    s = str(s or "").replace("\u2022", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", s.encode("cp1252", "ignore").decode("cp1252")).strip()


def _lines(data: dict, drop: int = 0) -> list[tuple[str, dict]]:
    """Flatten the resume into styled lines; `drop` removes that many trailing experience bullets (space fallback)."""
    exp = [dict(e, bullets=list(e.get("bullets") or [])) for e in data.get("experience") or []]
    for _ in range(drop):
        for e in reversed(exp):  # oldest roles lose bullets first, never below one
            if len(e["bullets"]) > 1:
                e["bullets"].pop()
                break
    return exp


def render(data: dict, drop: int = 0) -> tuple[bytes, int]:
    """(pdf bytes, pages) for one font size sweep: the largest size that fits on one page wins."""
    pages = 0
    for size in SIZES:
        pdf, pages = _build(data, size, drop)
        if pages == 1:
            return pdf, 1
    return pdf, pages


def one_page(data: dict) -> tuple[bytes, int]:
    """Shrink the font, then trim the weakest bullets, until the resume fits on a single page."""
    for drop in range(0, 12):
        pdf, pages = render(data, drop)
        if pages == 1:
            return pdf, drop
    raise ValueError("resume does not fit on one page even after trimming")


def _build(data: dict, size: float, drop: int) -> tuple[bytes, int]:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=11 * mm,
                            bottomMargin=11 * mm, title=clean(data.get("name")), author=clean(data.get("name")))
    lead = size * 1.22
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=size, leading=lead)
    name = ParagraphStyle("n", parent=base, fontName="Helvetica-Bold", fontSize=size + 8, leading=size + 11, alignment=TA_CENTER)
    center = ParagraphStyle("c", parent=base, alignment=TA_CENTER)
    head = ParagraphStyle("h", parent=base, fontName="Helvetica-Bold", fontSize=size + 0.5, spaceBefore=size * 0.55, spaceAfter=1)
    bold = ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", spaceBefore=size * 0.3)
    p = lambda text, st=base: Paragraph(escape(clean(text)), st)  # noqa: E731
    rich = lambda b, rest, st=base: Paragraph(f"<b>{escape(clean(b))}</b>" + (f" {escape(clean(rest))}" if rest else ""), st)  # noqa: E731

    def bullets(items):
        items = [clean(b) for b in items if clean(b)]
        return ListFlowable([ListItem(Paragraph(escape(b), base), leftIndent=10) for b in items], bulletType="bullet",
                            start="-", bulletFontSize=size, leftIndent=10, bulletOffsetY=0) if items else None

    def section(title):
        return [Paragraph(title, head), HRFlowable(width="100%", thickness=0.6, color="black", spaceAfter=2)]

    story = [p(data.get("name"), name)]
    if clean(data.get("headline")):
        story.append(p(data["headline"], center))
    contact = " | ".join(clean(c) for c in data.get("contact") or [] if clean(c))
    if contact:
        story.append(p(contact, center))
    if clean(data.get("summary")):
        story += section("PROFESSIONAL SUMMARY") + [p(data["summary"])]
    if data.get("skills"):
        story += section("TECHNICAL SKILLS")
        for g in data["skills"]:
            story.append(rich(f"{clean(g.get('group'))}:", ", ".join(clean(i) for i in g.get("items") or [] if clean(i))))
    exp = _lines(data, drop)
    if exp:
        story += section("EXPERIENCE")
        for e in exp:
            where = " | ".join(x for x in (clean(e.get("company")), clean(e.get("location"))) if x)
            story.append(KeepTogether([rich(f"{clean(e.get('title'))}, {where}" if clean(e.get("title")) else where,
                                            f"({clean(e.get('dates'))})" if clean(e.get("dates")) else "", bold)]))
            if bullets(e["bullets"]):
                story.append(bullets(e["bullets"]))
    for key, title in SECTIONS[2:]:
        items = data.get(key) or []
        if not items:
            continue
        story += section(title)
        for it in items:
            if isinstance(it, str):
                story.append(p(it))
            elif key == "projects":
                story.append(rich(clean(it.get("name")), "", bold))
                if bullets(it.get("bullets") or []):
                    story.append(bullets(it["bullets"]))
            else:
                line = ", ".join(x for x in (clean(it.get("degree")), clean(it.get("school"))) if x)
                story.append(rich(line, f"({clean(it.get('dates'))})" if clean(it.get("dates")) else ""))
                if clean(it.get("details")):
                    story.append(p(it["details"]))
    doc.build(story)
    return buf.getvalue(), doc.page


def plain_text(data: dict) -> str:
    """Everything the ATS will read, for keyword coverage."""
    parts = [data.get("headline"), data.get("summary")]
    parts += [f"{g.get('group')} {' '.join(g.get('items') or [])}" for g in data.get("skills") or []]
    for e in data.get("experience") or []:
        parts += [e.get("title"), e.get("company"), *(e.get("bullets") or [])]
    for p in data.get("projects") or []:
        parts += [p.get("name"), *(p.get("bullets") or [])] if isinstance(p, dict) else [p]
    return clean(" ".join(str(x) for x in parts if x)).lower()


def _has(text: str, kw: str) -> bool:
    k = clean(kw).lower()
    return bool(k) and re.search(r"(?<![a-z0-9+#])" + re.escape(k) + r"(?![a-z0-9+#])", text) is not None


def coverage(data: dict, keywords: list[str]) -> tuple[int, list[str]]:
    """(percent of JD keywords present in the resume, the missing ones)."""
    kws = list(dict.fromkeys(clean(k) for k in keywords if clean(k)))
    if not kws:
        return 0, []
    text = plain_text(data)
    missing = [k for k in kws if not _has(text, k)]
    return round(100 * (len(kws) - len(missing)) / len(kws)), missing


def grounded(data: dict, base_text: str) -> list[str]:
    """Employers, schools and contact details that are not in the base resume: the model must not invent them."""
    low = clean(base_text).lower()
    bad = [str(e.get("company")) for e in data.get("experience") or [] if clean(e.get("company")) and clean(e["company"]).lower() not in low]
    bad += [str(e.get("school")) for e in data.get("education") or [] if isinstance(e, dict) and clean(e.get("school")) and clean(e["school"]).lower() not in low]
    return bad
