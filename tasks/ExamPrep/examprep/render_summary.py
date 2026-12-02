"""Summary.pdf: overview, then per slide a thumbnail + summary + figure explanations, then glossary."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .common import e, pdf_footer, pdf_image
from .common import fonts as _fonts

ACCENT = colors.HexColor("#1f6f43")
MUTED = colors.HexColor("#5b6670")
BOX = colors.HexColor("#eef5f0")


def make_pdf(path: Path, views: list[dict[str, Any]], ov: dict[str, Any] | None, source: str,
             title: str, word: str = "page") -> None:
    f, fb = _fonts()
    st = {
        "h1": ParagraphStyle("h1", fontName=fb, fontSize=20, leading=25, textColor=ACCENT, spaceAfter=6),
        "h2": ParagraphStyle("h2", fontName=fb, fontSize=14, leading=18, textColor=ACCENT, spaceBefore=4, spaceAfter=4),
        "h3": ParagraphStyle("h3", fontName=fb, fontSize=10.5, leading=14, spaceBefore=6, spaceAfter=2),
        "body": ParagraphStyle("body", fontName=f, fontSize=9.5, leading=13.5, alignment=TA_LEFT),
        "bul": ParagraphStyle("bul", fontName=f, fontSize=9.5, leading=13, leftIndent=12, bulletIndent=2),
        "small": ParagraphStyle("small", fontName=f, fontSize=8, leading=10.5, textColor=MUTED),
        "fig": ParagraphStyle("fig", fontName=f, fontSize=9, leading=12.5),
    }

    def bullets(items: list[str]) -> list[Any]:
        return [Paragraph(e(x), st["bul"], bulletText="•") for x in items]

    def headed(heading: Any, items: list[Any]) -> list[Any]:
        """A heading (or a list of headings) kept together with its first item (never alone at a page bottom)."""
        return [KeepTogether([*(heading if isinstance(heading, list) else [heading]), *items[:1]]), *items[1:]]

    n_rev = sum(1 for v in views if v.get("reviewed"))
    review = ("" if not n_rev else ", checked in a review round" if n_rev == len(views)
              else f", {n_rev} of them checked in a review round")
    story: list[Any] = [Paragraph(f"Summary: {e(title)}", st["h1"]),
                        Paragraph(f"Source: {e(source)} · {len(views)} {word}s · one Claude call per {word}"
                                  f"{review}", st["small"]), Spacer(1, 10)]
    if ov:
        story += headed(Paragraph("Overview", st["h2"]), [Paragraph(e(ov["big_picture"]), st["body"])])
        structure: list[Any] = [Paragraph("Structure", st["h3"])]
        for s in ov["sections"]:
            story += headed(structure + [Paragraph(f"<b>{e(s['title'])}</b> <font color='#5b6670'>({e(s['pages'])})</font>",
                                                st["body"])], bullets(s["points"]))
            structure = []
            story.append(Spacer(1, 3))
        story += headed(Paragraph("Likely exam points", st["h3"]), bullets(ov["exam_points"]))
    story.append(PageBreak())

    W = A4[0] - 3.6 * cm
    H = A4[1] - 3.4 * cm                      # frame height
    for v in views:
        head = Paragraph(f"{e(v['ref'])}: {e(v.get('title') or v['label'])}", st["h2"])
        small = v.get("kind") in ("organisational", "title")
        # real aspect ratio (a fixed 4:3 box would squeeze portrait scans and 16:9 slides), capped in height
        img = pdf_image(v["png"], W * (0.45 if small else 0.78), H * (0.3 if small else 0.55))
        block: list[Any] = [head, img, Spacer(1, 6)]
        if not v.get("summary"):
            story += [KeepTogether(block + [Paragraph("(not summarized yet)", st["small"])]), Spacer(1, 14)]
            continue
        block.append(Paragraph(e(v["summary"]), st["body"]))
        story.append(KeepTogether(block))
        if v["key_points"]:
            story += headed(Paragraph("Key points", st["h3"]), bullets(v["key_points"]))
        for fig in v["figures"]:
            cell = [Paragraph(f"<b>Figure {e(fig['label'])}</b> <font color='#5b6670'>· {e(fig['type'])}</font>", st["fig"]),
                    Paragraph(f"<b>Shows:</b> {e(fig['shows'])}", st["fig"]),
                    Paragraph(f"<b>Reading:</b> {e(fig['reading'])}", st["fig"]),
                    Paragraph(f"<b>→ Takeaway:</b> {e(fig['takeaway'])}", st["fig"])]
            t = Table([[cell]], colWidths=[W])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BOX), ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
            story += [Spacer(1, 5), t]
        if v["terms"]:
            story += headed(Paragraph("Terms", st["h3"]), [
                Paragraph(f"<b>{e(t['term'])}:</b> {e(t['definition'])}", st["bul"], bulletText="•") for t in v["terms"]])
        notes = []
        if v["context_pages"]:
            notes.append(f"Revised with context from {v['context_label']}"
                         + (f": {v['context_note']}" if v["context_note"] else "."))
        if v["still_unclear"]:
            notes.append(f"Unclear: {v['still_unclear']}")
        if v["issues"]:
            notes.append("Corrected in review: " + "; ".join(v["issues"]))
        if notes:
            story += [Spacer(1, 4)] + [Paragraph(e(n), st["small"]) for n in notes]
        story.append(PageBreak())

    if ov and ov["glossary"]:
        story += headed(Paragraph("Glossary", st["h2"]), [
            Paragraph(f"<b>{e(t['term'])}:</b> {e(t['definition'])}", st["bul"], bulletText="•")
            for t in sorted(ov["glossary"], key=lambda t: t["term"].lower())])

    footer = pdf_footer(f)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.6 * cm,
                            bottomMargin=1.8 * cm, title=f"Summary: {title}")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
