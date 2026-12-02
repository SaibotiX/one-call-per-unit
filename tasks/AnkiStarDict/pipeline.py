#!/usr/bin/env python3
"""
AnkiStarDict - Japanese grammar or keigo Anki deck -> StarDict dictionary for KOReader, one Claude call per ambiguous
note.

Kinds:   job.json "kind": "grammar" (default) or "keigo"; job.json names the note type and its fields
Units:   the notes of one note type in input/<deck>.apkg; id = the note's ID field, else its guid
Keys:    grammar: a note whose Title holds exactly one 「…」 of plain Japanese is "clean": the text inside is the key
         (code only). Every other note (no 「」, several, or 〜 ・ () → X/Y ？ inside) goes to the round `keys`.
         keigo: the Keigo field, furigana removed, is the key (every note clean; no round `keys`).
Rounds:  keys (Opus, grammar only): the search keys of one ambiguous note
         variants (Opus): fixed forms a reader meets in text that KOReader cannot trace back to a key (every entry)
         mark (Opus): the grammar form in an example sentence that the deck left without bold (test book only)
Output:  jobs/<Job>/output/<stem>/ (.ifo .idx .dict .syn), <stem>.zip, <stem>_Test.epub, entries.tsv,
         changelog.md

  python pipeline.py --job Grammar --new-job          (then put the .apkg into jobs/Grammar/input/)
  python pipeline.py --job Grammar --dry-run run keys
  python pipeline.py --job Grammar --limit 3 run keys
  python pipeline.py --job Grammar all
  python pipeline.py --job Grammar status | build
  python pipeline.py --job Keigo all                  (job.json: "kind": "keigo")
"""

from __future__ import annotations

import html
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = next(p for p in HERE.parents if (p / "core" / "unitpipe.py").exists())
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(HERE / "tools"))
from unitpipe import OPUS, Project, Round, Unit, load_job_config, pick_job, write_changelog  # noqa: E402
from apkg_read import Apkg  # noqa: E402
from epub import write_epub  # noqa: E402
from stardict import read_stardict, write_stardict  # noqa: E402

JOB, ARGV = pick_job(HERE)
CFG = load_job_config(JOB, {})
KIND = CFG.get("kind", "grammar")
CFG.setdefault("bookname", "Keigo dictionary" if KIND == "keigo" else "Grammar dictionary")
CFG.setdefault("stem", CFG["bookname"].replace(" ", "_"))
# job.json names the deck's note type and which of its fields hold what (id and sentences are optional; sentences feed
# the test book only)
NEEDED = ("key", "meaning", "plain", "who", "kind", "note") if KIND == "keigo" else ("title", "meaning", "pattern")
if not CFG.get("notetype") or any(k not in (CFG.get("fields") or {}) for k in NEEDED):
    raise SystemExit(f"{JOB / 'job.json'}: set \"kind\" (grammar or keigo), \"notetype\" and \"fields\" with the keys "
                     f"{', '.join(NEEDED)} (optional: id, sentence, sentence_en), each naming a field of the note type; "
                     "see CLAUDE.md here")
INPUT = JOB / "input"
F = CFG["fields"]

# ---------------------------------------------------------------------------
# Text helpers: furigana is removed everywhere (it would break exact-match lookup); its reading feeds the kana synonyms
# ---------------------------------------------------------------------------
RUBY = re.compile(r"<ruby>(.*?)<rt>(.*?)</rt>(?:<rp>.*?</rp>)*</ruby>", re.S)
KANA = r"ぁ-ゖゝゞァ-ヺーヽヾ"
JP_KEY = re.compile(rf"^[{KANA}一-鿿々]+$")      # kana, kanji, 々 - nothing else
KANA_ONLY = re.compile(rf"^[{KANA}]+$")
KANJI = re.compile(r"[一-鿿々]")
BRACKET = re.compile(r"「([^」]*)」")
ANKI_FURIGANA = re.compile(r" ?([^ >\[\]]+?)\[([^\]]*)\]")     # Anki's own kanji filter: 休[やす]み -> 休み


