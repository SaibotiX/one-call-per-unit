"""Read an Anki .apkg without Anki: only the current format (Anki 2.1.50+: zstd `collection.anki21b`, protobuf media map,
zstd media files). A legacy package (only `collection.anki2`/`.anki21`, note types as JSON in col.models) is refused with
a message, not misread. The collection is unpacked once into a cache folder and opened read-only.

    pkg = Apkg(job / "input" / "Deck.apkg", job / "cache" / "source")
    for n in pkg.notes("Basic"): n["Front"], n["_id"], n["_due"] ...
    pkg.media_bytes("picture.webp")
"""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import zstandard

ZSTD_MAGIC = bytes.fromhex("28b52ffd")


def _unzstd(raw: bytes) -> bytes:
    return zstandard.ZstdDecompressor().decompressobj().decompress(raw) if raw[:4] == ZSTD_MAGIC else raw


def _varint(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if not c & 0x80:
            return r, i


def _protobuf(b: bytes) -> list[tuple[int, Any]]:
    """Minimal protobuf reader: [(field number, int | bytes)]."""
    i, out = 0, []
    while i < len(b):
        key, i = _varint(b, i)
        f, t = key >> 3, key & 7
        if t == 0:
            v, i = _varint(b, i)
        elif t == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif t == 5:
            v, i = b[i:i + 4], i + 4
        elif t == 1:
            v, i = b[i:i + 8], i + 8
        else:
            raise ValueError(f"protobuf wire type {t} not supported")
        out.append((f, v))
    return out


class Apkg:
    def __init__(self, path: Path, cache: Path):
        self.path, self.cache = Path(path), Path(cache)
        self.zip = zipfile.ZipFile(self.path)
        st = self.path.stat()
        stamp = f"{self.path.name}|{st.st_size}|{int(st.st_mtime)}"
        db_path, map_path, stamp_path = self.cache / "collection.sqlite", self.cache / "media.json", self.cache / "stamp.txt"
        if not (db_path.exists() and map_path.exists() and stamp_path.exists() and stamp_path.read_text() == stamp):
            if "collection.anki21b" not in set(self.zip.namelist()):
                raise SystemExit(f"{self.path.name} is a legacy .apkg (no collection.anki21b), which this reader does not "
                                 "support: export the deck again from Anki 2.1.50 or newer without 'Support older Anki "
                                 "versions'")
            self.cache.mkdir(parents=True, exist_ok=True)
            db_path.write_bytes(_unzstd(self.zip.read("collection.anki21b")))
            media = {}                                             # MediaEntries { repeated MediaEntry entries = 1; }
            for idx, (_, entry) in enumerate(_protobuf(_unzstd(self.zip.read("media")))):
                e = dict(_protobuf(entry))
                media[e[1].decode("utf-8")] = str(e.get(255, idx))
            map_path.write_text(json.dumps(media, ensure_ascii=False), encoding="utf-8")
            stamp_path.write_text(stamp)
        self.media: dict[str, str] = json.loads(map_path.read_text(encoding="utf-8"))   # file name -> zip entry
        self.db = sqlite3.connect(db_path.resolve().as_uri() + "?immutable=1", uri=True)   # no -wal/-shm files in the cache
        self.db.create_collation("unicase", lambda a, b: (a.lower() > b.lower()) - (a.lower() < b.lower()))

    def notetypes(self) -> dict[str, int]:
        return {name: mid for mid, name in self.db.execute("select id, name from notetypes")}

    def field_names(self, mid: int) -> list[str]:
        return [n for (n,) in self.db.execute("select name from fields where ntid=? order by ord", (mid,))]

    def notes(self, notetype: str) -> list[dict[str, Any]]:
        """Notes of one note type as dicts: field name -> raw field html, plus _id, _guid, _tags, _due (lowest new
        position of the note's cards = source order), _deck (deck name of its first card)."""
        mid = self.notetypes()[notetype]
        names = self.field_names(mid)
        decks = {did: name.replace("\x1f", "::") for did, name in self.db.execute("select id, name from decks")}
        cards: dict[int, tuple[int, int]] = {}
        for nid, did, due in self.db.execute("select nid, did, due from cards order by ord"):
            cards[nid] = min(cards.get(nid, (due, did)), (due, did))
        out = []
        for nid, guid, flds, tags in self.db.execute("select id, guid, flds, tags from notes where mid=?", (mid,)):
            d: dict[str, Any] = dict(zip(names, flds.split("\x1f")))
            due, did = cards.get(nid, (0, 0))
            d.update(_id=nid, _guid=guid, _tags=tags.split(), _due=due, _deck=decks.get(did, ""))
            out.append(d)
        return sorted(out, key=lambda n: (n["_due"], n["_id"]))

    def has_media(self, name: str) -> bool:
        return name in self.media

    def media_bytes(self, name: str) -> bytes:
        return _unzstd(self.zip.read(self.media[name]))

    def extract_media(self, name: str, dest: Path) -> Path:
        """Write one media file to dest/name (once) and return the path."""
        out = Path(dest) / name
        if not out.exists():
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(self.media_bytes(name))
        return out
