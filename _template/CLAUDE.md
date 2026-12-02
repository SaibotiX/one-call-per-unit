# WORKFLOW NAME

> Workflow: [input kind] → [unit] → [deliverable], e.g. "PDF → one page → study summary PDF with figure explanations"

Briefing for the next session. Keep it current; delete the hints in [] and this paragraph once filled in. The general rules are in the root `CLAUDE.md` and `guides/` (two levels up after `cp -r _template tasks/<Name>`); only workflow-specific things go here. The line starting with "> Workflow:" is what Claude Code greps to find a matching workflow: keep it one line.

## Goal

[what the user wants; who uses the result and where it goes]

## Units

- Unit: [one page / note / row ...]; id: [how it is derived, stable]
- Input per job: `jobs/<NAME>/input/<file>` (never modified) - [format quirks found]
- `jobs/<NAME>/job.json`: [per-input settings, e.g. title, language]

## Rounds

| Round | Question | Model | Fields |
| --- | --- | --- | --- |
| `process` | [...] | [model and why] | result, quote, reason |
| `review` | [...] | [model and why] | verdict keep/edit, result, reason |

## Deliverable

- `jobs/<NAME>/output/<file>` - [format, where it goes, how it is imported/used]

## Decisions

- [rule and its reason (cost, model, scope, style ...)] - holds for every job until changed

## Jobs

| Job | Input | State |
| --- | --- | --- |
| `<NAME>` | [file, size] | [what ran, counts, failures, open points] |
