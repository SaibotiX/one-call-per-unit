"""Shared helpers for examprep: paths (puts core/ on sys.path), text loading, small utilities."""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

PKG = Path(__file__).resolve().parent                      # tasks/ExamPrep/examprep
COLLECTION = PKG.parent                                    # tasks/ExamPrep
ROOT = next(p for p in PKG.parents if (p / "core" / "unitpipe.py").exists())
if str(ROOT / "core") not in sys.path:
    sys.path.insert(0, str(ROOT / "core"))

FONT_DIR = Path(os.environ.get("EXAMPREP_FONT_DIR", "/usr/share/fonts/truetype/dejavu"))   # DejaVuSans*.ttf
LETTERS = "ABCDEFGH"


def obj(props: dict[str, Any]) -> dict[str, Any]:
    """JSON-schema object with every property required (structured output)."""
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}


def norm(s: str) -> str:
    """Lower-case words only (for verbatim checks that tolerate punctuation and spacing)."""
    return re.sub(r"[^\w]+", " ", str(s).lower()).strip()


def safe(s: str) -> str:
    """File-name-safe version of a title."""
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in s).strip("_")


def slug(s: str, n: int = 40) -> str:
    """Stable ascii id part from a file name: 'Chapter 2.pdf' -> 'chapter-2' (accented letters folded to ascii)."""
    s = unicodedata.normalize("NFKD", s.casefold()).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:n].strip("-") or "doc"


def read_text(path: Path) -> str:
    """Text of a PDF / TXT / MD file, or of every such file in a folder (sorted)."""
    path = Path(path)
    if path.is_dir():
        return "\n".join(t for f in sorted(path.iterdir()) if (t := read_text(f))).strip()
    if path.suffix.lower() == ".pdf":
        import pymupdf
        return "".join(pg.get_text() for pg in pymupdf.open(path)).strip()
    if path.suffix.lower() in (".txt", ".md"):
        return path.read_text(encoding="utf-8").strip()
    return ""


def paths_of(value: Any, base: Path) -> list[Path]:
    """A config value that names one path or a list of paths (relative to `base`)."""
    if not value:
        return []
    return [base / v for v in ([value] if isinstance(value, str) else value)]


def short(v: Any) -> Any:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def e(s: Any) -> str:
    """XML-escaped text for reportlab paragraphs."""
    from xml.sax.saxutils import escape
    return escape(str(s or ""))


def pdf_footer(font: str) -> Any:
    """reportlab page callback: "Page N" bottom right (every examprep PDF)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm

    def footer(c: Any, d: Any) -> None:
        c.saveState()
        c.setFont(font, 7.5)
        c.setFillColor(colors.HexColor("#5b6670"))
        c.drawRightString(A4[0] - 1.8 * cm, 1.1 * cm, f"Page {d.page}")
        c.restoreState()
    return footer


def pdf_image(png: str, width: float, max_height: float | None = None) -> Any:
    """reportlab Image of a page PNG in its real aspect ratio, `width` wide, scaled down to `max_height` if given."""
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image
    src = pdf_image_source(png)
    iw, ih = ImageReader(src).getSize()
    w, h = width, width * ih / iw
    if max_height and h > max_height:
        w, h = w * max_height / h, max_height
    if not isinstance(src, str):
        src.seek(0)
    img = Image(src, width=w, height=h)
    img.hAlign = "LEFT"
    return img


PDF_IMAGE_BYTES = 300_000     # a larger PNG goes into the PDF as JPEG
PDF_IMAGE_WIDTH = 1600        # pixels; wider images are halved until they fit (A4 text width at ~240 dpi)


def pdf_image_source(png: str) -> Any:
    """What reportlab embeds for an image file: the file itself, or for a large PNG (photos, scans) a JPEG of it in
    memory. reportlab stores a PNG as raw pixels, so a photo-heavy lecture makes a Summary.pdf of hundreds of MB (and
    `print` joins every job's PDF); as JPEG the same file is a few MB. Small PNGs (text slides) stay lossless."""
    path = Path(png)
    if path.suffix.lower() != ".png" or path.stat().st_size <= PDF_IMAGE_BYTES:
        return str(png)
    import io
    import pymupdf
    pix = pymupdf.Pixmap(str(path))
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace is not None and pix.colorspace.n > 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    while pix.width > PDF_IMAGE_WIDTH:
        pix.shrink(1)
    return io.BytesIO(pix.tobytes("jpeg", jpg_quality=85))


def fonts() -> tuple[str, str]:
    """DejaVu Sans from FONT_DIR (accented letters, arrows, ticks) registered in reportlab; reportlab's default font
    as fallback (fewer characters)."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    try:
        pdfmetrics.registerFont(TTFont("DV", str(FONT_DIR / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DVB", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFontFamily("DV", normal="DV", bold="DVB", italic="DV", boldItalic="DVB")
        return "DV", "DVB"
    except Exception:  # noqa: BLE001
        from reportlab import rl_config
        from reportlab.lib.fonts import tt2ps
        base = rl_config.canvas_basefontname
        return base, tt2ps(base, 1, 0)
