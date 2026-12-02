"""Minimal EPUB 3 writer (with an EPUB 2 toc.ncx for older readers), standard library only.

    write_epub(path, title, lang, chapters=[(chapter title, xhtml body fragment), ...], css="...")

Body fragments must be well-formed XHTML (escape text with html.escape). The book id is derived from the title, so
rebuilding the same book gives the same id (KOReader keeps its reading position and settings).
"""

from __future__ import annotations

import html
import uuid
import zipfile
from datetime import date
from pathlib import Path


def write_epub(path: Path, title: str, lang: str, chapters: list[tuple[str, str]], css: str = "") -> None:
    t, book_id = html.escape(title), f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'ankistardict:' + title)}"
    files = [(f"c{i:02d}.xhtml", ct, body) for i, (ct, body) in enumerate(chapters, 1)]
    page = ("<?xml version='1.0' encoding='utf-8'?>\n<!DOCTYPE html>\n<html xmlns='http://www.w3.org/1999/xhtml' "
            "xmlns:epub='http://www.idpf.org/2007/ops' xml:lang='{lang}' lang='{lang}'><head><meta charset='utf-8'/>"
            "<title>{title}</title><link rel='stylesheet' href='style.css'/></head><body>{body}</body></html>")
    opf = (f"<?xml version='1.0' encoding='utf-8'?>\n<package xmlns='http://www.idpf.org/2007/opf' version='3.0' "
           f"unique-identifier='id' xml:lang='{lang}'><metadata xmlns:dc='http://purl.org/dc/elements/1.1/'>"
           f"<dc:identifier id='id'>{book_id}</dc:identifier><dc:title>{t}</dc:title><dc:language>{lang}</dc:language>"
           f"<meta property='dcterms:modified'>{date.today().isoformat()}T00:00:00Z</meta></metadata><manifest>"
           "<item id='nav' href='nav.xhtml' media-type='application/xhtml+xml' properties='nav'/>"
           "<item id='ncx' href='toc.ncx' media-type='application/x-dtbncx+xml'/>"
           "<item id='css' href='style.css' media-type='text/css'/>"
           + "".join(f"<item id='{f[:-6]}' href='{f}' media-type='application/xhtml+xml'/>" for f, _, _ in files)
           + "</manifest><spine toc='ncx'>" + "".join(f"<itemref idref='{f[:-6]}'/>" for f, _, _ in files)
           + "</spine></package>")
    nav = page.format(lang=lang, title=t, body="<nav epub:type='toc'><h1>Contents</h1><ol>" + "".join(
        f"<li><a href='{f}'>{html.escape(ct)}</a></li>" for f, ct, _ in files) + "</ol></nav>")
    ncx = (f"<?xml version='1.0' encoding='utf-8'?>\n<ncx xmlns='http://www.daisy.org/z3986/2005/ncx/' version='2005-1'>"
           f"<head><meta name='dtb:uid' content='{book_id}'/></head><docTitle><text>{t}</text></docTitle><navMap>"
           + "".join(f"<navPoint id='n{i}' playOrder='{i}'><navLabel><text>{html.escape(ct)}</text></navLabel>"
                     f"<content src='{f}'/></navPoint>" for i, (f, ct, _) in enumerate(files, 1))
           + "</navMap></ncx>")
    container = ("<?xml version='1.0'?>\n<container version='1.0' xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
                 "<rootfiles><rootfile full-path='OEBPS/content.opf' media-type='application/oebps-package+xml'/>"
                 "</rootfiles></container>")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)  # first, stored
        for name, text in [("META-INF/container.xml", container), ("OEBPS/content.opf", opf), ("OEBPS/nav.xhtml", nav),
                           ("OEBPS/toc.ncx", ncx), ("OEBPS/style.css", css)] + [
                (f"OEBPS/{f}", page.format(lang=lang, title=html.escape(ct), body=body)) for f, ct, body in files]:
            z.writestr(name, text, compress_type=zipfile.ZIP_DEFLATED)
