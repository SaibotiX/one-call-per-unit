# examprep: API for a course pipeline

Shared code of every course workflow in `tasks/ExamPrep/<Course>/`. A course pipeline is thin: course settings in `course.json`, course-specific formats/rounds/commands in `pipeline.py`. Rules for changing examprep: `tasks/ExamPrep/CLAUDE.md` ("Changing examprep").

## Minimal pipeline.py (= `_course/pipeline.py`)

```python
import sys
from pathlib import Path
sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / "examprep").is_dir())))
from examprep import Course, Format, Round, Unit, OPUS   # also: Store, Caller, pick_model, must_contain, select_pages, page_png

course = Course(__file__)          # reads course.json next to pipeline.py; Course(__file__, max_questions=6) overrides
# ... extensions (below) ...
if __name__ == "__main__":
    course.main()
```

## Commands

```sh
python pipeline.py --job Lecture04 --new-job status   # new job; put the lecture PDF(s) into jobs/Lecture04/input/
python pipeline.py --job Lecture04 --dry-run run summarize    # prompt, no call (likewise run generate)
python pipeline.py --job Lecture04 --limit 3 run summarize      # pilot
python pipeline.py --job Lecture04 full        # summarize, context, overview, generate, dedup, build (resumable; = all)
python pipeline.py --job Lecture04 --with review_summary --with review_quiz full   # with the optional reviews
python pipeline.py --job Lecture04 status      # likewise build, overview, dedup (one-call steps: --force to redo)
python pipeline.py --job PastExams full        # extract, merge, answer, build;  `reanswer` = uncovered again
python pipeline.py deck                        # course level, no --job: course deck
python pipeline.py print                       # combined PDFs
python pipeline.py jobs                        # job list
python tasks/ExamPrep/examprep/anki_check.py ExamPrep.apkg   # is every built job deck in this Anki export? (read-only)
```

`anki_check.py` (standalone, any folder): matches the export's notes by guid against every job deck under `tasks/ExamPrep/`; prints per job deck missing / content-differs (older build in Anki), jobs filed under another parent deck than the rest of their course, and export notes no built deck has any more.

Global options before the command (`--backend cli`, `--workers`, `--limit`, `--id`, `--force`, `--stale`, `--with`, `--dry-run`, also `--job=X`), see `core/README.md`. `--help` needs `--job` (without it the job picker starts); course commands are `deck`, `print`, `jobs` plus those the course's `pipeline.py` adds.

`full` after failures: failed pages stay due and block overview/dedup (a page that fails every time: `skip_pages` / `quiz_skip_pages`); a one-call step or course command that fails itself (e.g. a lecture too long for one call) is reported and the later steps and `build` still run; `full` then ends with "NOT COMPLETE" and exit status 1, and after 10 failures in a row the round stops (`core/README.md`, "When calls fail").

PDFs embed page images over 300 kB as JPEG, at most 1600 px wide (`common.pdf_image_source`); smaller PNGs stay lossless.

`full` with `--limit`/`--id` skips the one-call steps (overview, dedup, merge): over part of the job they would pass as complete. They store their `inputs` (page summary hashes / question stems / extracted questions): `status` says "up to date" or what changed, and `full` redoes a changed one.

## Lecture job (default kind)

Units: every page of every PDF in `input/`. One PDF → ids `p01..`; several PDFs → `<slug>-p01..` (slug = file name, lower-case ascii: `Chapter 2.pdf` → `chapter-2-p01`). Unit data: `page` (number in its PDF), `doc` (slug, "" for one PDF), `file`, `ref` ("slide 12" / "Chapter 2, page 1"), `text`, `title`, `png`, `n_images`, `n_drawings`.

