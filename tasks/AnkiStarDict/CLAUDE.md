# AnkiStarDict

> Workflow: Anki deck (.apkg) → one note per unit → StarDict dictionary (.ifo/.idx/.dict/.syn + zip) for KOReader; keys from the Title's 「…」 (grammar) or the Keigo field (keigo), ambiguous notes get their keys from Claude

## Goal

Look up the entries of a Japanese grammar or keigo deck while reading Japanese in KOReader: select a form in the book, get the card. Two kinds (`job.json` `kind`), each its own dictionary:

- `grammar` (default): each entry shows the Title (bold), then Meaning, then Pattern, nothing more.
- `keigo`: **Keigo** 【kana reading, when it has kanji】, then Meaning, then `plain:` (dimmed label) Plain, then Who (italic). The Keigo form is repeated in the article because KOReader's heading shows the key that matched, which may be a variant.

The deck's own note type and field names are set in `job.json` (no defaults). Search keys are Japanese (kana and kanji only), so a deck in another language gives an empty dictionary.

## Units

- Unit: one note of the note type `notetype` (job.json); id = the note's `ID` field, else its guid.
- Input: `jobs/<Job>/input/<deck>.apkg` (exactly one; read via `core/apkg_read.py`, Anki 2.1.50+ format). Create a job with `python pipeline.py --job <Job> --new-job`, e.g. `jobs/Grammar/`, `jobs/Keigo/`.
- `job.json`: `kind`, `notetype`, `fields` (grammar: title, meaning, pattern, id, sentence, sentence_en; keigo: key, meaning, plain, who, kind, note, id, sentence, sentence_en), `bookname` (default "Grammar dictionary" / "Keigo dictionary"), `stem` (file names; default: the bookname with `_` for spaces). `notetype` and the fields without "optional" are required; a pipeline started without them stops with a message. Example for a keigo deck: `{"kind": "keigo", "notetype": "Keigo", "fields": {"key": "Keigo", "meaning": "Meaning", "plain": "Plain", "who": "Who", "kind": "Kind", "note": "Note", "id": "ID", "sentence": "Sentence", "sentence_en": "SentenceEN"}, "bookname": "Japanese Keigo", "stem": "Japanese_Keigo"}`.
- keigo: the Keigo field without furigana (Anki's `漢字[よみ]`, spaces removed) is the key, its reading the kana synonym; every note is clean, so there is no round `keys` (a field that is not plain Japanese is left out; a key with kanji needs its reading as furigana, Anki's `漢字[よみ]` or `<ruby>`, or the note is left out).
- grammar, clean note (code only): the Title holds exactly one 「…」 and its content is kana/kanji only → that is the key. Every other note (no 「」, several, or 〜 ～ ・ ／ () → ？ X/Y inside) goes to the round `keys`.
- Furigana (`<ruby>漢字<rt>よみ</rt></ruby>`) is removed from the display and the keys, since exact-match lookup would miss a key with readings in it; the reading becomes a kana synonym in `.syn` (お前 → also おまえ). The model sees furigana as 漢字(よみ).
- Notes without a Japanese form a reader would select get no key and are left out; the build lists them.

## Rounds

| Round | Question | Fields | Model |
| --- | --- | --- | --- |
| `keys` (grammar) | search keys of one ambiguous note | entries[{key, reading}], reason | Opus: no review after it, a wrong key = a card never found |
| `variants` | fixed variants a reader meets that KOReader's deinflection cannot map to a key (でしょうか for でしょう) | add[{key, reading}], reason | Opus; every entry; `depends` = the keys before it |
| `mark` (grammar) | the grammar form in an example sentence that the deck left without `<b>` (test book only) | form, occurrence, reason | Opus: no review, code only checks that the form stands in the sentence; `depends` = all keys of the entry |

keigo has its own primer and `variants` task (`PRIMER_KEIGO`, `TASK_VARIANTS_KEIGO`): ませ / past / でしょうか shapes, the more humble shape, alternative spellings (下さい 致します 頂く), the fixed core of a long phrase; never the Plain form. Its kanji check allows the note's own fields, the kanji of the whole deck and 下致頂戴御宜; a key of another entry is rejected.

Checks: key kana/kanji only; reading kana only, equal to the key when it has no kanji, else the key's kana kept in place with something for every kanji run (`reading_fits`); every kanji of a key occurs in Title/Meaning/Pattern (grammar); no duplicates; ≤ 8 keys (`variants`: ≤ 6, none already present). No entries = note left out (legal; listed by the build). `mark`: form kana/kanji only, stands in the sentence (furigana removed), not the whole sentence, occurrence within the count.

Known limits, worth a look in the build's `entries.tsv` before shipping: the grammar kanji check rejects valid alternative spellings that the note does not show (良い, 過ぎる); single-kana keys (は が の て) pop up on every lookup of that kana; a short `variants` add (a bare fragment such as お出口) may catch unrelated text.

## KOReader behaviour

A long-press selects the LONGEST text from the tapped character that equals a headword after KOReader's own deinflection; a manual selection is looked up exactly. So every fixed variant of a form needs its own key, which is why `variants` runs over every entry; longer keys win the long-press (かったです beats かった). Several keys share one article; the same key in several notes → KOReader shows all of them.

## Deliverable

- `output/<stem>/` StarDict 3.0.0, `sametypesequence=h` (HTML), uncompressed `.dict`; `output/<stem>.zip` of that folder → unzip into `koreader/data/dict/` and restart KOReader. The build reads the files back and checks that every key and synonym leads to its article.
- `output/entries.tsv` (id, keys, readings, source title|keys[+variants], title), `output/changelog.md/.json` (keys per round answer).
- `output/<stem>_Test.epub`: test book for KOReader (EPUB, since KOReader opens it like any book), one example sentence per entry (`Sentence`, furigana removed, the deck's `<b>` = form to long-press, underlined; where the deck has none, the form from `mark`), its English and the entry's keys; chapters of 50 (`tools/epub.py`).

## Jobs

| Job | Input | State |
| --- | --- | --- |
