# [Course]

> Template (not a workflow). After `cp -r`, replace this line with the header the workflow search finds:
> `> Workflow: ExamPrep course <Course>: lecture PDFs → summaries + exam questions in this course's exam formats → Summary.pdf, Test.pdf, Anki; past exam catalogue; course deck`

Built on `tasks/ExamPrep/examprep` (API: `examprep/README.md`; shared rules and rounds: `tasks/ExamPrep/CLAUDE.md`). Only what is specific to this course goes here; a briefing for the next session (aim for 40–60 lines).

## Exam

How the exam looks (mode, parts/lecturers, formats, points), where that is from (`exam/` files), what is wanted.

## Course settings and own code

The reason for each `course.json` choice (values live in `course.json`, not here) and what `pipeline.py` adds (formats, rounds, commands), each with the reason; mechanics stay in the code's docstrings.

## Decisions

- Decision, reason, numbers (test narratives: one line with a pointer to the job's `logs/`).

## Jobs

| Job | Input | State |
| --- | --- | --- |
| `Lecture01` | file name, pages | what ran, counts (pages, questions by format, past exam questions), open points, to-dos before `full` |

Run order and call estimate; then `## Open points` (questions, to-dos).
