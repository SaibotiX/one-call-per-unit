"""Write (and read back) a StarDict 3.0.0 dictionary: .ifo, .idx, .dict, .syn, as KOReader reads it.

    write_stardict(out_dir, "Grammar_dictionary", "Grammar dictionary", articles, description="...")
    articles = [{"html": "<b>...</b>", "keys": ["ませんでした"], "syns": ["まえに"]}, ...]

One article = one stored text block in .dict; each key is an .idx entry pointing at it (several keys may share an
article, several articles may share a key: KOReader shows all of them). Synonyms (.syn) point at the first .idx
entry of their article. Sort order of .idx and .syn is StarDict's: ASCII-case-insensitive byte compare, then plain
byte compare. sametypesequence=h (HTML), so the .dict holds the raw HTML without type markers or terminators.
"""

from __future__ import annotations

import struct
from datetime import date
from pathlib import Path
from typing import Any


def _order(word: bytes) -> tuple[bytes, bytes]:
    return word.lower(), word              # ASCII-only case-insensitive compare, then plain byte compare, as StarDict sorts


def write_stardict(out_dir: Path, stem: str, bookname: str, articles: list[dict[str, Any]],
                   description: str = "") -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    data, spans = bytearray(), []
    for a in articles:
        b = a["html"].encode("utf-8")
        spans.append((len(data), len(b)))
        data += b
    idx = sorted(((k.encode("utf-8"), i) for i, a in enumerate(articles) for k in dict.fromkeys(a["keys"])),
                 key=lambda e: (_order(e[0]), e[1]))
    first: dict[int, int] = {}
    for pos, (_, art) in enumerate(idx):
        first.setdefault(art, pos)
    syn = sorted({(s.encode("utf-8"), first[i]) for i, a in enumerate(articles) if i in first
                  for s in a.get("syns", []) if s not in a["keys"]}, key=lambda e: (_order(e[0]), e[1]))
    idx_bytes = b"".join(w + b"\0" + struct.pack(">II", *spans[art]) for w, art in idx)
    syn_bytes = b"".join(w + b"\0" + struct.pack(">I", pos) for w, pos in syn)
    for w, _ in idx + syn:
        if len(w) >= 256 or b"\0" in w:
            raise ValueError(f"StarDict word too long or contains NUL: {w!r}")
    (out_dir / f"{stem}.dict").write_bytes(bytes(data))
    (out_dir / f"{stem}.idx").write_bytes(idx_bytes)
    syn_path = out_dir / f"{stem}.syn"
    if syn:
        syn_path.write_bytes(syn_bytes)
    elif syn_path.exists():
        syn_path.unlink()
    ifo = ["StarDict's dict ifo file", "version=3.0.0", f"bookname={bookname}", f"wordcount={len(idx)}"]
    if syn:
        ifo.append(f"synwordcount={len(syn)}")
    ifo += [f"idxfilesize={len(idx_bytes)}", "sametypesequence=h", f"date={date.today().isoformat()}"]
    if description:
        ifo.append("description=" + " ".join(description.split()))
    (out_dir / f"{stem}.ifo").write_text("\n".join(ifo) + "\n", encoding="utf-8")
    return {"articles": len(articles), "words": len(idx), "synonyms": len(syn)}


def read_stardict(out_dir: Path, stem: str) -> dict[str, list[str]]:
    """{word or synonym: [article html, ...]}, read back from the files; for checking the build."""
    ifo = dict(line.split("=", 1) for line in (out_dir / f"{stem}.ifo").read_text(encoding="utf-8").splitlines()[1:])
    data = (out_dir / f"{stem}.dict").read_bytes()
    raw = (out_dir / f"{stem}.idx").read_bytes()
    assert len(raw) == int(ifo["idxfilesize"]), "idxfilesize mismatch"
    entries, i = [], 0
    while i < len(raw):
        j = raw.index(b"\0", i)
        off, size = struct.unpack(">II", raw[j + 1:j + 9])
        entries.append((raw[i:j].decode("utf-8"), data[off:off + size].decode("utf-8")))
        i = j + 9
    assert len(entries) == int(ifo["wordcount"]), "wordcount mismatch"
    keys = [(_order(w.encode("utf-8"))) for w, _ in entries]
    assert keys == sorted(keys), ".idx not in StarDict order"
    out: dict[str, list[str]] = {}
    for w, html in entries:
        out.setdefault(w, []).append(html)
    syn_path = out_dir / f"{stem}.syn"
    if syn_path.exists():
        raw, i, n = syn_path.read_bytes(), 0, 0
        while i < len(raw):
            j = raw.index(b"\0", i)
            (pos,) = struct.unpack(">I", raw[j + 1:j + 5])
            out.setdefault(raw[i:j].decode("utf-8"), []).append(entries[pos][1])
            i, n = j + 5, n + 1
        assert n == int(ifo.get("synwordcount", 0)), "synwordcount mismatch"
    return out
