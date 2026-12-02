# 06 · API settings, cost, running

What `core/unitpipe.py` does on every call, and why. Check the current Claude API documentation before changing these; model ids and beta names move.

| Setting | Value | Why |
| --- | --- | --- |
| Model | per round (`Round.model`), see below; `--model` forces one for all rounds | pay for judgment only where a round needs it |
| Effort | `high` (`--effort`), `max` per round (`Round.effort`) for single hard decisions | high is enough for most rounds; max for disputed units |
| Output | `output_config.format = json_schema` | the answer is always parseable; code reads fields, not prose |
| Streaming | always, `max_tokens` 64000 | long thinking at high/max effort would hit the HTTP timeout otherwise |
| Caching | `cache_control: ephemeral` on the system block | primer + task + index is identical for every unit of a round |
| Fallback | beta `server-side-fallback-2026-07-01`, `fallbacks="default"` (off for Haiku automatically, `--no-fallback`) | a refusal is re-run on the recommended fallback model inside the same call |
| Retries | SDK `max_retries=5` for overload/rate limits; 3 validation attempts in the engine | transient errors never lose a unit; invalid answers get corrected |
| Workers | 8 (`--workers`) | a few hundred units per round in minutes, usually without rate-limit trouble |

## Choosing the model

Claude Code picks the model for every round when writing `pipeline.py` and notes the reason in the workflow's `CLAUDE.md`. Prices per 1M tokens in/out: Haiku 5.5 $0.10/$0.50, Sonnet 5.5 $2/$10, Opus 5.5 $4/$20.

| Model | Use for | Examples |
| --- | --- | --- |
| `HAIKU` | mechanical work whose answer code can check fully: extract, classify into fixed labels, reformat, tag, translate short fields | pull fields from a form page, tag a note's language, split a row into columns |
| `SONNET` | first drafts that a later Opus round reviews, when the draft was measured as good enough; reformatting and short descriptions | rewrite a field with given context, describe a photo in one line |
| `OPUS` | the quality gate and hard judgment: review/verdict rounds, content the user learns from or acts on without a review, cross-unit decisions, single synthesis calls | page summaries with figures, exam questions, review against the source, dedup over all units, overview |

- A reviewer is never weaker than the round it reviews; a round with no review after it gets Opus unless code checks everything.
- For content the user learns from (e.g. lecture summaries), Sonnet drafts + an Opus review tend to miss points, and all-Opus **without** a review can be cheaper than both while keeping the quality; this is why `tasks/ExamPrep` runs every round on Opus with the review optional (guide 04). Default for PDF-page workflows: Opus everywhere; Sonnet only after a comparison (blind judge) on the same pages.
- Haiku has no refusal fallback; do not use it on material likely to hit a safety classifier.
- Unsure, or the user said cost does not matter: Opus. When a round is large (hundreds of units) and a cheaper model is plausible, compare it on a `--limit` sample with `--model` before committing.
- Changing a round's model does not redo stored units; use `--force` for that.

## Cost

- Tokens are printed per round (`input`, `output`, `cache_read`, `cache_creation`) and stored per unit in the result line (`tokens`). Use a `--limit 3` run to estimate a full run: tokens per unit × units.
- Before an expensive run the user did not explicitly ask for, say roughly how many calls and tokens it will take. If the user has said cost does not matter, note it in the task's `CLAUDE.md` and stop asking.

## Running

- Long runs: run in the background, logging into the job's `logs/` (`python pipeline.py --job J all 2>&1 | tee jobs/J/logs/all.log`), and report when it is done.
- Ctrl-C is safe: every finished unit is already stored. Re-run the same command to continue.
- Failures are listed at the end of a round; re-running the round retries exactly those.
- `status` shows done / total per round, and how many stored answers are **stale**: made with another prompt version (system prompt + schema + model), or before versions were stored. Stale answers that still pass the checks are kept by a normal run; `--stale` redoes exactly them. An answer that lacks a field of today's schema is due again without any flag. After a prompt change, redo the stale answers before showing the user a sample: otherwise the sample was not written by the prompts being reviewed.
- Pilot before the full run: 3 units show that the round works, not how often it retries. Run 20-30 units spread over the input and read the retry rate (`attempt 2` lines) before starting thousands of calls.
- Python environment: one `.venv` at the apex (all workflows); `anthropic` is the only engine (`pymupdf` for `pdfpages`) dependency. Scripts resolve paths from their own location, so they work from any directory.
- Exception to "Claude Code does not do the units itself": a handful of units the user wants answered right now in the chat.