| Round / step | What | results/ |
| --- | --- | --- |
| `summarize` | one page → title, kind, summary, key_points, figures, terms, context request | summarize.jsonl |
| `context` | pages that asked for context, rewritten with up to 3 other pages | context.jsonl |
| `review_summary` (optional) | check against the page image | review_summary.jsonl |
| `overview` (one call) | whole lecture: big picture, sections, exam points, glossary | overview.jsonl |
| `generate` | 0..max_questions exam questions per page from page + its summary (past exam questions first) | generate.jsonl |
| `review_quiz` (optional) | keep / edit / drop per question | review_quiz.jsonl |
| `dedup` (one call) | drops cross-page repeats | dedup.jsonl |

`generate` skips pages whose summary kind is in `quiz_skip_kinds` (title, organisational) and `quiz_skip_pages` (stored questions on `quiz_skip_pages` are left out of the outputs too). `context` depends on the page's summarize answer: re-summarizing a page makes its context due again (and the summary view ignores the outdated context). `generate` depends on the page's summary as the model saw it, `review_quiz` on the generate answer and that summary: a re-summarized page (summarize, context or an applied summary review) makes them due again. The past exam `answer` does not depend on the lecture summaries; status flags covered answers whose ref pages were re-summarized after them. Question ids (`p03-q2`: Anki guid, shuffle seed, dedup key) are the number in the generate answer, also after a review drop. Prompt versions of the shared rounds hash primer, task, schema, model and only the stable part of the index (page ids, PDF titles, exam text, catalogue ids), so summarizing more pages does not make generate answers stale. Output (`build`, no API call): `Summary.pdf|md` (only when a page is summarized; a stale one is removed), `results.jsonl`, `Test.pdf` (+ `Test_<tag>.pdf` per page tag), `Quiz.md`, `questions.jsonl`, `<title>_Quiz.apkg` (removed when the job has no notes), `changelog.md|json`. The seeded option/item order (`arrange`) is the order of the PDFs, Quiz.md and the Anki card without JavaScript; the Anki front reshuffles options and order items on every showing (an order question never starts in the right order) and the back follows the front's order and letters.

## course.json / job.json

`course.json` holds the course settings (committed); `job.json` overrides any key for one job. Paths are relative to the course folder.

