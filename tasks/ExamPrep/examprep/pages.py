"""PDF pages of a job as units: one PDF -> ids p01..; several PDFs -> ids
<slug>-p01.. (slug from the file name, stable and unique per file). Plus page selectors for job.json settings."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .common import slug
from pdfpages import load_pdf_units, page_title  # noqa: F401  (core/, put on sys.path by common)
from unitpipe import Unit


def job_pdfs(job: Path) -> list[Path]:
    pdfs = sorted((job / "input").glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"no PDF in {job / 'input'} - put the lecture PDF(s) there")
    return pdfs


def _text_units(pdf: Path, cache_dir: Path, label: str) -> list[Unit]:
    """As pdfpages.load_pdf_units (same ids and data), without rendering the page images (png = where it would be)."""
    import pymupdf
    doc = pymupdf.open(pdf)
    units = []
    for i, page in enumerate(doc, 1):
        uid = f"p{i:02d}" if len(doc) < 100 else f"p{i:03d}"
        title = page_title(page)
        units.append(Unit(id=uid, label=f"{label} {i}: {title}", data={
            "page": i, "text": page.get_text("text").strip(), "title": title, "png": str(cache_dir / f"{uid}.png"),
            "n_images": len(page.get_images()), "n_drawings": len(page.get_drawings())}))
    return units


def _warn_renamed(job: Path) -> None:
    """Several PDFs give ids <slug>-p01..; results stored while the job had one PDF (ids p01..) would be orphaned."""
    old = set()
    for f in (job / "results").glob("*.jsonl"):
        old |= set(re.findall(r'"id": "(p\d+)"', f.read_text(encoding="utf-8")))
    if old:
        print(f"WARNING: {job.name} has several PDFs in input/, so its pages are now <slug>-p01 ..., but results/ holds "
              f"{len(old)} unit(s) stored under single-PDF ids (p01 ...): those results no longer belong to any page. "
              "Keep one PDF per job, or move the second PDF to a job of its own.")


def load_page_units(job: Path, word: str, render: bool = True) -> list[Unit]:
    """Every page of every PDF in input/ (rendered PNG 150 dpi in cache/pages/, text, title, image counts).
    render=False (job.json page_units false): text only, no page image is rendered.

    data: page (number within its PDF), doc (slug, "" for a single-PDF job), file, ref (human reference,
    "slide 12" or "Chapter2, page 1"), text, title, png, n_images, n_drawings."""
    load = load_pdf_units if render else _text_units
    pdfs = job_pdfs(job)
    if len(pdfs) == 1:
        units = load(pdfs[0], job / "cache" / "pages", label=word)
        for u in units:
            u.data.update(doc="", file=pdfs[0].name, ref=f"{word} {u.data['page']}")
        return units
    _warn_renamed(job)
    out: list[Unit] = []
    seen: dict[str, int] = {}
    for pdf in pdfs:
        s = slug(pdf.stem)
        seen[s] = seen.get(s, 0) + 1
        if seen[s] > 1:
            s = f"{s}-{seen[s]}"
        for u in load(pdf, job / "cache" / "pages" / s, label=word):
            ref = f"{pdf.stem}, {word} {u.data['page']}"
            out.append(Unit(id=f"{s}-{u.id}", label=f"{pdf.stem}: {u.label}",
                            data={**u.data, "doc": s, "file": pdf.name, "ref": ref}))
    return out


def page_png(job: Path, uid: str) -> Path | None:
    """The rendered page image of a page id of any job (for cross-job references), if it exists."""
    m = re.fullmatch(r"(?:(.+)-)?(p\d+)", uid)
    if not m:
        return None
    p = job / "cache" / "pages" / (m.group(1) or "") / f"{m.group(2)}.png"
    return p if p.exists() else None


_RANGE = re.compile(r"p?(\d+)(?:\s*-\s*p?(\d+))?")


def select_pages(spec: Any, units: list[Unit]) -> list[str]:
    """Unit ids named by a page selector (job.json: skip_pages, quiz_skip_pages, page_tags, chapters).

    A selector is a string or a list of strings; each string is a unit id ("p03", "chapter2-p01"), a range
    ("p03-p07", "3-7", "chapter2-p01-p02"), or a document slug ("chapter2" = every page of Chapter2.pdf).
    Ranges are per PDF: "p01-p03" means pages 1-3 of the single PDF; in a multi-PDF job prefix the slug."""
    items = [spec] if isinstance(spec, str) else list(spec or [])
    ids = [u.id for u in units]
    docs = {u.data.get("doc", "") for u in units}
    out: list[str] = []
    for item in items:
        item = str(item).strip()
        if item in ids:
            hit = [item]
        elif item in docs and item:
            hit = [u.id for u in units if u.data.get("doc") == item]
        else:
            doc, rest = "", item
            for d in sorted(docs, key=len, reverse=True):
                if d and item.startswith(d + "-"):
                    doc, rest = d, item[len(d) + 1:]
                    break
            m = _RANGE.fullmatch(rest)
            if not m or doc not in docs:
                raise SystemExit(f"page selector {item!r} matches no page (ids look like {ids[0]}..{ids[-1]})")
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            hit = [u.id for u in units if u.data.get("doc", "") == doc and a <= u.data["page"] <= b]
        out += [h for h in hit if h not in out]
    return out
