"""
pdfpages - PDF pages as units (any workflow whose unit is one PDF page: summaries, extraction, translation ...).

    from pdfpages import find_pdf, load_pdf_units, page_blocks

    units = load_pdf_units(find_pdf(job / "input"), job / "cache" / "pages")
    ...
    def user(p, u, ctx): return page_blocks(u, f"Page {u.data['page']} - summarize this page:")

Each unit: id "p01".."pNN" (page number), label "<label> N: <title>" (label "Page" by default), data = {page, text, title, png,
n_images, n_drawings}. The page is rendered once to a PNG in the cache folder (reproducible from the PDF),
so the model sees figures, charts and photos, not only the extracted text. Needs `pymupdf`.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from unitpipe import Unit


def find_pdf(input_dir: Path) -> Path:
    pdfs = sorted(Path(input_dir).glob("*.pdf"))
    if len(pdfs) != 1:
        raise SystemExit(f"expected exactly one PDF in {input_dir}, found {len(pdfs)}")
    return pdfs[0]


def page_title(page: Any) -> str:
    """Text in the largest font on the page (slide exports often put captions first in text order)."""
    lines: list[tuple[float, float, str]] = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            t = "".join(s["text"] for s in ln["spans"]).strip()
            if len(t) >= 3:
                lines.append((max(s["size"] for s in ln["spans"]), ln["bbox"][1], t))
    if not lines:
        return "(no text)"
    top = max(sz for sz, _, _ in lines)
    return " ".join(t for sz, _, t in sorted((x for x in lines if x[0] >= top - 0.5), key=lambda x: x[1]))[:80]


def load_pdf_units(pdf: Path, cache_dir: Path, dpi: int = 150, label: str = "Page") -> list[Unit]:
    import pymupdf
    doc = pymupdf.open(pdf)
    cache_dir.mkdir(parents=True, exist_ok=True)
    units = []
    for i, page in enumerate(doc, 1):
        uid = f"p{i:02d}" if len(doc) < 100 else f"p{i:03d}"
        png = cache_dir / f"{uid}.png"
        if not png.exists():
            page.get_pixmap(dpi=dpi).save(png)
        title = page_title(page)
        units.append(Unit(id=uid, label=f"{label} {i}: {title}", data={
            "page": i, "text": page.get_text("text").strip(), "title": title, "png": str(png),
            "n_images": len(page.get_images()), "n_drawings": len(page.get_drawings())}))
    return units


MAX_IMAGE_BYTES = 3_600_000     # the API takes 5 MB per image, counted on the base64 text (4/3 of the file)


def image_source(png: Path | str) -> dict[str, Any]:
    """The `source` of an image block for a page PNG. A PNG too large for the API (photo-heavy slides at 150 dpi reach
    5 MB) is sent as JPEG, halved in size until it fits; the cached PNG stays as it is."""
    raw, media = Path(png).read_bytes(), "image/png"
    if len(raw) > MAX_IMAGE_BYTES:
        import pymupdf
        pix = pymupdf.Pixmap(str(png))
        if pix.alpha:
            pix = pymupdf.Pixmap(pix, 0)
        raw, media = pix.tobytes("jpeg", jpg_quality=90), "image/jpeg"
        while len(raw) > MAX_IMAGE_BYTES:
            pix.shrink(1)
            raw = pix.tobytes("jpeg", jpg_quality=90)
    return {"type": "base64", "media_type": media, "data": base64.standard_b64encode(raw).decode()}


def page_blocks(u: Unit, heading: str, text_label: str = "Extracted text") -> list[dict[str, Any]]:
    """Content blocks for a user message: heading, the page image, the extracted text."""
    return [
        {"type": "text", "text": heading},
        {"type": "image", "source": image_source(u.data["png"])},
        {"type": "text", "text": f"{text_label} (page {u.data['page']}, may contain layout errors):\n"
                                 f"{u.data['text'] or '(no text)'}"},
    ]


def neighbour_text(ids: list[str], units: dict[str, Unit], uid: str, chars: int = 600) -> str:
    """Short text of the previous and next page, for orientation."""
    i = ids.index(uid)
    parts = []
    for j, name in ((i - 1, "previous"), (i + 1, "next")):
        if 0 <= j < len(ids):
            n = units[ids[j]]
            parts.append(f"Text of the {name} page ({n.id}): {' '.join(n.data['text'].split())[:chars] or '(no text)'}")
    return "\n".join(parts)
