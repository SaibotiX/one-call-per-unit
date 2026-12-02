"""PastExamCatalogue.pdf: per topic (most asked first) each cluster with frequency, years, variants from the
reports, the answer as the exam expects it, and where it is in the lectures (or a warning if it is not)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .common import LETTERS, e, fonts, pdf_footer
from .formats import Format
from .render_test import blank_line, cloze_text

ACCENT = colors.HexColor("#1f6f43")
MUTED = colors.HexColor("#5b6670")
BOX = colors.HexColor("#eef5f0")
WARN = colors.HexColor("#fdf0e6")


def make_catalogue_pdf(path: Path, views: list[dict[str, Any]], title: str, formats: dict[str, Format],
                       years: Callable[[dict[str, Any]], str]) -> None:
    f, fb = fonts()
    st = {
        "h1": ParagraphStyle("h1", fontName=fb, fontSize=20, leading=25, textColor=ACCENT, spaceAfter=6),
        "h2": ParagraphStyle("h2", fontName=fb, fontSize=13, leading=17, textColor=ACCENT, spaceBefore=12, spaceAfter=4),
        "q": ParagraphStyle("q", fontName=fb, fontSize=10, leading=13.5, spaceBefore=8, spaceAfter=2),
        "body": ParagraphStyle("body", fontName=f, fontSize=9.5, leading=13),
        "opt": ParagraphStyle("opt", fontName=f, fontSize=9.5, leading=13, leftIndent=30, firstLineIndent=-18),
        "small": ParagraphStyle("small", fontName=f, fontSize=8, leading=10.5, textColor=MUTED, leftIndent=12),
    }
    W = A4[0] - 3.6 * cm
    n_ans = sum(1 for v in views if "question" in v)
    story: list[Any] = [Paragraph(e(title), st["h1"]),
                        Paragraph(f"{len(views)} past exam questions (merged from the exam reports), {n_ans} "
                                  "answered and checked against the lecture documents. Sorted by topic, most asked "
                                  "first. Answers in the reports are often wrong; here the lecture counts.",
                                  st["small"]), Spacer(1, 6)]
    topic = None
    for v in views:
        block: list[Any] = []
        if v["topic"] != topic:                    # the topic heading stays with its first question (KeepTogether)
            topic = v["topic"]
            block.append(Paragraph(e(topic), st["h2"]))
        y = years(v)
        block += [Paragraph(f"{e(v['canonical'])} <font color='#8a5a00' size='8'>◆ {v['count']}×"
                                      f"{' · ' + y if y else ''}{' · ' + e(v['part']) if v['part'] else ''}</font>", st["q"])]
        other = [x for x in v["variants"] if x != v["canonical"]][:4]
        if other:
            block.append(Paragraph("Variants: " + " · ".join(e(x) for x in other), st["small"]))
        q = v.get("question")
        if q:
            F = formats.get(q["format"]) or Format(q["format"], q["format"], "typed", "")
            b = F.behaviour
            inner: list[Any] = [Paragraph(f"<b>{e(F.title)}, {q['points']} pts:</b> "
                                          + (cloze_text(q) if b == "cloze" else e(q["question"])), st["body"])]
            if F.render_front_pdf:
                inner += F.render_front_pdf(q, W - 28)
            if b in ("single", "multi"):
                inner += [Paragraph(("<font color='#2e8b57'>✓</font>" if o["correct"] else "<font color='#c0392b'>✗</font>")
                                    + f"&nbsp;<b>{L}</b>&nbsp;{e(o['text'])}", st["opt"])
                          for L, o in zip(LETTERS, q["shuffled"])]
            elif b == "order":
                inner.append(Paragraph(" → ".join(e(t) for t in q["order_items"]), st["opt"]))
            elif b == "cloze":
                inner += [Paragraph(e(blank_line(i, x)), st["opt"]) for i, x in enumerate(q["blanks"], 1)]
            inner.append(Paragraph(e(q["answer"]), st["body"]))
            inner += [Paragraph(f"• <b>{e(x['label'])}</b>: {e(x['explanation'])}", st["small"]) for x in q["labels"]]
            inner += [Paragraph(f"• {e(g)}", st["small"]) for g in q["grading"]]
            src = ("Lecture: " + "; ".join(e(r["human"]) for r in v["refs"]) if v["covered"]
                   else "<b>Not in the lecture documents</b> (answered from subject knowledge)")
            inner.append(Paragraph(src + (f" – {e(v['coverage_note'])}" if v["coverage_note"] else ""), st["small"]))
            t = Table([[inner]], colWidths=[W - 12])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BOX if v["covered"] else WARN),
                                   ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT if v["covered"] else colors.HexColor("#c0392b")),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 4),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
            t.hAlign = "RIGHT"
            block += [Spacer(1, 2), t]
        else:
            block.append(Paragraph("(not answered yet)", st["small"]))
        story.append(KeepTogether(block))

    footer = pdf_footer(f)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.6 * cm,
                            bottomMargin=1.8 * cm, title=title)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
