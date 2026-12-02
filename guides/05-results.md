# 05 · Results: build, changelog, preview, hand-over

## Build

- `build(project)` turns `input/` + `results/` into `output/`. **No API calls**, so it can be re-run any time a format detail changes, and it is the only thing that writes `output/`.
- Output formats follow the target exactly (column order, encoding, header lines, markup). If a target system will import the file, verify the format against that system (its library, a copy of the user's data, a headless render) instead of trusting documentation.
- Version the deliverable when it replaces something the user already uses (`...v3.txt`), move the superseded one to `archive/`.

## Changelog

- Every change the pipeline made, per unit: field, old, new, which round, the model's reason. `write_changelog()` in `unitpipe` writes `.md` (to read) and `.json` (for a preview page or tools).
- Also list what was flagged but **not** changed, and why. "0 open issues" is a result worth stating.

## Report to the user

After a run, in the chat, short:

- what ran (rounds, units, model, effort, time, failures),
- a results table with **counts** (kept / edited / replaced / dropped / flagged, per round),
- a few concrete examples of typical changes,
- what is open and what you recommend next,
- the paths of the deliverables. Do not paste the whole output into the chat; it is in the files.

## Preview page

When the output is something to look at (cards, summaries, a report, a diff), build a self-contained HTML preview by code (a script in the workflow's `tools/`) from the same view the build uses, and publish it as an Artifact. Useful parts: the rendered results, filters (changed / flagged / by round), old-vs-new diffs with reasons, and switches for settings. Store the artifact URL in the task's `CLAUDE.md` and republish to the same URL after changes.

## Applying results to the user's real data

If the results go into an app or a database the user lives in: write an apply tool with `--dry-run`, make it create a backup first, test it on a copy of the real data, and run it on the live data only after the user says so. Never assume the app is closed or the data is unchanged; check.

## Hand-over

Update the workflow's `CLAUDE.md` (its Jobs table for this job): what ran, the numbers, open points, the artifact URL; turn each decision into a rule with its reason in its Decisions section; keep how to run it and what the output files are current there too.
