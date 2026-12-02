# 04 · Rounds: generate, review, agree, decide

A **round** asks one question of every unit (or of a selected subset) and has its own store `results/<round>.jsonl`. Small tasks need one round. When quality matters, chain rounds; each later round sees the results of the earlier ones.

## The pattern

| Stage | Question | Typical answer fields |
| --- | --- | --- |
| **generate / extract** | produce the thing for this unit | the content fields |
| **audit** (one round per aspect) | is field X correct / clear / in scope? | `verdict` keep·fix, new text, `issues[]`, `severity`, `reason` |
| **review** of generated content | is each item natural, correct, on target, not a duplicate? | per item: `verdict` keep·edit·replace·drop, new item, `reason` |
| **final** | do all fields of this unit agree with each other? | `consistent`, `issues[]`, small `patches[]`, flags for other rounds |
| **decision layer** | settle what the earlier rounds deliberately left open | `action`, the result, `reason` |

- **One aspect per audit round.** "Is the title right?" and "is the rule right?" belong in separate rounds with separate prompts; a single "check everything" prompt is weaker. The final check is the exception: its job is precisely the whole unit at once.
- **The view:** a function that combines the original unit with every stored round result (in order) into the current state. User messages and `build()` both use it, so they always agree.
- **A review belongs to the answer it reviewed:** give the review round `depends=lambda p, u: p.result("<round>", u.id)`. The engine stores a hash of it; when the first round's answer changes, the unit is due for review again and the view must not apply the old review (`project.dep_changed`). Without it a stale edit silently overrides a re-run answer.
- **Fix loop:** when the final check flags items, re-run the responsible round on just those units (`run_round(name, args, client, ids=flagged, force=True)`), then the final check again on them.
- **Cross-unit consistency** (duplicates, contradictions between units): detect by code over all stored results, then re-run the review on the affected units with "these are already used elsewhere" in the user message. Repeat a few passes until clean; report what is left.
- **Decision layer:** audits should not silently delete or rewrite protected content (the original text, things with side effects such as recorded audio). They *flag*; a dedicated decision round per kind of flag then decides with full context (both duplicates side by side, the finding quoted) and records `action` + `reason`. Units on which passes disagree get re-decided **from scratch at effort `max`**, one at a time, with `--id`.
- **Rounds with a different unit:** pairs, groups or chapters are fine; give them stable ids.
- **Select functions:** a round's `select(project)` returns which units it applies to (only flagged units, only units with content). `status` reports progress against that selection.

## A review round has to earn its place

A review costs about as much as the round it checks (40-50 % of a job). Measure it on the first real jobs: share of units changed, what the edits were, how many were real factual errors (count them from the stored `issues`; `build` prints the edit count). Then:

- **Changes fewer than ~20 % of units and catches no real error** → its lessons go into the first prompt (as rules) and into code checks (whatever is measurable, e.g. option length), and the round is switched off by default: `Round(..., optional=True)`, run only with `--with <name>`. Record the numbers in the workflow's `CLAUDE.md` so the decision can be revisited.
- **Catches real errors or rewrites a good share** → keep it; then the first round can be a cheaper model.
- Example: `tasks/ExamPrep` keeps its summary and quiz reviews optional (`--with review_summary`), because they change few pages and rarely find a factual error. Other workflows: keep the review until measured.
- **Re-measuring after the lessons moved into the prompt:** the review shares the primer, so its bar rises with the new rules and its raw edit rate is not comparable to the baseline; it can edit more units than before while finding no factual error. Read every edit by hand first: sort it into real error / stricter standard / false positive, and give the review exactly the input the first round had (a review that sees less than the round it checks produces false positives). A blind judge on the same units (old final vs new first round) settles the quality question when the edit list does not.
- Cold cache: the first run of a new prompt writes the cache for every round; compare costs on cache reads, not on the first run.

## Orchestration

- `all` runs `Project.order` and builds. Task-specific orchestration (fix loops, dedup passes, a "resolve" command) goes into `extra_commands` in `pipeline.py`.
- Never rely on the order in which parallel units finish; each unit reads only stored results of *earlier* rounds (or the code-built index).
- Re-doing a single unit: `python pipeline.py --id U --force run <round>` (global options come before the subcommand). Later lines in the store win, so the old answer stays on file but is superseded.