def hira(s: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def reading_fits(key: str, reading: str) -> bool:
    """The kana of the key appear in the reading, in order, with something for every run of kanji."""
    return bool(re.fullmatch(re.sub(r"[一-鿿々]+", ".+", hira(key)), hira(reading)))


def no_ruby(s: str) -> str:
    s = re.sub(r"<rp>.*?</rp>", "", s, flags=re.S)
    return re.sub(r"<rt>.*?</rt>", "", s, flags=re.S).replace("<ruby>", "").replace("</ruby>", "")


def as_reading(s: str) -> str:
    return RUBY.sub(lambda m: m.group(2), s)


def plain(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ").strip()


def clean_key(title_html: str) -> tuple[str, str] | None:
    """(key, kana reading) when the Title holds exactly one 「…」 of plain Japanese, else None."""
    keys, reads = BRACKET.findall(plain(no_ruby(title_html))), BRACKET.findall(plain(as_reading(title_html)))
    if len(keys) == 1 and JP_KEY.match(keys[0]) and len(reads) == 1:
        return keys[0], reads[0]
    return None


# ---------------------------------------------------------------------------
# 1. Units
# ---------------------------------------------------------------------------
def find_apkg() -> Path:
    found = sorted(INPUT.glob("*.apkg"))
    if len(found) != 1:
        raise SystemExit(f"expected exactly one .apkg in {INPUT}, found {[p.name for p in found]}")
    return found[0]


def no_furi(s: str) -> str:
    """Both furigana formats removed: <ruby> and Anki's 漢字[よみ] (the space before it is Anki's separator)."""
    return ANKI_FURIGANA.sub(r"\1", no_ruby(s))


def furi_reading(s: str) -> str:
    return ANKI_FURIGANA.sub(r"\2", as_reading(s))


def furi_shown(s: str) -> str:
    """Field as the model sees it: furigana as 漢字(よみ), <b> as **, else plain text."""
    s = ANKI_FURIGANA.sub(r"\1(\2)", RUBY.sub(lambda m: f"{m.group(1)}({m.group(2)})", s))
    return plain(re.sub(r"</?b>", "**", s))


def keigo_unit(n: dict[str, str]) -> Unit:
    d = {k: n.get(F.get(k, ""), "") for k in ("key", "meaning", "plain", "who", "kind", "note", "sentence", "sentence_en")}
    key = plain(no_furi(d["key"])).replace(" ", "")
    reading = plain(furi_reading(d["key"])).replace(" ", "")
    d["clean"] = (key, reading) if JP_KEY.match(key) and KANA_ONLY.match(reading) else None
    return Unit(id=n.get(F.get("id", ""), "").strip() or n["_guid"], data=d, label=key[:60])


def load_units() -> list[Unit]:
    units = []
    for n in Apkg(find_apkg(), JOB / "cache" / "source").notes(CFG["notetype"]):
        if KIND == "keigo":
            units.append(keigo_unit(n))
            continue
        uid = n.get(F.get("id", ""), "").strip() or n["_guid"]
        d = {k: n[F[k]] for k in ("title", "meaning", "pattern")}
        d.update(sentence=n.get(F.get("sentence", ""), ""), sentence_en=n.get(F.get("sentence_en", ""), ""))
        d["clean"] = clean_key(d["title"])
        units.append(Unit(id=uid, data=d, label=plain(no_ruby(d["title"]))[:60]))
    return units


# ---------------------------------------------------------------------------
# 2. Prompt
# ---------------------------------------------------------------------------
PRIMER = """You are a Japanese teacher and lexicographer. A grammar deck (Anki, for English-speaking learners) is being
turned into a StarDict dictionary for the e-reader KOReader. While reading a Japanese book, the user selects a word or
a few characters and KOReader looks them up by exact match on the dictionary's headwords (search keys). Each note
becomes one dictionary entry that shows its Title, Meaning and Pattern unchanged; only its search keys are chosen.

A note has three fields, shown as plain text; furigana appears as 漢字(よみ):
- Title: the grammar point; usually 「the form」 followed by an English label.
- Meaning: what it means and when it is used.
- Pattern: how the form is built (V = verb, N = noun, A = adjective, 〜 or X/Y = slot for other words).

Most notes have one clean 「form」 in the Title, and that form is their key (「ませんでした」 did not, polite ->
ませんでした). You only see the notes where that simple rule does not work."""

TASK_KEYS = """Task: choose the search keys of ONE note.

A key is a string the user would actually select in a Japanese text to find this grammar point: the fixed part of the
form as it appears in running text. Rules:
- Japanese characters only: hiragana, katakana, kanji. No 〜, ・, /, (), →, +, ？, spaces, Latin letters, slots (X, Y, V, N).
- Written as in the deck's Title, without furigana (「前(まえ)に」 -> key 前に, reading まえに).
- Several forms in one Title -> one key each: 「だろう」/「でしょう」 -> だろう, でしょう.
- Optional part in () -> both: 「ながら(も)」 -> ながら, ながらも.
- Forms with slots -> the fixed parts a reader meets in the text: 「XやらYやら」 -> やら;
  「〜ようと〜まいと」 -> ようと, まいと; 「めったに〜ない」 -> めったに (ない alone is far too common to point here).
  Drop a fixed part that is a single very common kana (ない, が, は, て ...) unless the note is about exactly that particle
  or ending.
- A sound-change rule -> the ending as it appears in text: 「く」→「いて」 (te-form of く-verbs) -> いて;
  「む → んだ」 -> んだ; す → した -> した. Not the bare source kana (く, む).
- No 「」 in the Title -> take the Japanese form the Title names (かわいくない "not cute" -> かわいくない;
  自動詞(じどうし) intransitive verbs -> 自動詞). When the Title names a closed set of special words that the Pattern
  lists in full (special honorific verbs), each of those words is a key.
- No Japanese form that a reader would select (Adjective + noun: noun modification; a bare conjugation rule with no
  fixed ending) -> return no entries; that is a legal answer and the note is left out of the dictionary.
- Never invent forms that the note does not show; at most 8 keys.

Fields:
- entries: one per key. key = the key as above. reading = the key entirely in hiragana/katakana (the same string when
  the key has no kanji).
- reason: one line, why these keys (or why none)."""

SCHEMA_KEYS = {
    "type": "object",
    "properties": {
        "entries": {"type": "array", "items": {
            "type": "object",
            "properties": {"key": {"type": "string"}, "reading": {"type": "string"}},
            "required": ["key", "reading"], "additionalProperties": False}},
        "reason": {"type": "string"},
    },
    "required": ["entries", "reason"],
    "additionalProperties": False,
}


def shown(s: str) -> str:
    """Field as the model sees it: plain text, furigana as 漢字(よみ)."""
    return plain(RUBY.sub(lambda m: f"{m.group(1)}({m.group(2)})", s))


def user_keys(p: Project, u: Unit, ctx: dict[str, Any]) -> str:
    d = u.data
    return f"Note {u.id}\nTitle: {shown(d['title'])}\nMeaning: {shown(d['meaning'])}\nPattern: {shown(d['pattern'])}"


def note_text(p: Project, u: Unit) -> str:
    """Text whose kanji a key may use. grammar: Title, Meaning, Pattern. keigo: the note's own fields, the kanji of the
    whole deck and the common alternative spellings of keigo words (下さい 致す 頂く 御 宜しい)."""
    if KIND == "grammar":
        return plain(no_ruby(" ".join(u.data[k] for k in ("title", "meaning", "pattern"))))
    if "deck_kanji" not in p.__dict__:
        p.deck_kanji = "".join(sorted({c for v in p.units.values() for x in v.data.values() if isinstance(x, str)
                                       for c in KANJI.findall(no_furi(x))})) + "下致頂戴御宜"
    return plain(no_furi(" ".join(v for v in u.data.values() if isinstance(v, str)))) + p.deck_kanji


def check_keys(p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    problems, seen = [], set()
    text = note_text(p, u)
    if len(d["entries"]) > 8:
        problems.append(f"{len(d['entries'])} keys; at most 8")
    for e in d["entries"]:
        k, r = e["key"], e["reading"]
        if not JP_KEY.match(k):
            problems.append(f"key {k!r} contains characters other than hiragana, katakana, kanji")
        if not KANA_ONLY.match(r):
            problems.append(f"reading {r!r} of key {k!r} must be hiragana/katakana only")
        if JP_KEY.match(k) and not KANJI.search(k) and r != k:
            problems.append(f"key {k!r} has no kanji, so its reading must be the same string, not {r!r}")
        if JP_KEY.match(k) and KANJI.search(k) and KANA_ONLY.match(r) and not reading_fits(k, r):
            problems.append(f"reading {r!r} does not fit key {k!r}: it must be the whole key in kana, every kana of "
                            "the key kept in place")
        if bad := [c for c in KANJI.findall(k) if c not in text]:
            problems.append(f"key {k!r} uses kanji {''.join(bad)} that the note does not show")
        if k in seen:
            problems.append(f"key {k!r} given twice")
        seen.add(k)
    return problems


def base_pairs(p: Project, uid: str) -> list[tuple[str, str]] | None:
    """(key, reading) of a note before `variants`: the clean key, or the `keys` answer; None = not answered yet."""
    u = p.units[uid]
    if u.data["clean"]:
        return [tuple(u.data["clean"])]
    if KIND == "keigo":
        return []                                       # Keigo field not plain Japanese: left out (build lists it)
    r = p.result("keys", uid)
    return None if r is None else [(e["key"], e["reading"]) for e in r["entries"]]


TASK_VARIANTS = """Task: add the missing search keys of ONE dictionary entry.

The entry already has search keys. KOReader finds an entry when the selected text equals a key, and on a long-press it
selects the LONGEST text from the tapped character on that equals a key. It also undoes verb and adjective
conjugation itself (飲みました -> 飲む, 楽しかった -> 楽しい, あります -> ある), and kana readings of keys work.
So a form in running text is missed when it is a fixed variant of the grammar point that conjugation-undoing cannot
turn into one of the keys: polite/plain, negative, past or contracted shapes of the fixed part, a particle or copula
glued to it, its common alternative spelling.

Correct (added): 「だろう」/「でしょう」 probably, keys だろう, でしょう, sentence 明日は雨でしょうか ->
でしょうか, だろうか, でしょうね. い-adjective + 「です」, key です, sentence 楽しかったです ->
かったです, くないです, くなかったです. 「から」「まで」, keys から, まで -> nothing (から三時まで holds content words).
Incorrect: 書いた, 泳いで, 歩き出した, 楽しかった (verbs/adjectives that KOReader traces back itself, or content words of
the example sentence); 〜ません (slot marks); でし alone when the entry is about でしょう (too short to stand for it).

Rules:
- Japanese characters only (hiragana, katakana, kanji), no furigana, no content words from the example sentence: a
  key is the fixed grammar part, as in the entry's Title and Pattern.
- Only forms this entry teaches or shows (Title, Meaning, Pattern, the bold part of the sentence); never forms of a
  different grammar point.
- Not already a key or reading; at most 6. Most entries need nothing: an empty list is the normal answer.

Fields: add = the new keys, each with reading = the key entirely in hiragana/katakana (the same string when it has no
kanji); reason = one line."""

SCHEMA_VARIANTS = {
    "type": "object",
    "properties": {
        "add": SCHEMA_KEYS["properties"]["entries"],
        "reason": {"type": "string"},
    },
    "required": ["add", "reason"],
    "additionalProperties": False,
}


def user_variants(p: Project, u: Unit, ctx: dict[str, Any]) -> str:
    d, pairs = u.data, base_pairs(p, u.id) or []
    sent = re.sub(r"</?b>", lambda m: "**", ANKI_FURIGANA.sub(r"\1(\2)", no_ruby(d["sentence"])))
    return (user_keys(p, u, ctx) + f"\nExample sentence (bold = the grammar form): {plain(sent)}"
            f"\nEnglish: {plain(d['sentence_en'])}\nKeys now: " + ", ".join(f"{k} ({r})" if r != k else k for k, r in pairs))


def check_variants(p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    have = {x for pair in base_pairs(p, u.id) or [] for x in pair}
    problems = [x for x in check_keys(p, u, {"entries": d["add"]}, ctx) if "at most 8" not in x]  # kanji: see note_text
    if len(d["add"]) > 6:
        problems.append(f"{len(d['add'])} keys; at most 6")
    problems += [f"{e['key']!r} is already a key or reading of this entry" for e in d["add"] if e["key"] in have]
    if KIND == "keigo":
        other = {x: v for v, w in p.units.items() if v != u.id and w.data["clean"] for x in w.data["clean"]}
        problems += [f"{e['key']!r} is the key of another entry ({other[e['key']]}: {p.units[other[e['key']]].label}); "
                     "add only variants of this item" for e in d["add"] if e["key"] in other]
    return problems


# ---------------------------------------------------------------------------
# keigo deck (job.json "kind": "keigo"): every note is clean, only `variants` asks Claude
# ---------------------------------------------------------------------------
PRIMER_KEIGO = """You are a Japanese teacher and lexicographer. A keigo deck (Anki, for English-speaking learners) is
being turned into a StarDict dictionary for the e-reader KOReader. While reading a Japanese
book, the user selects a word or phrase and KOReader looks it up by exact match on the dictionary's headwords (search
keys). Each note becomes one dictionary entry that shows its keigo form, meaning, plain equivalent and who says it to
whom, unchanged; only its search keys are chosen.

A note has these fields, shown as plain text; furigana appears as 漢字(よみ):
- Keigo: the polite form, a word or a fixed phrase (おっしゃる, ご注文, お入りください). It is the entry's first
  key; its kana reading is a key too.
- Plain: the everyday equivalent. Meaning: in English. Kind: honorific, humble, polite (word) or phrase.
- Who: who says it to whom, and where. Note: a usage hint.
- An example sentence (the keigo form in **bold**) and its English."""

TASK_VARIANTS_KEIGO = """Task: add the missing search keys of ONE keigo entry.

KOReader finds an entry when the selected text equals a key, and on a long-press it selects the LONGEST text from the
tapped character on that equals a key. It undoes verb and adjective conjugation itself (おっしゃって, おっしゃいました ->
おっしゃる; 参ります -> 参る), and kana readings of keys work. A form that a reader meets in a book, on a sign or in an
announcement is missed when it is a fixed variant of this keigo item that conjugation-undoing cannot turn into a key:
- the same set phrase in another fixed shape: with or without ませ, past or present (失礼します ->
  失礼しました), a question ending as でしょうか instead of ですか (よろしいですか -> よろしいでしょうか);
- the more humble or more formal shape of the same phrase, when it is common (申し訳ありません -> 申し訳ございません);
- the common alternative spelling (ください -> 下さい, いたします -> 致します, いただく -> 頂く);
- for a long phrase whose exact wording varies in text: its fixed keigo core, which a reader selects on its own
  (こちらでお待ちになりますか -> お待ちになりますか; 足元にご注意ください -> ご注意ください).

Correct: お入りください -> お入りくださいませ, お入り下さい. ご注文 -> nothing (a noun: the key already
covers ご注文です, ご注文をどうぞ). おっしゃる -> nothing (a verb: KOReader undoes おっしゃってください itself).
Incorrect: 入ってください (the Plain form: a different, non-keigo word); お入り (too short, it would catch unrelated
phrases); ご注文 when the entry is ご注意 (another item); content words of the example sentence.

Rules:
- Japanese characters only (hiragana, katakana, kanji): no punctuation, spaces, furigana or slot marks.
- Only variants of THIS keigo item: never its Plain form, never another entry's phrase, never a common word on its own
  (ください, ます, です, お, ご, 様).
- Not already a key or reading; at most 6. Many entries need nothing: an empty list is the normal answer.

Fields: add = the new keys, each with reading = the key entirely in hiragana/katakana (the same string when it has no
kanji); reason = one line."""


def user_variants_keigo(p: Project, u: Unit, ctx: dict[str, Any]) -> str:
    d, pairs = u.data, base_pairs(p, u.id) or []
    return (f"Note {u.id}\nKeigo: {furi_shown(d['key'])}\nPlain: {furi_shown(d['plain'])}\nMeaning: {furi_shown(d['meaning'])}"
            f"\nKind: {plain(d['kind'])}\nWho: {furi_shown(d['who'])}\nNote: {furi_shown(d['note'])}"
            f"\nExample sentence: {furi_shown(d['sentence'])}\nEnglish: {furi_shown(d['sentence_en'])}"
            "\nKeys now: " + ", ".join(f"{k} ({r})" if r != k else k for k, r in pairs))


# ---------------------------------------------------------------------------
# mark (grammar): the deck marks the form in most example sentences with <b>; where it does not, Claude names it
# ---------------------------------------------------------------------------
TASK_MARK = """Task: mark the grammar form in the example sentence of ONE dictionary entry.

The sentences go into a test book: the reader long-presses the marked part and KOReader must show this entry. KOReader
selects the LONGEST text from the pressed character on that equals one of the entry's search keys (it also undoes verb
and adjective conjugation itself). In this note the deck did not mark the form, so you name it.

Rules:
- form = a part of the example sentence, copied exactly (the sentence is shown without furigana), without spaces.
- When a search key of the entry stands in the sentence, the form is that key, the longest one that occurs
  (keys った, sentence 駅に着いた -> った; keys すぎる, 過ぎる, sentence 高すぎる -> すぎる).
- When no key stands there literally (the form is conjugated or the entry is about a whole word class), the form is the
  shortest part of the sentence that shows the grammar point: the conjugated ending or the whole inflected word
  (potential form, key える, sentence 漢字が読める -> 読める).
- Never the whole sentence, no punctuation.
- occurrence: 1 when the form stands once in the sentence; otherwise which one is meant, counted from the left.

Fields: form, occurrence, reason (one line)."""

SCHEMA_MARK = {
    "type": "object",
    "properties": {"form": {"type": "string"}, "occurrence": {"type": "integer"}, "reason": {"type": "string"}},
    "required": ["form", "occurrence", "reason"],
    "additionalProperties": False,
}


def sentence_text(d: dict[str, Any]) -> str:
    return plain(no_furi(d["sentence"]))


def all_pairs(p: Project, uid: str) -> list[tuple[str, str]]:
    """Keys of an entry as the dictionary has them: before `variants` plus its adds."""
    v = p.result("variants", uid)
    return (base_pairs(p, uid) or []) + [(e["key"], e["reading"]) for e in (v["add"] if v else [])]


def user_mark(p: Project, u: Unit, ctx: dict[str, Any]) -> str:
    return (user_keys(p, u, ctx) + f"\nExample sentence: {sentence_text(u.data)}\nEnglish: {plain(u.data['sentence_en'])}"
            "\nSearch keys: " + ", ".join(f"{k} ({r})" if r != k else k for k, r in all_pairs(p, u.id)))


def check_mark(p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    text, form = sentence_text(u.data), d["form"]
    if not JP_KEY.match(form):
        return [f"form {form!r} must be hiragana, katakana, kanji only (no punctuation, no spaces)"]
    n = text.count(form)
    if not n:
        return [f"form {form!r} does not stand in the sentence {text!r}; copy it exactly"]
    if form == text.rstrip("。！？!?"):
        return ["the form is the whole sentence; mark only the grammar form"]
    if not 1 <= d["occurrence"] <= n:
        return [f"occurrence {d['occurrence']}: the form stands {n} time(s) in the sentence"]
    return []


def needs_mark(p: Project, uid: str) -> bool:
    d = p.units[uid].data
    return bool(sentence_text(d)) and not re.search(r"<b[ >]", d["sentence"]) and bool(base_pairs(p, uid))


ROUNDS = [] if KIND == "keigo" else [
    # Opus: no review follows, and a wrong key means a lookup that never finds the card (guide 06)
    Round("keys", TASK_KEYS, SCHEMA_KEYS, user_keys, check_keys, model=OPUS,
          select=lambda p: [u for u in p.ids if not p.units[u].data["clean"]],
          summary=lambda u, d: ", ".join(e["key"] for e in d["entries"]) or "(no key: left out)"),
]
ROUNDS += [
    # Opus: no review follows; every entry, since a missing variant means a form that finds nothing
    Round("variants", *((TASK_VARIANTS_KEIGO, SCHEMA_VARIANTS, user_variants_keigo) if KIND == "keigo" else
                        (TASK_VARIANTS, SCHEMA_VARIANTS, user_variants)), check_variants, model=OPUS,
          select=lambda p: [u for u in p.ids if base_pairs(p, u)],
          depends=lambda p, u: base_pairs(p, u.id),
          summary=lambda u, d: ("+ " + ", ".join(e["key"] for e in d["add"])) if d["add"] else "-"),
]
if KIND == "grammar":
    # Opus: no review follows and code can only check that the form stands in the sentence, not that it is the right one
    ROUNDS.append(Round("mark", TASK_MARK, SCHEMA_MARK, user_mark, check_mark, model=OPUS,
                        select=lambda p: [u for u in p.ids if needs_mark(p, u)],
                        depends=lambda p, u: all_pairs(p, u.id),
                        summary=lambda u, d: f"{d['form']} in {sentence_text(u.data)}"))


# ---------------------------------------------------------------------------
# 3. Build: results -> StarDict, no API calls
# ---------------------------------------------------------------------------
def entry_html(d: dict[str, Any]) -> str:
    if KIND == "keigo":
        # the canonical form on top (KOReader's heading shows the key that matched, maybe a variant), its reading in
        # 【】 as in Japanese dictionaries, then Meaning, the plain equivalent (dimmed label), who says it (italic)
        key, reading = d["clean"]
        head = f"<b>{key}</b>" + (f" 【{reading}】" if reading != key else "")
        m, pl, w = (no_furi(d[k]).strip() for k in ("meaning", "plain", "who"))
        return (f"<div>{head}</div><div>{m}</div>" + (f"<div><span style='color:#777'>plain:</span> {pl}</div>" if pl else "")
                + (f"<div><i>{w}</i></div>" if w else ""))
    t, m, pt = (no_ruby(d[k]).strip() for k in ("title", "meaning", "pattern"))
    return f"<div><b>{t}</b></div><div>{m}</div><div>{pt}</div>"



def xhtml_keep_bold(s: str) -> str:
    """Field html -> safe XHTML: furigana removed, only <b> kept (the deck marks the grammar form with it)."""
    s = ANKI_FURIGANA.sub(r"\1", no_ruby(s))
    out = []
    for part in re.split(r"(</?b>)", s):
        out.append(part if part in ("<b>", "</b>") else
                   html.escape(html.unescape(re.sub(r"<[^>]+>", "", part)).replace("\xa0", " "), quote=False))
    return "".join(out).replace("<b></b>", "").strip()


def sentence_xhtml(p: Project, uid: str) -> str:
    """Example sentence for the test book; a sentence the deck left unmarked gets its <b> from the round `mark`."""
    d = p.units[uid].data
    m = p.result("mark", uid) if "mark" in p.stores and needs_mark(p, uid) else None
    if not m:
        return xhtml_keep_bold(d["sentence"])
    text, at = sentence_text(d), -1
    for _ in range(m["occurrence"]):
        at = text.index(m["form"], at + 1)
    end = at + len(m["form"])
    return f"{html.escape(text[:at], quote=False)}<b>{html.escape(m['form'], quote=False)}</b>{html.escape(text[end:], quote=False)}"


def write_test_book(path: Path, p: Project, articles: list[dict[str, Any]]) -> None:
    """Test book for KOReader: each entry's example sentence (form in bold), its English, and the keys to long-press.
    Only notes that are in the dictionary; chapters of 50 in deck order."""
    css = ("body{line-height:1.6}h1{font-size:1.3em}p.ja{font-size:1.25em;margin:1em 0 0}p.en{color:#555;margin:0}"
           "p.key{font-size:.8em;color:#777;margin:0}b{text-decoration:underline}")
    intro = (f"<h1>{html.escape(CFG['bookname'])}: test book</h1><p>One example sentence per dictionary entry, taken from "
             "the Anki deck. The bold, underlined part is the " + ("keigo form" if KIND == "keigo" else "grammar form") + ". Long-press it (or hold and drag over it) and "
             f"KOReader should show the entry from the dictionary <i>{html.escape(CFG['bookname'])}</i>. Below each sentence: "
             "its English and the search keys of that entry.</p><p>Install the dictionary first: unzip "
             f"{html.escape(CFG['stem'])}.zip into koreader/data/dict/ and restart KOReader.</p>")
    chapters, block = [("How to test", intro)], []
    for n, a in enumerate(articles, 1):
        d = p.units[a["id"]].data
        if d["sentence"].strip():
            block.append(f"<p class='ja' lang='ja'>{n}. {sentence_xhtml(p, a['id'])}</p>"
                         f"<p class='en' lang='en'>{xhtml_keep_bold(d['sentence_en'])}</p>"
                         f"<p class='key' lang='ja'>{html.escape(' · '.join(a['keys'] + a['syns']))}</p>")
        if len(block) == 50 or n == len(articles):
            first = n - len(block) + 1
            chapters.append((f"Sentences {first}-{n}", f"<h1>Sentences {first}-{n}</h1>" + "".join(block)))
            block = []
    write_epub(path, f"{CFG['bookname']} - Test", "ja", chapters, css)


def build(p: Project) -> None:
    articles, changes, tsv, missing, dropped = [], [], ["id\tkeys\treadings\tsource\ttitle"], [], []
    for uid in p.ids:
        u = p.units[uid]
        pairs, source = base_pairs(p, uid), "title" if u.data["clean"] else "keys"
        if pairs is not None and not u.data["clean"] and KIND == "grammar":
            r = p.result("keys", uid)
            changes.append({"unit": uid, "label": u.label, "field": "keys", "old": BRACKET.findall(plain(no_ruby(u.data["title"]))) or None,
                            "new": [k for k, _ in pairs] or None, "source": "keys", "reason": r["reason"]})
        if pairs is None:
            missing.append(uid)
            continue
        if not pairs:
            dropped.append(uid)
            continue
        if (v := p.result("variants", uid)) and v["add"]:
            pairs = pairs + [(e["key"], e["reading"]) for e in v["add"]]
            source += "+variants"
            changes.append({"unit": uid, "label": u.label, "field": "keys", "old": None,
                            "new": [e["key"] for e in v["add"]], "source": "variants", "reason": v["reason"]})
        keys = list(dict.fromkeys(k for k, _ in pairs))
        syns = list(dict.fromkeys(r for _, r in pairs if r not in keys))
        articles.append({"id": uid, "html": entry_html(u.data), "keys": keys, "syns": syns})
        tsv.append("\t".join([uid, " ".join(keys), " ".join(syns), source, u.label]))

    stem, out = CFG["stem"], p.output_dir / CFG["stem"]
    desc = (f"{CFG['bookname']}: {len(articles)} keigo forms from {find_apkg().name}. "
            "Each entry: Keigo 【reading】, Meaning, plain form, who says it. Kana readings as synonyms." if KIND == "keigo" else
            f"{CFG['bookname']}: {len(articles)} grammar points from {find_apkg().name}. "
            "Each entry: Title, Meaning, Pattern. Kana readings as synonyms.")
    stats = write_stardict(out, stem, CFG["bookname"], articles, description=desc)
    back = read_stardict(out, stem)                       # round trip: every key and synonym finds its article
    for a in articles:
        for w in a["keys"] + a["syns"]:
            assert a["html"] in back[w], f"{a['id']}: {w} does not lead to its article"
    with zipfile.ZipFile(p.output_dir / f"{stem}.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.iterdir()):
            z.write(f, f"{stem}/{f.name}")
    (p.output_dir / "entries.tsv").write_text("\n".join(tsv) + "\n", encoding="utf-8")
    write_test_book(p.output_dir / f"{stem}_Test.epub", p, articles)
    write_changelog(p.output_dir / "changelog.md", changes)

    n_clean = sum(1 for u in p.ids if p.units[u].data["clean"])
    n_var = sum(1 for a in articles if (v := p.result("variants", a["id"])) and v["add"])
    how = "Keigo field not plain Japanese" if KIND == "keigo" else "via round keys"
    print(f"build: {len(p.ids)} notes: {n_clean} clean, {len(p.ids) - n_clean} {how} "
          f"({len(dropped)} without key, left out; {len(missing)} not answered yet); variants added to {n_var}")
    if KIND == "grammar":
        todo = [u for u in p.ids if needs_mark(p, u)]
        print(f"       test book: {sum(1 for u in todo if p.result('mark', u))} of {len(todo)} unmarked sentences "
              "marked by round mark")
    print(f"       {stats['articles']} entries, {stats['words']} headwords, {stats['synonyms']} kana synonyms, "
          f"{len(back)} distinct search strings -> {out}/ and {stem}.zip")
    if dropped:
        print("       left out: " + "; ".join(f"{u} {p.units[u].label}" for u in dropped))


if __name__ == "__main__":
    Project(JOB, load_units(), PRIMER_KEIGO if KIND == "keigo" else PRIMER, ROUNDS, build=build, description=__doc__).cli(ARGV)