| Key | Default | Meaning |
| --- | --- | --- |
| `course` | folder name | display name |
| `deck` | = course | Anki deck name of the course deck |
| `language` | "English" | language of the generated material: every primer asks for it (summaries, questions, answers, canonical past exam questions); labels in the PDFs and Anki cards stay English |
| `expert`, `audience` | "a lecturer in this subject", "students" | who the model is, for whom |
| `material` | "a PDF document" | (job) one sentence: what the document is |
| `page_word` | "page" | "slide" for slide decks: prompts are written with "slide" and say this word instead (a singular noun whose plural adds -s); texts from course.json/job.json keep their own wording |
| `summary_focus` | "" | extra summary rule, e.g. "understand relationships, not details" |
| `exam_style` | generic | bullets: how this course's exam looks (formats, points, typical questions) |
| `exam_info` | "" | file(s) with information about the exam (e.g. `exam/exam_info.txt`), into the prompt |
| `past_exams` | "" | file(s)/folder with past exam questions (e.g. `exam/past_exams.pdf`): full text in the cached system prompt, `exam_ref` must quote it |
| `formats` | open, sc, mc, order | list of names, or `{name: {weight, guidance, options:[min,max], correct:[min,max], items:[min,max], points:[min,max], points_doc, title, tag, hint, vary}}`; only these formats appear in prompt and schema. `vary: true`: each page's generate message names a seeded target (number of options and of correct ones within the limits), because one call per page otherwise picks the same count every time; worth setting on every multi-choice format. A new `title` also renames the default hint/tag |
| `formats_extra` | – | (job) formats added to `formats`, or settings merged into one of them (`{"label": {"items": [4, 12]}}`), so a job does not repeat the course's format settings |
| `max_questions` | 4 | per page |
| `max_questions_pages` | {} | `{selector: n}`: other maximum for some pages (the message to the model says so); a code rule: `course.add_max_questions` |
| `figures` | [] | `{"types": ["titration curves", "phase diagrams"]}`: a question may set `figure: true` and show the page image on the front (Anki, Test.pdf), only for these recurring textbook figure types |
| `summaries` / `quiz` | true / true | switch the summary or quiz part off (`"summaries": false`: generate runs without summaries, e.g. one-page fact sheets) |
| `page_units` | true | (job) `false` with summaries and quiz off: the pages are read (`job.pages`, text) but are no units and no page image is rendered (e.g. a job whose course rounds only read the slide text) |
| `quiz_skip_kinds` | ["title", "organisational"] | summary kinds that get no generate call |
| `past_exam_catalogue` | false | add the past exam catalogue (ids `#c1a2b3c4d5e`) to the generate prompt; exam_ref may name an id (outputs show the question). Run order: past exams `run extract` + `merge` before the lectures' generate |
| `kind` | "lecture" | (job) `lecture`, `past_exams`, or `archive` (kept as data, not runnable) |
| `title` | PDF name | (job) document title |
| `anki_id` | `<CourseDir>-<Job>` | (job) base of Anki guids and shuffle seeds; never change it once a deck was imported (course folder names must be unique) |
| `tags` | [] | (job) Anki tags on every note (e.g. the exam part `Part A`) |
| `skip_pages`, `quiz_skip_pages` | [] | (job) page selectors: left out completely / summarized but no questions |
| `page_tags` | {} | (job) `{tag: selectors}`: tags on those pages' questions (Anki) and `Test_<tag>.pdf` |
| `chapters` | [] | (job) `[{"id", "title", "pages": selectors}]` → `job.chapters` (pages resolved to ids) for course rounds |
| `collection`, `split` | past_exams, `^Exam (of\|on\|from)` | (past exams job) the collection and the regex that starts a report (dates `2024-06-30` or `30.6.2024` in its first 200 characters become the report id) |
| `parts`, `part_aliases` | [], {} | (past exams) exam parts/lecturers (`["Part A", "Part B", "Lab"]`) and other names → part (`{"Alice": "Part A"}`; looked up case-insensitively; "Alice/ Bob" is split on "/" only when every piece is a part or alias, and each part counts once per field); a cluster without a named part gets the part from the job tags of its answer's refs (only tags listed in `parts`); ties go to the earlier part in `parts`. Parts and aliases are never an `exam_ref` on their own |

Page selectors (strings or lists): a unit id `p03` / `chapter2-p01`, a range `p03-p07` or `3-7` (per PDF; in a multi-PDF job prefix the slug: `chapter2-p01-p02`), or a slug alone = every page of that PDF.

## Formats

Built-in: `open` (typed, grading), `sc` (4 options, 1 correct), `mc` (5-6 options, 2-4 correct, −1 per wrong tick), `order` (3-6 items), `cloze` (`[[1]]`, `[[2]]` in the question, `blanks[{answer, alternatives}]`, auto-checked on the Anki back), `label` (label/draw: `labels[{label, explanation}]`, self-graded; may name the structure, never the slide; answer key and Anki back show the page). Every question also has `calc` (bool, Anki tag `calculation`), `exam_ref`, `basis`, and `figure` when `figures` is on. Checks (sent back to the model): option counts, one/several correct, unique options, no "all/none of the above", give-away length (≥1.4× and ≥20 chars longer; skipped when all options are numbers), no slide/figure words (`SLIDE_REF`; `label` and `figure: true` only `SLIDE_REF_RELAXED`, the slide words alone), cloze markers, exam_ref verbatim (`formats.verbatim`: 3+ words, or a whole line/list item of 2+ words, never a piece made only of part names/aliases with titles and joiners like "Prof. Alice:" or "Alice/ Bob:", or a catalogue id `#c...`, shown as the cluster's question in all outputs, id kept in `exam_ref_id`, also in `questions.jsonl`; the past exam answer also accepts its cluster's extracted quotes, under the same part-name rule), points range, ≥3 questions on a page not all one format (only when several formats are allowed). `SLIDE_REF`, `SLIDE_REF_RELAXED` and the "all/none of the above" list know English words. For material in another language, add that language's words with a format `check` (e.g. `check=lambda q: ["refers to the slide"] if re.search(r"\bdiapositive", q["question"]) else []` on each allowed format).

