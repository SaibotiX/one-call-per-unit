"""Compare an Anki export with the built decks: is every job's current deck in your Anki?

    python tasks/ExamPrep/examprep/anki_check.py /path/to/ExamPrep.apkg [--root tasks/ExamPrep]

Export the parent deck from Anki (any format, with or without scheduling), then run this. Notes are matched by guid
(= the job's question id, examprep README "Lecture job"), so the check survives renamed or moved decks. Per job deck
(`<Course>/jobs/**/output/*.apkg`) it prints: notes, missing in the export, content differs (export holds an older
build: import the job or course deck again, the same guids update in place and keep the review history), and the
export deck(s) holding them. Then: jobs filed under another parent deck than the rest of their course, and export
notes that no built deck has any more (old questions; Anki keeps them on import, delete them by hand).
Reads only; standalone (no examprep import), so it runs from any folder.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import zstandard


def read_apkg(path: Path) -> dict[str, tuple[str, str]]:
    """guid -> (deck name, fields) for both formats: Anki 2.1.50+ export (zstd anki21b) and genanki/legacy (anki2)."""
    z = zipfile.ZipFile(path)
    names = z.namelist()
    if "collection.anki21b" in names:
        raw = zstandard.ZstdDecompressor().decompressobj().decompress(z.read("collection.anki21b"))
    else:
        raw = z.read("collection.anki21" if "collection.anki21" in names else "collection.anki2")
    fd, tmp = tempfile.mkstemp(suffix=".db")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        con = sqlite3.connect(tmp)
        tables = {r[0] for r in con.execute("select name from sqlite_master")}
        if "decks" in tables:
            decks = {i: n.replace("\x1f", "::") for i, n in con.execute("select id, name from decks")}
        else:
            decks = {int(k): v["name"] for k, v in json.loads(con.execute("select decks from col").fetchone()[0]).items()}
        notes = dict((nid, (guid, flds)) for nid, guid, flds in con.execute("select id, guid, flds from notes"))
        out = {}
        for nid, did in con.execute("select nid, did from cards"):
            guid, flds = notes[nid]
            out[guid] = (decks[did], flds)
        con.close()
        return out
    finally:
        os.unlink(tmp)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("export", type=Path, help="the .apkg exported from Anki")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                    help="folder searched for <Course>/jobs/**/output/*.apkg (default: tasks/ExamPrep)")
    a = ap.parse_args()

    export = read_apkg(a.export)
    by_deck = collections.Counter(d for d, _ in export.values())
    print(f"{a.export}: {len(export)} notes in {len(by_deck)} decks")
    for d in sorted(by_deck):
        print(f"  {by_deck[d]:5d}  {d}")

    known: set[str] = set()                                # guids of every built deck (job and course decks)
    for p in a.root.glob("**/output/*.apkg"):
        if "/_" not in p.relative_to(a.root).as_posix():
            known |= read_apkg(p).keys()

    print("\nJob decks:")
    parents: dict[str, dict[str, str]] = collections.defaultdict(dict)   # course -> job -> export parent deck
    problems = 0
    for p in sorted(a.root.glob("**/jobs/**/output/*.apkg")):
        rel = p.relative_to(a.root).as_posix()
        if "/_" in rel:
            continue
        job = read_apkg(p)
        missing = [g for g in job if g not in export]
        differs = [g for g in job if g in export and export[g][1] != job[g][1]]
        where = collections.Counter(export[g][0] for g in job if g in export)
        ok = not missing and not differs
        problems += not ok
        print(f"  {'ok ' if ok else '!! '} {rel}\n       notes {len(job)}, missing {len(missing)}, "
              f"differs {len(differs)}, in {', '.join(where) or '-'}")
        if where:
            course, jobname = rel.split("/jobs/")[0], rel.split("/jobs/")[1].split("/output/")[0]
            parents[course][jobname] = where.most_common(1)[0][0].rsplit("::", 1)[0]

    print("\nFiled under another parent deck than the rest of the course:")
    misfiled = 0
    for course, jobs in sorted(parents.items()):
        main_parent = collections.Counter(jobs.values()).most_common(1)[0][0]
        for jobname, parent in sorted(jobs.items()):
            if parent != main_parent:
                misfiled += 1
                print(f"  {course} {jobname}: in {parent}, course mostly in {main_parent}")
    if not misfiled:
        print("  none")

    stale = collections.Counter(d for g, (d, _) in export.items() if g not in known)
    print("\nExport notes in no built deck (old questions):")
    for d, n in sorted(stale.items()):
        print(f"  {n:5d}  {d}")
    if not stale:
        print("  none")
    print(f"\n{problems} job deck(s) not up to date, {misfiled} misfiled, {sum(stale.values())} old notes")


if __name__ == "__main__":
    main()
