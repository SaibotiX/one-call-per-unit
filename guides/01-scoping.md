# 01 · Scoping: unit, id, fields, deliverable

Settle these four things before writing code. Most of them can be read off the request and the input; ask the user only what remains open, in one go.

## The unit

- The unit is the **smallest piece that can be judged on its own** with some shared context: a page, a note, a row, a file, a chapter, a pair of possibly-duplicate items.
- If a piece needs its neighbours to be understood (a page that continues the previous one), pass the neighbours as context in the user message; the unit stays the one piece the answer is about.
- A round may have a **different unit** from the others. A `duplicates` round can use *pairs* of notes as its unit. Fine, as long as the id is stable (`"N72+N77"`).

## The id

- Stable across runs and independent of processing order: page number, the guid of the source system, the file name, a key column. **Never** a counter over the items the run happens to process.
- If the source has no id, derive one from content that will not change (e.g. `sha1(text)[:12]`), and write down in the task's `CLAUDE.md` how it was derived.
- Keep a short human label per unit (`p. 12 Introduction`, `N12 Past tense`) for progress lines and the changelog.

## The answer fields

- Write down what one answer contains, **as fields**: `summary`, `key_points[]`, `verdict`, `reason`... These become the JSON schema. If code will use something (a flag, a quoted span, a count), it is a field.
- One field per thing the user will look at or edit separately: five example sentences are five fields (or a list), not one text with line breaks, or a highlight that belongs to one sentence can drift to another. Splitting existing results is a **code** step, not a new API run.
- Every judging round returns a `reason` (and usually a `verdict` like `keep|edit|replace|drop`).

## The deliverable

- What file(s) does the user get, in which format, where do they go next (import into an app, read, print, share)? If the target system maps columns by position or has format quirks, find out and verify early (e.g. Anki's text import ignores `#columns:` labels when a `#notetype` column exists, so the field order must match exactly).
- Decide early whether a **preview page** is worth it (anything visual or interactive usually is).
- Ask about quality vs. cost if the run is large and the user has not said. If cost does not matter, every round can use Opus at effort high; otherwise the model per round follows `06-api.md`.

## The brief (what the user sees before you build)

Only what the user needs to say go: workflow and job, what will be produced (files, roughly how many items), the cost (calls, minutes), open questions with your default for each. A few lines or one small table. No reasoning, no rejected alternatives, no walk-through of rounds or checks; those go into the workflow's `CLAUDE.md`. Explain only when asked why. Example:

> **New course workflow `ExamPrep/Biology`**, jobs `Lecture01` … `Lecture12` (12 PDFs, ~400 slides) + `PastExams`
> - Produces: per lecture Summary.pdf, Test.pdf, Anki deck; past-exam catalogue; course deck
> - Cost: ~900 calls, ~1 h (≈ $55 on the API, none with `--backend cli`); test on 3 slides first
>
> Questions [default]: 1. single-choice instead of multiple-choice, as in the exam? [yes] 2. summaries in English? [yes]

## Write it down

The workflow's `CLAUDE.md` gets: the unit and its id, the fields, the rounds, the deliverable, and any input quirk you found. That is the briefing for the next session.
