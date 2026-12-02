# 02 · Prompts: primer, task, index, user message

The system prompt is built as **primer + round task + index** and is the same for every unit of a round, so it is cached (`cache_control` on the system block). Everything unit-specific goes into the user message.

## Primer (shared by all rounds of a task)

- Who the model is (the expert you would hire for this job) and what the whole collection is.
- The fields/structure of a unit as the model will see them, with house conventions (notation, terminology, how units are referred to: `N12`, `p. 12`).
- What the model must not do in general (e.g. "never romaji", "keep the source's terminology", "the original text is changed as little as possible").

## Task (one per round)

- Starts with `Task: ... ONE <unit>.` and says what to judge or produce, and against what.
- Lists the **criteria** concretely, with a correct and an incorrect example where the format is strict. Vague criteria give vague results; format rules with `Correct:` / `Incorrect:` lines (e.g. for ruby/furigana markup) bring format errors close to zero.
- Says what each schema field means, including what to return when nothing is wrong (`verdict: "keep"`, the unchanged text, an empty list). Make "no change" an easy, legal answer, or the model will invent changes.
- Says how long things should be (characters, sentences, bullets).
- Reusable rule blocks (format rules, quality rules) are constants concatenated into several tasks.

## Index (optional, shared context)

- A compact list of **all** units (`id · label · one key attribute`) appended to the system prompt. It lets one call see the whole collection: refer to other units, spot duplicates, stay consistent.
- Keep it short per line; it is cached, so its size costs once per round (per cache window), not per call.

## User message (per unit)

- The unit's current state: original fields **plus the results of earlier rounds** (the "view"). Label every part clearly (`Question: ...`, `Page 12 text: ...`).
- Context the unit needs: neighbours, sibling units, things other units already use (`Sentences other notes already use with this form - do not repeat them: ...`).
- For PDFs, images and other binary input, the user message can be a list of content blocks (`{"type": "document", ...}`, `{"type": "image", ...}`) followed by a text block; `unitpipe` accepts both.
- When a round fixes something an earlier round flagged, **quote the finding** in the user message.

## Check with `--dry-run`

`python pipeline.py --dry-run run <round>` prints the full system prompt and one user message. Read it as if you were the model: is everything needed there, labelled, and nothing contradictory?
