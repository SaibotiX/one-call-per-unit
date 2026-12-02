# 03 · Validation: code checks every answer

The schema guarantees the *shape*; a `check()` function guarantees the *content rules* that code can verify. `check(project, unit, data, ctx)` returns a list of problems in plain English. If it is not empty, the engine sends the answer back with the problems ("Your previous answer failed validation: ...") and asks for the full corrected JSON, up to 3 attempts. After that the unit counts as failed, nothing is stored, and a re-run of the round tries it again.

## What to check

- **Quotes are verbatim:** every span the model says it took from the text (a highlighted form, a quoted sentence, a key phrase) occurs exactly in that text. (`must_contain()` in `unitpipe`.)
- **Counts and ranges:** the requested number of items, lengths in characters, levels from an allowed set, page numbers that exist.
- **References exist:** ids of other units the model refers to are real.
- **Format invariants:** markup is balanced, stripping markup gives back the plain text, allowed tags only, no empty bold, no trailing whitespace if the target cares.
- **Consistency with the input:** "unchanged" really means unchanged; an edit is not a no-op; a replacement is not identical to another unit's item (cross-unit duplicates).
- **Language/script:** captions in English, no romaji, etc., when the task demands it.

## Rules

- Problems are messages **to the model**: say what is wrong and what is expected (`grammar_form 'てしまう' does not occur in sentence 2 'ご飯を食べちゃった'`).
- Do not check taste in code. Taste is the job of a review round (guide 04).
- Deterministic transformations happen in code, after the call: splitting, merging, re-formatting, sorting, numbering, de-duplicating by exact match. The model gets only the judgment.
- Keep the checks of a round next to its schema in `pipeline.py`, so prompt, schema and checks change together.
- Log how often a check fires (`attempt 2` in the progress line). A check that fires a lot means the prompt is unclear: improve the task text, do not just raise the attempt limit.
