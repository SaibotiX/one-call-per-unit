#!/usr/bin/env python3
"""
WORKFLOW NAME - one Claude call per UNIT.      <- fill in

A workflow folder is reusable: every input (document, deck, export ...) is one job in jobs/<NAME>/
with its own input/ results/ output/ logs/ cache/ and an optional job.json.

Units:   ... (where they come from, what the id is)
Rounds:  process -> review
Output:  jobs/<NAME>/output/results.md, results.jsonl, changelog.md

  python pipeline.py --job NAME --new-job status    # create a job, then put the inputs into its input/
  python pipeline.py --job NAME --dry-run run process
  python pipeline.py --job NAME --limit 3 run process
  python pipeline.py --job NAME all
  python pipeline.py --job NAME status | build
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = next(p for p in HERE.parents if (p / "core" / "unitpipe.py").exists())   # works from tasks/<X>/ and _template/
sys.path.insert(0, str(ROOT / "core"))
from unitpipe import HAIKU, OPUS, SONNET, Project, Round, Unit, load_job_config, must_contain, pick_job, write_changelog  # noqa: E402

JOB, ARGV = pick_job(HERE)                  # --job NAME -> jobs/NAME/ (the only job if there is just one)
CFG = load_job_config(JOB, {})             # jobs/NAME/job.json: per-input settings (title, language ...)
INPUT = JOB / "input"
# For PDFs (one unit per page, rendered PNG + text): from pdfpages import find_pdf, load_pdf_units, page_blocks


# ---------------------------------------------------------------------------
# 1. Units - replace with the real loader (pages of a PDF, rows of a table, files of a folder ...)
# ---------------------------------------------------------------------------
def load_units() -> list[Unit]:
    units = []
    src = INPUT / "units.jsonl"
    if not src.exists():
        raise SystemExit(f"no units.jsonl in {INPUT} - put the inputs there (one JSON object per line with \"id\")")
    for line in src.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            units.append(Unit(id=d["id"], data=d, label=d.get("label", d["id"])))
    return units


# ---------------------------------------------------------------------------
# 2. Prompts (guides/02-prompts.md)
# ---------------------------------------------------------------------------
PRIMER = """You are <the expert for this job>. You work on <what the collection is>, one unit at a time.
A unit has: <fields as the model sees them>.
Conventions: <notation, terminology, how units are referred to>."""

TASK_PROCESS = """Task: <produce / extract / judge> for ONE unit.
- <criterion 1, concrete>
- <criterion 2, with a correct and an incorrect example if the format is strict>
Fields: result = ...; quote = a short verbatim excerpt of the unit's text that supports the result; reason = one line."""

SCHEMA_PROCESS = {
    "type": "object",
    "properties": {
        "result": {"type": "string"},
        "quote": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["result", "quote", "reason"],
    "additionalProperties": False,
}

TASK_REVIEW = """Task: review the result written for ONE unit. Is it correct, complete, faithful to the unit and in the requested form?
verdict "keep" when it is fine (return it unchanged), "edit" with the corrected result otherwise. reason: one line."""

SCHEMA_REVIEW = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["keep", "edit"]},
        "result": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "result", "reason"],
    "additionalProperties": False,
}


def index(p: Project) -> str:
    """Compact list of every unit, appended to the (cached) system prompt. Return "" if not useful."""
    return "Index of all units:\n" + "\n".join(f"{u}\t{p.units[u].label}" for u in p.ids)


# ---------------------------------------------------------------------------
# 3. View: original unit + stored results (used by prompts and build alike)
# ---------------------------------------------------------------------------
def current(p: Project, uid: str) -> dict[str, Any]:
    u = p.units[uid]
    out: dict[str, Any] = {"id": uid, "label": u.label, "text": u.data["text"], "changes": []}
    if r := p.result("process", uid):
        out["result"] = r["result"]
    if (rv := p.result("review", uid)) and rv["verdict"] == "edit" and rv["result"] != out.get("result"):
        out["changes"].append({"unit": uid, "field": "result", "old": out.get("result"), "new": rv["result"],
                               "source": "review", "reason": rv["reason"]})
        out["result"] = rv["result"]
    return out


# ---------------------------------------------------------------------------
# 4. User messages and checks (guides/03-validation.md)
# ---------------------------------------------------------------------------
def user_process(p: Project, u: Unit, ctx: dict[str, Any]) -> str:
    return f"Unit {u.id} ({u.label})\n\nText:\n{u.data['text']}"


def check_process(p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    problems = must_contain(u.data["text"], d["quote"], "quote")
    if not d["result"].strip():
        problems.append("result is empty")
    return problems


def user_review(p: Project, u: Unit, ctx: dict[str, Any]) -> str:
    v = current(p, u.id)
    return f"Unit {u.id} ({u.label})\n\nText:\n{v['text']}\n\nResult to review:\n{v.get('result', '')}"


def check_review(p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    if d["verdict"] == "edit" and d["result"].strip() == (p.result("process", u.id) or {}).get("result", "").strip():
        return ["verdict is 'edit' but the result is unchanged - return 'keep' or a real correction"]
    return []


ROUNDS = [
    Round("process", TASK_PROCESS, SCHEMA_PROCESS, user_process, check_process, model=SONNET,  # <why this model>
          summary=lambda u, d: d["result"]),
    # Keep the review until measured on a real job; if it changes < ~20 % of units and catches no real error,
    # move its lessons into TASK_PROCESS / check_process and add optional=True (guides/04-rounds.md).
    Round("review", TASK_REVIEW, SCHEMA_REVIEW, user_review, check_review, model=OPUS,
          select=lambda p: [u for u in p.ids if p.result("process", u)],
          summary=lambda u, d: d["verdict"] + ("" if d["verdict"] == "keep" else f": {d['reason']}")),
]


# ---------------------------------------------------------------------------
# 5. Build: results -> output/, no API calls (guides/05-results.md)
# ---------------------------------------------------------------------------
def build(p: Project) -> None:
    views = [current(p, u) for u in p.ids]
    with (p.output_dir / "results.jsonl").open("w", encoding="utf-8") as f:
        for v in views:
            f.write(json.dumps({k: v.get(k) for k in ("id", "label", "result")}, ensure_ascii=False) + "\n")
    md = ["# Results", ""]
    for v in views:
        md += [f"## {v['label']}", "", v.get("result", "*(not processed yet)*"), ""]
    (p.output_dir / "results.md").write_text("\n".join(md), encoding="utf-8")
    changes = [c for v in views for c in v["changes"]]
    write_changelog(p.output_dir / "changelog.md", changes)
    missing = sum(1 for v in views if "result" not in v)
    print(f"build: {len(views)} units, {len(changes)} change(s) by review, {missing} without a result -> {p.output_dir}/")


if __name__ == "__main__":
    Project(JOB, load_units(), PRIMER, ROUNDS, build=build, index=index, description=__doc__).cli(ARGV)
