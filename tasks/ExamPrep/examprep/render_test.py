"""Test.pdf: questions by topic (open with writing lines, SC ○, MC □, ordering
blanks, cloze gaps), then the answer key. Rendering follows each format's behaviour; a format may add answer-key lines."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .common import LETTERS, e, fonts, pdf_footer, pdf_image
from .formats import CLOZE_MARK, Format

ACCENT = colors.HexColor("#1f6f43")
MUTED = colors.HexColor("#5b6670")
LINE = colors.HexColor("#c5ccd2")
BOX = colors.HexColor("#eef5f0")


def cloze_text(q: dict[str, Any], gap: str = "__________") -> str:
    return CLOZE_MARK.sub(lambda m: f"<b>({m.group(1)})</b>&nbsp;{gap}", e(q["question"]))


def blank_line(i: int, b: dict[str, Any]) -> str:
    alts = f" (also: {', '.join(b['alternatives'])})" if b.get("alternatives") else ""
    return f"({i}) {b['answer']}{alts}"


def _image(png: str, width: float) -> Image:
    return pdf_image(png, width)


def make_test_pdf(path: Path, views: list[dict[str, Any]], title: str, source: str, word: str,
                  formats: dict[str, Format], heading: str = "Exam questions", has_exams: bool | None = None,
                  extra: list[Any] | None = None) -> None:
    """has_exams: the course has past exams (◆ explained in the intro); None = any question has an exam_ref.
    extra: reportlab flowables and/or paths of PDF files appended after the answer key (course.add_test_pages);
    without questions the file holds only the title and these pages (only the PDFs, if there are no flowables)."""
    extra = list(extra or [])
    pdfs = [Path(x) for x in extra if isinstance(x, (str, Path))]
    flow = [x for x in extra if not isinstance(x, (str, Path))]
    if pdfs and not flow and not any(v["questions"] for v in views):
        _concat(path, pdfs)
        return
    f, fb = fonts()
    st = {
        "h1": ParagraphStyle("h1", fontName=fb, fontSize=20, leading=25, textColor=ACCENT, spaceAfter=6),
        # a view's heading goes into the KeepTogether of its first question (keepWithNext is ignored before a
        # KeepTogether), so it never stays alone at the bottom of a page
        "h2": ParagraphStyle("h2", fontName=fb, fontSize=12.5, leading=16, textColor=ACCENT, spaceBefore=10, spaceAfter=4,
                             keepWithNext=1),
        "q": ParagraphStyle("q", fontName=fb, fontSize=10, leading=13.5, spaceBefore=7, spaceAfter=3),
        "opt": ParagraphStyle("opt", fontName=f, fontSize=9.5, leading=13, leftIndent=30, firstLineIndent=-18),
        "body": ParagraphStyle("body", fontName=f, fontSize=9.5, leading=13.5),
        "why": ParagraphStyle("why", fontName=f, fontSize=8.5, leading=11.5, textColor=MUTED, leftIndent=30),
        "small": ParagraphStyle("small", fontName=f, fontSize=8, leading=10.5, textColor=MUTED),
    }
    W = A4[0] - 3.6 * cm
    shown = [v for v in views if v["questions"]]
    allq = [q for v in shown for q in v["questions"]]
    num = {q["qid"]: i for i, q in enumerate(allq, 1)}
    total = sum(q["points"] for q in allq)

    def fmt(q: dict[str, Any]) -> Format:
        return formats.get(q["format"]) or Format(q["format"], q["format"], "typed", "")

    def head(q: dict[str, Any], extra: str = "") -> Paragraph:
        alt = " <font color='#8a5a00'>◆ past exam</font>" if q["exam_ref"] else ""
        text = cloze_text(q) if fmt(q).behaviour == "cloze" else e(q["question"])
        return Paragraph(f"{num[q['qid']]}. {text} <font color='#5b6670' size='8'>"
                         f"({e(fmt(q).tag)}, {q['points']} pts)</font>{alt}{extra}", st["q"])

    def lines(n: int) -> Table:
        t = Table([[""]] * n, colWidths=[W - 18], rowHeights=[0.75 * cm] * n)
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE)]))
        t.hAlign = "RIGHT"
        return t

    names = sorted({fmt(q).behaviour for q in allq})
    parts = {"typed": "<b>open questions</b> (answer in your own words)",
             "single": "<b>SC</b> (exactly one answer ○)", "multi": "<b>MC</b> (several answers □; every wrong tick −1 point)",
             "order": "<b>ordering</b> (write 1, 2, 3 … in order)", "cloze": "<b>cloze</b> (fill the gaps)"}
    order = ["typed", "single", "multi", "order", "cloze"]
    intro = ", ".join(parts[b] for b in order if b in names)
    if has_exams is None:
        has_exams = any(q["exam_ref"] for q in allq)
    star = " ◆ = asked in past exams." if has_exams else ""
    story: list[Any] = [
        Paragraph(f"{e(heading)}: {e(title)}", st["h1"]),
        Paragraph(f"{len(allq)} questions · {total} points · {len(shown)} topics · source: {e(source)}", st["small"]),
        Spacer(1, 6),
        Paragraph(f"Built like the exam: {intro}.{star} Answers at the end.", st["body"]),
        Spacer(1, 4)]
    for v in shown:
        for k, q in enumerate(v["questions"]):
            b = fmt(q).behaviour
            block: list[Any] = ([] if k else [Paragraph(e(v["title"]), st["h2"])]) + [head(q)]
            if q.get("figure") and v.get("png"):
                block += [_image(v["png"], W * 0.6), Spacer(1, 4)]
            if fmt(q).render_front_pdf:
                block += fmt(q).render_front_pdf(q, W)
            if b in ("single", "multi"):
                box = "○" if b == "single" else "□"
                block += [Paragraph(f"{box}&nbsp;&nbsp;<b>{L}</b>&nbsp;&nbsp;{e(o['text'])}", st["opt"])
                          for L, o in zip(LETTERS, q["shuffled"])]
            elif b == "order":
                block += [Paragraph(f"___&nbsp;&nbsp;{e(t)}", st["opt"]) for t in q["order_shown"]]
            elif b == "cloze":
                block += [Paragraph(f"({i})&nbsp;____________________", st["opt"]) for i in range(1, len(q["blanks"]) + 1)]
            else:
                block.append(lines(min(10, 2 + 2 * q["points"])))
            story.append(KeepTogether(block))

    if not allq and extra:                          # only the course's pages (e.g. labelling figures)
        story = [Paragraph(f"{e(heading)}: {e(title)}", st["h1"]), Spacer(1, 6)]
    else:
        story += [PageBreak(), Paragraph("Answers", st["h1"])]
    for v in shown:
        for k, q in enumerate(v["questions"]):
            F = fmt(q)
            b = F.behaviour
            if b in ("single", "multi"):
                right = ", ".join(L for L, o in zip(LETTERS, q["shuffled"]) if o["correct"])
                block = [head(q, f" <font color='#2e8b57'>→ {right}</font>")]
                for L, o in zip(LETTERS, q["shuffled"]):
                    mark = "<font color='#2e8b57'>✓</font>" if o["correct"] else "<font color='#c0392b'>✗</font>"
                    block += [Paragraph(f"{mark}&nbsp;&nbsp;<b>{L}</b>&nbsp;&nbsp;{e(o['text'])}", st["opt"]),
                              Paragraph(e(o["why"]), st["why"])]
            elif b == "order":
                pos = {t: i for i, t in enumerate(q["order_items"], 1)}
                block = [head(q)] + [Paragraph(f"<font color='#2e8b57'><b>{pos[t]}</b></font>&nbsp;&nbsp;{e(t)}", st["opt"])
                                     for t in q["order_shown"]]
                block.append(Paragraph(e(q["answer"]), st["why"]))
            elif b == "cloze":
                block = [head(q)] + [Paragraph(e(blank_line(i, x)), st["opt"]) for i, x in enumerate(q["blanks"], 1)]
                block.append(Paragraph(e(q["answer"]), st["why"]))
            else:
                block = [head(q), Paragraph(e(q["answer"]), st["opt"])]
                if "labels" in F.uses:
                    block += [Paragraph(f"• <b>{e(x['label'])}</b>: {e(x['explanation'])}", st["why"]) for x in q["labels"]]
                block += [Paragraph(f"• {e(g)}", st["why"]) for g in q["grading"]]
            if F.render_pdf:
                block += [Paragraph(e(x), st["why"]) for x in F.render_pdf(q)]
            if F.show_page and v.get("png"):
                block += [Spacer(1, 3), _image(v["png"], W * 0.45)]
            t = Table([[Paragraph(e(q["explanation"]), st["body"])]], colWidths=[W - 30])
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BOX), ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 4),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
            t.hAlign = "RIGHT"
            block += [Spacer(1, 3), t]
            src = v.get("source_line") or v.get("ref") or f"{word} {v['page']}"
            if q["exam_ref"]:
                block.append(Paragraph(f"Past exam: “{e(q['exam_ref'])}” · {e(src)}", st["why"]))
            else:
                block.append(Paragraph(e(src), st["why"]))
            story.append(KeepTogether(([] if k else [Paragraph(e(v["title"]), st["h2"])]) + block))

    if flow:
        story += ([PageBreak()] if allq else []) + flow
    footer = pdf_footer(f)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.6 * cm,
                            bottomMargin=1.8 * cm, title=f"{heading}: {title}")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    if pdfs:
        _concat(path, [path, *pdfs])


def _concat(path: Path, pdfs: list[Path]) -> None:
    """Write the pages of `pdfs` (in order; `path` itself may be the first) into `path`."""
    import pymupdf
    doc = pymupdf.open()
    for pdf in pdfs:
        with pymupdf.open(pdf) as src:
            doc.insert_pdf(src)
    tmp = Path(path).with_suffix(".tmp.pdf")
    doc.save(tmp)
    doc.close()
    tmp.replace(path)
