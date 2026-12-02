# core/unitpipe.py

The engine. A workflow's `pipeline.py` imports it like this (as `_template/pipeline.py` does; works at any depth under `tasks/`):

```python
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = next(p for p in HERE.parents if (p / "core" / "unitpipe.py").exists())
sys.path.insert(0, str(ROOT / "core"))
from unitpipe import Unit, Round, Project, write_changelog, must_contain
```

## Pieces

| Name | What |
| --- | --- |
| `Unit(id, data, label)` | one unit; `id` stable across runs, `data` anything the prompts need |
| `Round(name, task, schema, user, check=None, select=None, prepare=None, summary=None, effort="", model="", optional=False, with_index=True, depends=None)` | one question asked of every unit; `model` = `HAIKU` / `SONNET` / `OPUS`; `optional=True` = `all` skips it unless `--with <name>`; `depends(project, unit)` = what the answer is built from besides the unit (e.g. the answer a review checks): a unit whose `depends` changed is due again |
| `project.active(args, names=None)` | `names` (default `order`) minus the optional rounds not switched on; use it in a `full` command |
| `pick_model(args, default)` | model for an extra command's own `Caller`: `--model` if given, else `default` |
| `user(project, unit, ctx) -> str \| list[block]` | the user message; a list of content blocks for PDFs/images |
| `check(project, unit, data, ctx) -> list[str]` | problems with the answer (empty = ok); sent back to the model |
| `select(project) -> list[id]` | which units the round applies to (default: all) |
| `prepare(project, todo_ids) -> dict` | shared context computed once before the round (`ctx`) |
| `summary(unit, data) -> str` | text for the progress line |
| `Project(folder, units, primer, rounds, build=None, order=None, index=None, description="")` | the task |
| `project.result(round, id)` | stored answer of a unit in a round, or `None` |
| `project.stores[round].meta(id)` | the stored line without the answer (`prompt`, `dep`, `time`, `model` ...) |
| `project.prompt_version(round)`, `project.stale(round)`, `project.dep_changed(round, id)`, `project.old_shape(round, id)` | prompt version (hash of system prompt + schema + model); stored answers made with another/unknown version or from changed/unknown `depends`; `True`/`False`/`None` (unknown: stored before the round had `depends`); the stored answer lacks a field the schema now requires (such a unit is due again without `--force`) |
| `project.run_round(name, args, client, ids=None, force=None)` | run a round (also on a subset, for fix loops) |
| `project.cli(extra_commands={"resolve": fn})` | the command line; `fn(project, args, client)` for task-specific orchestration |
| `write_changelog(path.md, entries)` | `.md` + `.json` changelog from `{unit, field, old, new, source, reason}`, optional `label` (readable heading) |
| `must_contain(text, part, what)` | typical verbatim-quote check |

## Store format

`results/<round>.jsonl`, one line per finished unit: `{"id": ..., "result": {...the model's JSON...}, "tokens": {...}, "attempts": 1, "model": ..., "effort": ..., "prompt": ..., "time": ...}`; when `attempts` > 1, `"retries": [[problems of attempt 1], ...]` says what the code checks rejected. `prompt` is the prompt version the answer was made with (a line without it counts as stale); rounds with `depends` also store `"dep"`, the hash of what the answer was built from. Later lines for the same id win (a `--force` re-run appends). Deleting a line redoes that unit.

## Commands

`run <round>`, `all` (rounds in `order`, optional ones only with `--with`, then build), `build` (with `--dry-run`: writes nothing), `status` (done, stale), plus `extra_commands` (an extra command named `all` replaces the built-in one). Global options go **before** the command: `--model (forces one model for all rounds) --with ROUND (run an optional round, repeatable) --effort --workers --limit --id --force --stale (also redo stale answers) --dry-run --api-key --no-fallback`. `run <round>` always runs the named round, optional or not. `--dry-run` prints the prompts of the first unit to do, else of the round's first unit; with `--id X` it prints X's, also when X already has a stored answer.

## When calls fail

A failed unit (error, refusal, 3 answers rejected by the checks) is listed and stays due; the other units go on.

- A command that ends with failed or not-run units exits with status 1 (after `build`), so a background run or a chain of jobs (`a && b`) does not pass as done.
- 10 failures in a row (`STOP_AFTER`) stop the round: nothing gets through any more (usage limit, no network, no credit). Calls already running are awaited and stored, the rest is not started, later rounds are not started either (`Project.stopped`); `build` still runs. Re-run the same command to continue.
- `results/<round>.jsonl` with a damaged line (a run killed while writing, a full disk): the line is ignored with a warning and its unit is due again; the next answer starts on a new line.
- `--backend cli` tries a failed call three times (10 s, 60 s apart); the API backend has the SDK's retries.
- `pdfpages.page_blocks` sends a page PNG over 3.6 MB as JPEG (API limit: 5 MB per image); the cache keeps the PNG.

## Backend: API key or claude.ai login

`--backend api` (default) calls the Anthropic API with the key. `--backend cli` runs every call through the local Claude Code CLI (`claude -p`, `core/claude_cli.py`) on the user's claude.ai login (subscription, no API billing): same system prompt, content blocks (images included, via stream-json), JSON schema, effort and model; no tools, an empty temp dir as cwd (no CLAUDE.md or memory leaks in), `ANTHROPIC_API_KEY` removed from its environment. Retries fold the failed answer and the check feedback into one user message. Results are stored exactly as with the API, so the two backends can be mixed within a job. Limits: the subscription's usage limits instead of money; ~1 min per page call; no server-side refusal fallback.

## Jobs

`pick_job(workflow_dir)` strips `--job NAME` / `--new-job` from argv and returns `(workflow_dir/jobs/NAME, rest)`; the job folder is then the `Project` folder (`results/`, `output/` live inside it). Without `--job` the only job is used; several jobs → it lists them and exits (also for `--help`: give `--job` to see the commands); an unknown job is an error unless `--new-job` is given. Jobs are flat (`jobs/<Job>/`); a folder under `jobs/` without `job.json` or job subfolders is an optional group (`jobs/<Group>/<Job>/`, `--job Group/Job`), which `list_jobs` searches. `job_id(job)` = path below `jobs/` joined by `-` (`Lecture01`, grouped `Physics-Lecture01`): use it, not `job.name`, for anything that must stay stable or unique (Anki guids, seeds). It is unique within one workflow only (prefix the workflow name for ids shared across workflows, as examprep's `anki_id` does) and changes when the job is moved or renamed (guide 00). `load_job_config(job, defaults)` reads the job's `job.json`. A pipeline that does not call `pick_job` passes any folder to `Project` (e.g. its own: `input/`, `results/`, `output/` next to `pipeline.py`).

## pdfpages.py

`find_pdf(input_dir)`, `load_pdf_units(pdf, cache_dir, dpi=150, label="Page")` → units `p01..`, data `{page, text, title, png, n_images, n_drawings}`; `page_blocks(unit, heading)` → image + text content blocks; `neighbour_text(ids, units, uid)`. Needs `pymupdf`.

Changing the engine affects every workflow: keep it backward compatible, workflow-specific logic stays in `pipeline.py`.

## apkg_read.py

`Apkg(path, cache_dir)` reads an Anki 2.1.50+ `.apkg` without Anki (zstd `collection.anki21b`, protobuf media map; a legacy package is refused): `notetypes()`, `field_names(mid)`, `notes(notetype)` → dicts field → raw html plus `_id _guid _tags _due _deck`, `media_bytes(name)`, `extract_media(name, dest)`. Needs `zstandard`. Used by AnkiStarDict.