Own format (no examprep edit): register it, then allow it in `course.json` `formats`.

```python
course.add_format(Format(
    name="calc_mc", title="Calculation (MC)", behaviour="single",         # single | multi | order | typed | cloze
    doc="Calculation as single choice: all values in the question, {options} numeric options with unit, exactly 1 "
        "correct; wrong ones = typical calculation errors; points {points}.",   # {options} {correct} {items} {points}
    options=(4, 4), points=(1, 3), tag="Calc", hint="",                    # hint default per behaviour ("{p}" = points)
    fields={"working": ({"type": "string"}, "the complete working")},      # extra answer fields (schema, doc)
    check=lambda q: [] if q["calc"] else ["calc must be true"],            # extra checks -> problems
    render_md=lambda q: [f"Working: {q['working']}"],                      # extra lines: Quiz.md
    render_pdf=lambda q: [f"Working: {q['working']}"],                     # Test.pdf answer key
    render_html=lambda q: f"<div class='why'>{q['working']}</div>"))       # Anki back (HTML-escape yourself)
```

Further `Format` fields: `correct` (multi), `items` (order/cloze/labels count), `points_doc`, `uses` (which of options/order_items/grading/blanks/labels it fills; default by behaviour), `image_ok`, `show_page`, `vary`, and the front hooks `render_front_html=lambda q: html` (above the task on the Anki front) and `render_front_pdf=lambda q, width: [flowables]` (below the question in Test.pdf and in the past exam catalogue), e.g. a drawn diagram the question is about. Test.pdf explains ◆ (past exam question) only when the course has past exams.

## Extension points (all in pipeline.py, before `course.main()`)

```python
def case_round(job):                                    # factory: gets the job (cfg, pages, chapters, helpers)
    return Round("cases", TASK, SCHEMA, user, check, model=OPUS, select=lambda p: job.page_ids)
course.add_round(case_round, after="overview", primer="summary")   # after: a round, "overview" or "dedup";
                                                        #   primer: "summary" | "quiz" | text | fn(job) -> text
course.add_command("cases", fn)                         # fn(job, project, args, client); docstring = help
course.add_course_command("cards", fn)                  # fn(course, args) or fn(course, args, client), without --job
course.on_pages(fn)                                     # fn(job): rewrite page data (text, extra keys) or job.cfg
                                                        #   after loading, before the rounds are built
course.add_max_questions(fn)                            # fn(job, unit) -> n | (n, note for the model) | None
course.on_build(fn)                                     # fn(job, project): extra files into project.output_dir
course.add_notes(fn)                                    # fn(job, project) -> (genanki notes, media): job + course deck
course.add_units(fn)                                    # fn(job) -> [Unit] (e.g. chapters); select them in your round
course.add_deck_notes(fn, subdeck="Big picture")        # fn(course) -> (notes, media): course deck only
course.add_print("Cases", ["CaseTest.pdf"])             # `print` also writes <Course>_Cases.pdf from these
course.add_test_pages(fn)                               # fn(job, project, tag) -> [flowables | PDF paths]: appended to
                                                        #   Test.pdf (tag None) / Test_<tag>.pdf, also without questions
course.add_question_views(fn, place="pages")            # fn(job, project) -> [job.question_view(...)]: course questions
                                                        #   in Test.pdf, Test_<tag>.pdf, questions.jsonl, Quiz.md, decks;
                                                        #   place "end" | "pages" (after the last of the view's pages)
```

