# one-call-per-unit

Big jobs on documents and data: split the input into **units**, ask Claude **one API call per unit per round**, check every answer in code, store it, build the deliverable from the stored answers. Claude Code writes and runs the pipelines; it does not do the units itself (exception: a handful the user wants answered right now in the chat).

## Start here

1. Find or create the workflow first: [guides/00-workflows.md](guides/00-workflows.md) (workflow vs job, where files and knowledge go).
2. Read the workflow's `CLAUDE.md` (inside a collection also the collection's root `CLAUDE.md`) before touching it.
3. The engine API: [core/README.md](core/README.md).

| Guide | When |
| --- | --- |
| [01-scoping](guides/01-scoping.md) | before writing code: unit, stable id, answer fields, deliverable, the brief |
| [02-prompts](guides/02-prompts.md) | writing primer, task, index and user message |
| [03-validation](guides/03-validation.md) | writing `check()` for a round |
| [04-rounds](guides/04-rounds.md) | chaining generate / review / final / decision rounds |
| [05-results](guides/05-results.md) | build, changelog, preview page, report, hand-over |
| [06-api](guides/06-api.md) | model per round, cost, running long jobs |

## Rules (details in the guides)

- A new input is a new job (`jobs/<Job>/`), not a new workflow; a new workflow starts as `cp -r _template tasks/<Name>`.
- Before building, give the user a short brief (what is produced, calls, cost, open questions with defaults) and wait for the go.
- Unit ids are stable across runs, never a counter over the processed items.
- Every answer is JSON from a schema; whatever code can verify is checked in `check()`, taste goes to a review round.
- Deterministic work (split, merge, format, sort, dedupe) happens in code, never in a prompt.
- `build()` makes no API calls and is the only thing that writes `output/`.
- Pilot on `--limit 3`, then 20-30 units, before a full run; say the rough cost of a large run the user did not ask for.
- Long runs go to the background with a log in the job's `logs/`; a re-run continues where it stopped.
- `core/` is shared by every workflow: keep it backward compatible, workflow logic stays in `pipeline.py`.
- Each fact is written in exactly one place: rules here, how and why in `guides/`, workflow details and job state in the workflow's `CLAUDE.md`.
- Keep the root clean: only the framework, `tasks/`, `.venv/` and `.api_key`; scratch work goes to the session scratchpad.
- Changes to the user's real data (an app, a database) only via an apply tool with `--dry-run` and a backup, run live only after the user says so.
- Git: job data is never committed (`.gitignore`); commit and push only when the user asks.

## Setup

One `.venv` at the root for all workflows (`pip install -r requirements.txt`). API key: `--api-key`, `$ANTHROPIC_API_KEY` or `.api_key` at the root; or `--backend cli` to run on the Claude Code login.
