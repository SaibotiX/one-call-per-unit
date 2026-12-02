# ExamPrep

> Workflow: ExamPrep (collection): per course, lecture PDFs → page summaries incl. figures + exam questions in the course's real exam formats (past exam questions first) → Summary.pdf, Test.pdf, interactive Anki deck; past exam catalogue; course deck

## Goal

Prepare a course's exam from its material: what each slide says (figures explained), practice questions as the exam asks them, the past exam questions answered from the lectures, one Anki deck per course. The generated material is in the course's `language` (course.json, default English).

## Layout

```text
tasks/ExamPrep/
  examprep/            shared code of all courses (README.md = API and mechanics)
  _course/             template: cp -r _course <Course>
  <Course>/            one workflow per course: CLAUDE.md, course.json, pipeline.py (+ tools/) committed;
                       exam/, output/, reference/, jobs/ = data
    exam/              exam information and past exam papers
    jobs/<Lecture>/    one lecture PDF (or several) per job, e.g. jobs/Lecture01
    jobs/PastExams/    the past exam catalogue (job.json {"kind": "past_exams"})
```

A course is a workflow of its own (exam, reasons for its settings, own code, decisions, Jobs table = the only place for job state); this file holds what the courses share.

## Building a course workflow

1. `cp -r tasks/ExamPrep/_course tasks/ExamPrep/<Course>`; fill `CLAUDE.md` (exam section) and `course.json` (`language`, `expert`, `audience`, `page_word`, ...).
2. Move the material (look where it was dropped first) into the course: exam info and past exams → `exam/`, lecture PDFs → `jobs/<Lecture>/input/` (`--new-job`). One job per lecture PDF; several PDFs in one job only for short documents that belong together (e.g. a set of one-page fact sheets).
3. Read the exam material, write `exam_style` (bullets: formats, points, typical questions) and the allowed `formats` with their limits; register own formats/rounds in `pipeline.py` (examprep/README.md).
4. Dry-run, 3 pages, show the results, then `full` per job in the background; then the past exams job and `deck` (with `past_exam_catalogue`: past exams `run extract` + `merge` before the lectures' generate).
5. Record exam facts, reasons, decisions and job state in the course `CLAUDE.md`.

## Changing examprep

Only backward compatible: stored results stay valid (new answer fields nested in the question, never new required top-level fields), `status` over all jobs shows nothing newly due, and every job (+ `deck`, `print`) rebuilt on a copy gives the same outputs. A session working on one course does not edit examprep; it asks for a missing extension point.

## Shared rounds (details: examprep/README.md)

summarize → context → [review_summary] → overview → generate → [review_quiz] → dedup → build; past exams job: extract → merge → answer → build. All on Opus, effort high, 8 workers; `--backend cli` runs the same calls on a claude.ai login. Cost order: summary ≈ 1.2 calls per page + one overview call, quiz ≈ 1 call per content page + one dedup call; both reviews together make a job roughly 1.8× as expensive.

## Design rules (each with its reason)

- Summaries explain every figure (shows / reading / takeaway): figures carry much of a lecture and are what students cannot reconstruct later. A page not understandable alone requests up to 3 others; `context` rewrites it with them.
- Every round on Opus: cheaper drafts plus an Opus review cost almost as much and still missed clearly more points; without a review the first answer is what the student learns from (`guides/06-api.md`).
- The summary review is optional (`--with review_summary`): it changes few pages and rarely finds a factual error, at a large share of the job cost. Its lessons are primer rules (only slide content, own explanations marked, values only when legible, outlines and reading lists in full); it gets the context pages in full, because with less context it deletes correct statements.
- Questions are general comprehension questions in the real exam's formats, never "on the slide" (`SLIDE_REF`): students do not see the slide in the exam, and slide-recall questions train the wrong thing. Past exams sit in the cached system prompt; a question that matches one carries a verbatim `exam_ref`.
- The quiz review is optional (`--with review_quiz`): it edits few questions and costs about half the job; its lessons are in the format docs and in code checks (give-away length: correct option ≥1.4× and ≥20 characters longer than every wrong one; no option that is only the opposite of the correct one).
- `dedup` (one call) exists because per-page calls repeat the same past exam question on every page of a topic.
- Calculations give all values, use other numbers than the lecture, and show the full working.
- Title and organisational pages get no generate call (`quiz_skip_kinds`); the model skips them anyway.
- `figure` questions (the page image on the front) only for listed textbook figure types: otherwise the image usually shows the answer.
- Past exam answers are verified against the lectures: answers marked in past exam reports may be wrong.
- Prompt versions hash primer, task, schema, model and only the stable part of the index (page ids, PDF titles, exam text, catalogue ids), so a pilot's answers do not go stale when more pages are summarized.
- Rounds depend on what the model saw (`context` on its summarize answer, `generate`/`review_quiz` on the page summary, `extract` on the report text): re-summarizing a page makes its later rounds due again.
- One-call steps (overview, dedup, merge) store their `inputs`; `full` redoes a changed one and skips them under `--limit`/`--id` (over part of the job they would pass as complete).
- Cluster ids are stored with the merge and carried over on a re-merge; question ids count generate positions: catalogue refs and Anki guids survive a re-merge or a review drop.
- Part names and aliases are never an `exam_ref` on their own ("Prof. Alice:" is a heading, not a question).
- Anki options and order items are reshuffled on every showing (a fixed order gets learnt by position); the back follows the front's order; the seeded build order stays for the PDFs and as the no-JavaScript fallback.
- A failed one-call step is reported and `full` goes on; `full` ends with "NOT COMPLETE" and exit status 1 when anything failed, and a round stops after 10 failures in a row (usage limits). The overview is one call over every page summary: a very long lecture may not fit; `full` reports it and goes on.
- Large page images go into the PDFs as JPEG: reportlab stores PNGs as raw pixels.

## Known limits

- Label questions show the page, with the slide's own labels, on the back (fine for checking, not for practising labelling on the front); an unlabelled image needs a course-specific source.
- The slide-reference check and the "all/none of the above" check know English words; for material in another language add that language's words with a format `check` (examprep/README.md "Formats").
- Set `vary: true` on multi-choice formats in `course.json`, or one call per page picks the same option count every time.