`job.question_view(vid, title, questions, ref=, page=0, tags=[], png=None, source_line=, pages=[], page_tag=vid)` builds such a view (questions normalized, qid `<vid>-q<n>` unless given, shuffled with `job.arrange(q)`, the same seeded order as the job's own questions). `vid` must not end in `-q<n>`, nor be a page id when the qids come from it, and a view in `add_question_views` never a page id (Anki media are named after it); build stops on a duplicate qid. `QuestionSpec(..., field_docs={"answer": "3-6 sentences ..."})` or `spec.doc(field_docs)` replaces the doc of single fields in a course round's prompt ("" drops a line). A round factory may return `None`: the round is then absent in that job. Several rounds with the same `after` run in the order they were added. The job apkg is written whenever the job has notes (generate questions, course views or `add_notes` notes). `index=fn(job)` returning `fn(project) -> str` adds an index to the system prompt; `in_full=False` keeps a round out of `full`. `kind="past_exams"` targets the past exams job for `add_round` (primer, index, `after` = "extract" | "merge" | "answer", in_full), `add_command`, `add_units`, `on_pages` (runs after the reports are loaded), `add_notes`, `on_build`; `add_max_questions`, `add_test_pages` and `add_question_views` are lecture-only. Hooks that write media may check `job.dry_run` (`deck --dry-run`).

Job helpers: `job.cfg`, `job.dir`, `job.word`, `job.pages`, `job.page_ids`, `job.multi`, `job.chapters`, `job.page_tags`, `job.anki_id`, `job.title()`, `job.localize(s)`, `job.arrange(q)`, `job.question_view(...)`, `job.format_registry` (every format with this job's settings: pass it to examprep renderers; `course.formats` is the same for the job opened last), `job.page_blocks(unit, heading)` (image + text blocks), `job.unit_head(unit)`, `job.neighbour_text(p, unit)`, `job.page_title(p, uid)`, `job.summary.view(p, uid)` (summary after context/review), `job.quiz.final_views(p)` (questions after review/dedup), `job.summary_primer`, `job.quiz_primer`, `job.course` (`course.dir`, `course.cfg`, `course.formats`, `course.jobs(kind)`).

## Past exams job (`job.json` `{"kind": "past_exams"}`, e.g. `jobs/PastExams`)

Units: the reports of the collection (default: the course's `past_exams` in `exam/`, so the job has no `input/`; ids `e2024-06-30`, `-2` for a second report of the same day, `r01..` without a date); after `merge` also one unit per cluster (unit id = the stored cluster id, e.g. `c1a2b3c4d5e`, see merge). `extract` → normalized questions with format, points, known options, the answers the report marks as correct (unverified), part/lecturer, verbatim quote (checked; extract depends on the report text, so a changed collection makes the shifted reports due). `merge` (one call) → clusters (topic, canonical, format, part, members; every question in exactly one). Cluster ids are stored with the merge (`c` + 10 hex digits); a re-merge keeps the id of the old cluster with the same canonical or the largest member overlap, so catalogue exam_refs and Anki guids survive it. `full` forces only the merge when the extracted questions changed (also after an empty merge), never the answers (cluster `dep` marks the changed ones). `answer` → the question in an allowed format with the answer the exam expects, verified against a compact index of all the course's page summaries (sibling lecture jobs), `refs` checked to exist, `covered: false` when no lecture covers it (general knowledge; run `reanswer` after more lectures are summarized). Output: `PastExamCatalogue.pdf` (topic by total frequency, then most asked first), `PastExams.md`, `past_exams.jsonl`, `<title>.apkg`; the course deck adds it as `<deck>::Past exams`.

## Course level

`deck`: one `.apkg` in `<Course>/output/` with a subdeck per job (`<deck>::<title>`; jobs in an optional group folder: `<deck>::<group>::<title>`) and `<deck>::Past exams` (same guids as the job decks, so importing both updates the same notes). `print`: `<Course>_Test.pdf` (past exam catalogue + every job's Test.pdf) and `<Course>_Summaries.pdf` from the built job outputs, with bookmarks. `jobs`: stored results and outputs of every job, also those whose folder (or group) starts with `_` (`_archive`, `_test`; marked "not in deck/print"). `deck`, `print`, the past exam lecture index and `course.jobs()` leave the `_` folders out. Course commands take the global options (`--backend`, `--model`, `--effort`, `--workers`, `--limit`, `--force`, `--dry-run`, `--api-key`, `--no-fallback`); a command with a third parameter gets a client (created on first use).
