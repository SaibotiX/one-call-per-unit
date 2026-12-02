# 00 · Workflows, jobs, files: where everything goes

## Workflow or job?

A **workflow** is a reusable kind of task: any folder under `tasks/` with a `pipeline.py` and a `CLAUDE.md` (`tasks/AnkiStarDict/`); folders starting with `_` are templates or data, not workflows (`_course/`). Related workflows can form a **collection** (`tasks/ExamPrep/<Course>/`, one workflow per course); the collection's shared code and its shared knowledge live at the collection root (`tasks/ExamPrep/examprep/`, `tasks/ExamPrep/CLAUDE.md`). A **job** is one input run through a workflow (`tasks/ExamPrep/<Course>/jobs/Lecture01/`). A new input is a new job, not a new folder.

## Jobs

Every job is one folder: `jobs/<Job>/` (`job.json`, `input/ results/ output/ logs/ cache/`). The `--job` name is the folder name (`--job Lecture01`).

- Name the job for its input, CamelCase, short: `Lecture01`, `Report2024`, `Grammar`; not `Anki-Grammar-final`. The workflow already says what is done to it.
- A rerun with changed settings is a sibling job (`Lecture01-v2`); finished comparison runs go to a `_` job (`_cmp-Lecture01`), so they are not taken for real jobs.
- **Groups are optional.** A workflow with many related jobs may group them: `jobs/<Group>/<Job>/`, `--job Group/Job` (a folder under `jobs/` without `job.json` or job subfolders is a group). Use a group only when the jobs clearly belong together (several inputs of one book or one client) and the flat list would get long; when unsure, ask.
- Code that needs a stable job name uses `job_id()` (`jobs/Lecture01` → `Lecture01`, grouped `jobs/Physics/Lecture01` → `Physics-Lecture01`), not `job.name`. Moving or renaming a job changes its `job_id`, and with it Anki guids and seeds: pin the guid base in `job.json` first (examprep: `anki_id`). `job_id()` is unique only within one workflow (two workflows can both have a `Lecture01`).

## Finding the workflow (before anything else)

1. Name the request as input kind → unit → deliverable (e.g. "PDF → page → MC questions").
2. List the workflows: `grep -rH --include=CLAUDE.md --exclude-dir='_*' "^> Workflow:" tasks/`; read the `CLAUDE.md` of any candidate (inside a collection also its root `CLAUDE.md`). List the jobs too (`find tasks -name jobs -type d -exec ls {} +`): the input may already have a job.
3. Then:
   - **Same workflow** (only the input differs): say which workflow you would reuse and what it produces, ask whether to run it as is or change something.
   - **Similar workflow** (same input kind, different question or output): name the closest one and ask: reuse it with an option (`job.json` setting or flag), or a new workflow built from it? Option when the rounds stay the same; new workflow when the rounds or the deliverable differ.
   - **Nothing matches:** `cp -r _template tasks/<WorkflowName>` (in a collection: its template, e.g. `tasks/ExamPrep/_course`). CamelCase, named for what it does, not for the input (`AnkiStarDict`, not `Grammar`); a course workflow is named for the course. Fill in its `CLAUDE.md` incl. the `> Workflow:` header.
4. Create the job: `python pipeline.py --job <Name> --new-job status`, put the inputs into `jobs/<Name>/input/`, fill `job.json`.
5. Reuse the `core/` loader for the input kind (`core/pdfpages.py` for PDFs, `core/apkg_read.py` for Anki decks). Write a new core loader when a second workflow needs the same input handling; the questions and outputs stay in the workflow.

Example workflows to read before building a similar one: `tasks/AnkiStarDict/` (Anki deck → note → StarDict dictionary), `tasks/ExamPrep/` (lecture PDF → page → summary, test and Anki deck; a collection with one workflow per course).

## Where files go (tidy up)

| What | Where |
| --- | --- |
| inputs the user dropped anywhere (root, some folder) | **moved** to `tasks/<Workflow>/jobs/<Job>/input/`, no copy left behind |
| an input that already belongs to another job (same PDF in two workflows) | **copied** into the new job's `input/`; every job stands on its own, this is not a stray duplicate |
| workflow code | `<workflow>/pipeline.py`, `<workflow>/tools/`; code shared by a collection at its root |
| data a workflow shares across its jobs (a course's exam files, combined outputs, workflow-level one-call rounds) | `<workflow>/exam/`, `output/`, `reference/`, `results/` |
| generated files | the job's `output/`, `cache/`, `logs/` |
| scratch work, previews for checking | the session scratchpad, never the root |

The root holds only the framework, `tasks/`, `.venv/` and `.api_key`. Before finishing, check the root and the workflow folder for strays (temporary files, duplicates, misplaced inputs, `__pycache__`) and clean them up. Look at a file before moving or deleting it; if it is not clearly yours or a duplicate, ask.

## Where knowledge goes

| What | Where |
| --- | --- |
| rules for every workflow, one line each | root `CLAUDE.md` (keep it minimal) |
| how and why, for every workflow | `guides/` |
| one workflow's rounds, fields, quirks, decisions | `<workflow>/CLAUDE.md` |
| what a collection's workflows share (code API, shared rounds, decisions) | the collection root `CLAUDE.md` (+ its code's README) |
| one job's state (what ran, numbers, open points) | the Jobs table in `<workflow>/CLAUDE.md` |
| per-workflow settings / per-input settings | e.g. `course.json` / `jobs/<Job>/job.json` |

Write each thing in exactly one place.

## Git

Committed: `LICENSE`, `README.md`, `CLAUDE.md`, `requirements.txt`, `core/`, `guides/`, `_template/` and each workflow's reusable part at any depth (`CLAUDE.md`, `pipeline.py`, `tools/`, `course.json`, a collection's shared code), so a fresh clone can rerun every workflow. Never committed: every `jobs/` under `tasks/` (inputs, results, outputs, logs, `job.json`), workflow-level `exam/`, `output/`, `reference/`, `results/`, `logs/`, `cache/`, `.venv/`, `.api_key`. The folder names `jobs`, `exam`, `output`, `reference`, `results`, `logs` and `cache` are ignored at any depth under `tasks/`: never give a code folder one of them. Commit and push only when the user explicitly asks.
