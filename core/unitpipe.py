#!/usr/bin/env python3
"""
unitpipe - the reusable engine of one-call-per-unit.

A workflow folder (tasks/<Workflow>/) writes a small `pipeline.py` that
  1. loads its units           (pages, notes, rows, files ... each with a stable id),
  2. declares its rounds       (task prompt + JSON schema + user-message builder + code checks),
  3. writes a build step       (stored results -> output files, no API calls),
and hands them to `Project.cli()`. The engine provides everything else:

  - one structured-output call per unit (JSON schema), streamed, cached system prompt,
    server-side refusal fallback, SDK retries on overload/rate limits
  - validation by code; failed answers are sent back with the problems (max 3 attempts)
  - one JSONL store per round in results/<round>.jsonl, appended after every unit:
    interrupt any time, re-run resumes; --force / --id / --limit / --dry-run
  - parallel workers, progress line per unit, token totals, failure list
  - commands: run <round>, all, build, status; optional rounds (e.g. a review that did not earn its
    place by default) run in `all` only with --with <round>; an extra command may replace `all`
  - every stored answer carries its prompt version (hash of system prompt + schema + model) and, for rounds
    with `depends`, a hash of what it was built from: `status` counts the stale ones, `--stale` redoes them,
    and a changed `depends` or a stored answer that lacks a field the schema now requires makes the unit due again

Nothing here is task specific. See ../guides/ for the reasoning behind every rule.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

APEX = Path(__file__).resolve().parent.parent          # repository root
HAIKU, SONNET, OPUS = "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"
DEFAULT_MODEL = OPUS                                   # only for a round that names no model (guides/06-api.md)
DEFAULT_EFFORT = "high"
STOP_AFTER = 10                                        # failures in a row that stop a round (see run_round)
FALLBACK_BETA = "server-side-fallback-2026-07-01"


# ---------------------------------------------------------------------------
# Units and rounds
# ---------------------------------------------------------------------------
@dataclass
class Unit:
    id: str                                   # stable across runs (page number, guid, file name, row key)
    data: dict[str, Any] = field(default_factory=dict)
    label: str = ""                           # short human label for progress lines

    def __post_init__(self) -> None:
        self.label = self.label or self.id


Content = str | list[dict[str, Any]]          # a user message: plain text or content blocks (text/image/document)


@dataclass
class Round:
    name: str
    task: str                                             # task part of the system prompt
    schema: dict[str, Any]                                # JSON schema of the answer
    user: Callable[["Project", Unit, dict[str, Any]], Content]
    check: Callable[["Project", Unit, dict[str, Any], dict[str, Any]], list[str]] | None = None
    select: Callable[["Project"], list[str]] | None = None   # default unit ids (else: all units)
    prepare: Callable[["Project", list[str]], dict[str, Any]] | None = None   # shared ctx before the run
    summary: Callable[[Unit, dict[str, Any]], str] | None = None              # progress line text
    effort: str = ""                                      # override of --effort (e.g. "max" for disputes)
    model: str = ""                                       # HAIKU / SONNET / OPUS, chosen per round; --model overrides
    optional: bool = False                                # skipped by `all` unless `--with <name>` (guides/04-rounds.md)
    with_index: bool = True                               # append Project.index() to the system prompt
    max_tokens: int = 64000
    # what the answer is built from besides the unit itself (e.g. an earlier round's answer it reviews); stored as a
    # hash with the answer, and a unit whose `depends` changed is due again (also without --force)
    depends: Callable[["Project", Unit], Any] | None = None


def short_hash(value: Any) -> str:
    """Stable 10-character hash of a string or JSON-like value (prompt versions, `depends`)."""
    s = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------------------
# Result store: one JSON line per unit and round
# ---------------------------------------------------------------------------
class Store:
    """results/<round>.jsonl. Later lines win, so a --force re-run simply appends."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data: dict[str, dict[str, Any]] = {}
        self._newline = False                 # the file ends in a partial line: start the next one on a new line
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="replace")
            self._newline = bool(text) and not text.endswith("\n")
            for n, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    try:
                        d = json.loads(line)
                        self.data[d["id"]] = d
                    except (json.JSONDecodeError, KeyError, TypeError):
                        # a run killed while writing, or a full disk: that unit simply counts as not done
                        print(f"WARNING: {path.parent.name}/{path.name} line {n} is damaged (cut-off write?) - "
                              "ignored, its unit is due again", file=sys.stderr)

    def __contains__(self, uid: str) -> bool:
        return uid in self.data

    def __len__(self) -> int:
        return len(self.data)

    def result(self, uid: str) -> dict[str, Any] | None:
        d = self.data.get(uid)
        return d["result"] if d else None

    def meta(self, uid: str) -> dict[str, Any]:
        """The stored line without the answer: tokens, attempts, model, effort, prompt, dep, time (a line has only the keys that applied when it was stored)."""
        return {k: v for k, v in self.data.get(uid, {}).items() if k != "result"}

    def add(self, uid: str, result: dict[str, Any], meta: dict[str, Any]) -> None:
        d = {"id": uid, "result": result, **meta, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
        with self.lock:
            self.data[uid] = d
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(("\n" if self._newline else "") + json.dumps(d, ensure_ascii=False) + "\n")
            self._newline = False

    def compact(self) -> None:
        """Rewrite the file with only the latest line per unit (optional housekeeping)."""
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in self.data.values()), encoding="utf-8")
            tmp.replace(self.path)
            self._newline = False


# ---------------------------------------------------------------------------
# Claude calls
# ---------------------------------------------------------------------------
def pick_model(args: argparse.Namespace, round_model: str = "") -> str:
    """--model (forced, e.g. for a comparison run) > the round's own choice > DEFAULT_MODEL."""
    return args.model or round_model or DEFAULT_MODEL


class Caller:
    def __init__(self, client: Any, model: str, effort: str, use_fallback: bool, max_attempts: int = 3):
        self.client, self.model, self.effort = client, model, effort
        # Haiku has no server-side refusal fallback
        self.use_fallback, self.max_attempts = use_fallback and "haiku" not in model, max_attempts

    def _call(self, system: str, messages: list[dict[str, Any]], schema: dict[str, Any], max_tokens: int) -> Any:
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=max_tokens,       # streamed, so a large budget is safe; thinking counts against it
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
        )
        if self.use_fallback:
            # If a safety classifier declines, the API re-runs the request on the recommended fallback model.
            with self.client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kwargs) as s:
                return s.get_final_message()
        with self.client.messages.stream(**kwargs) as s:
            return s.get_final_message()

    def run(self, system: str, user: Content, schema: dict[str, Any], check: Callable[[dict[str, Any]], list[str]],
            max_tokens: int) -> tuple[dict[str, Any], dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
        usage: Counter[str] = Counter()
        problems: list[str] = []
        retries: list[list[str]] = []                 # the problems of every failed attempt, stored with the result
        for attempt in range(1, self.max_attempts + 1):
            resp = self._call(system, messages, schema, max_tokens)
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                usage[k] += getattr(resp.usage, k, 0) or 0
            if resp.stop_reason == "refusal":
                raise RuntimeError(f"model refused (category={getattr(getattr(resp, 'stop_details', None), 'category', None)})")
            if resp.stop_reason == "max_tokens":
                raise RuntimeError("response hit max_tokens")
            text = next((b.text for b in resp.content if b.type == "text"), "")
            try:
                data = json.loads(text)
                problems = check(data)
            except (json.JSONDecodeError, KeyError, TypeError, AttributeError, ValueError) as e:
                data, problems = {}, [f"response was not valid JSON for the schema: {e}"]
            if not problems:
                meta = {"tokens": dict(usage), "attempts": attempt, "model": getattr(resp, "model", self.model),
                        "effort": self.effort}
                return data, ({**meta, "retries": retries} if retries else meta)
            retries.append(problems)
            if attempt < self.max_attempts:
                messages = messages + [
                    {"role": "assistant", "content": text or "(empty)"},
                    {"role": "user", "content": "Your previous answer failed validation:\n- " + "\n- ".join(problems)
                     + "\n\nReturn the full corrected JSON that satisfies every rule."}]
        raise RuntimeError("validation failed after retries: " + " | ".join(problems))


class _NotStarted(Exception):
    """A unit whose call was not made because its round was stopped (Project.run_round)."""


def resolve_api_key(arg: str | None, folder: Path) -> str | None:
    """--api-key, else $ANTHROPIC_API_KEY, else the nearest .api_key from `folder` (the job folder) up to the repository
    root (job, workflow, tasks/, root), else prompt."""
    if arg:
        return arg
    if os.environ.get("ANTHROPIC_API_KEY"):
        return None                                   # the SDK reads it itself
    folder = Path(folder).resolve()
    dirs = [d for d in (folder, *folder.parents) if d == APEX or APEX in d.parents] or [APEX]
    for p in (d / ".api_key" for d in dirs):
        if p.exists() and p.read_text(encoding="utf-8").strip():
            return p.read_text(encoding="utf-8").strip()
    if sys.stdin.isatty():
        return getpass.getpass("Anthropic API key (input hidden): ").strip() or None
    return None


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------
def _truncate(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


class Project:
    def __init__(self, folder: Path | str, units: list[Unit], primer: str, rounds: list[Round],
                 build: Callable[["Project"], None] | None = None,
                 order: list[str] | None = None,
                 index: Callable[["Project"], str] | None = None,
                 description: str = ""):
        self.folder = Path(folder).resolve()
        self.results_dir = self.folder / "results"
        self.output_dir = self.folder / "output"
        self.units = {u.id: u for u in units}
        if len(self.units) != len(units):
            raise ValueError("unit ids are not unique")
        self.ids = [u.id for u in units]
        self.primer = primer
        self.rounds = {r.name: r for r in rounds}
        self.order = order or [r.name for r in rounds]        # what `all` runs
        self._build = build
        self._index = index
        self.description = description
        self.stores = {r.name: Store(self.results_dir / f"{r.name}.jsonl") for r in rounds}
        self.failed = 0                       # units that failed or were not run in this process (exit status 1)
        self.stopped = ""                     # why a round was stopped early; later rounds are then not started

    # -- reading results (use these in user(), check(), build()) -------------
    def result(self, round_name: str, uid: str) -> dict[str, Any] | None:
        return self.stores[round_name].result(uid)

    def index(self) -> str:
        return self._index(self) if self._index else ""

    def system_prompt(self, r: Round) -> str:
        parts = [self.primer.strip(), r.task.strip()]
        if r.with_index and self._index:
            parts.append(self.index().strip())
        return "\n\n".join(p for p in parts if p)

    # -- versions: which stored answers were made with another prompt or from changed inputs ----------------
    def prompt_version(self, name: str, model: str = "") -> str:
        """Hash of system prompt + schema + model; stored as "prompt" with every answer."""
        r = self.rounds[name]
        return short_hash("\n".join([self.system_prompt(r), json.dumps(r.schema, sort_keys=True, ensure_ascii=False),
                                     model or r.model or DEFAULT_MODEL]))

    def dep_version(self, name: str, uid: str) -> str | None:
        r = self.rounds[name]
        return short_hash(r.depends(self, self.units[uid])) if r.depends else None

    def dep_changed(self, name: str, uid: str) -> bool | None:
        """True if the stored answer was built from other `depends` data than now; None if unknown (the line was stored
        before the round had `depends`)."""
        if not self.rounds[name].depends or uid not in self.stores[name]:
            return False
        dep = self.stores[name].data[uid].get("dep")
        return None if dep is None else dep != self.dep_version(name, uid)

    def old_shape(self, name: str, uid: str) -> bool:
        """The stored answer lacks a field the round's schema requires today (the schema changed since)."""
        res = self.stores[name].result(uid)
        return res is not None and any(k not in res for k in self.rounds[name].schema.get("required", []))

    def stale(self, name: str, model: str = "") -> list[str]:
        """Stored answers (of units that still exist) made with another or an unknown prompt version, or from
        changed or unknown `depends` data."""
        version, st = self.prompt_version(name, model), self.stores[name]
        return [u for u in st.data if u in self.units
                and (st.data[u].get("prompt") != version or self.dep_changed(name, u) is not False)]

    # -- running -------------------------------------------------------------
    def active(self, args: argparse.Namespace, names: list[str] | None = None) -> list[str]:
        """`names` (default: `order`) without the optional rounds that were not switched on with `--with`."""
        return [n for n in (names or self.order) if not self.rounds[n].optional or n in args.with_rounds]

    def todo(self, r: Round, args: argparse.Namespace, ids: list[str] | None, force: bool | None) -> list[str]:
        todo = list(ids) if ids is not None else (r.select(self) if r.select else list(self.ids))
        if args.id:
            wanted = set(args.id)
            todo = [u for u in todo if u in wanted]
        if not (args.force if force is None else force):
            redo = set(self.stale(r.name, pick_model(args, r.model))) if getattr(args, "stale", False) else set()
            todo = [u for u in todo if u not in self.stores[r.name] or u in redo or self.dep_changed(r.name, u)
                    or self.old_shape(r.name, u)]
        return todo[: args.limit] if args.limit else todo

    def run_round(self, name: str, args: argparse.Namespace, client: Any,
                  ids: list[str] | None = None, force: bool | None = None) -> int:
        """Run one round over `ids` (default: the round's selection, minus units already done). Returns #failures."""
        r = self.rounds[name]
        todo = self.todo(r, args, ids, force)
        if self.stopped and todo and not args.dry_run:
            print(f"\n### round {name}: not started, {len(todo)} to do ({self.stopped})", flush=True)
            self.failed += len(todo)
            return len(todo)
        effort, model = r.effort or args.effort, pick_model(args, r.model)
        ctx: dict[str, Any] = dict(r.prepare(self, todo)) if r.prepare else {}
        system = self.system_prompt(r)
        version = self.prompt_version(name, model)
        print(f"\n### round {name}: {len(self.stores[name])} stored, {len(todo)} to do "
              f"(model={model}, effort={effort}, workers={args.workers}, prompt version {version})", flush=True)

        if args.dry_run:
            pool = list(ids) if ids is not None else (r.select(self) if r.select else self.ids)
            if args.id:                                                 # --id X shows X, also when X is done
                pool = [u for u in pool if u in set(args.id)]
            if not todo and not pool:
                print("(the round selects no unit yet: nothing to show)" if not args.id else
                      f"(--id {' '.join(args.id)}: not among this round's units: nothing to show)")
                return 0
            uid = todo[0] if todo else pool[0]                         # nothing to do: show a unit of this round
            user = r.user(self, self.units[uid], ctx)
            print("=" * 70, "\nSYSTEM PROMPT\n", system, "\n", "=" * 70, f"\nUSER MESSAGE (unit {uid})\n", sep="")
            print(user if isinstance(user, str) else json.dumps(_redact_blocks(user), ensure_ascii=False, indent=1))
            print("=" * 70, f"\n(system prompt {len(system)} chars)")
            return 0
        if not todo:
            return 0

        import anthropic
        caller = Caller(client, model, effort, use_fallback=not args.no_fallback)
        totals: Counter[str] = Counter()
        failures: list[tuple[str, str]] = []
        done, start = 0, time.time()
        streak, skipped = 0, 0                # failures in a row; units cancelled after the round was stopped

        def work(uid: str) -> tuple[dict[str, Any], dict[str, Any]]:
            if self.stopped:                               # stopped while this unit was waiting for a worker
                raise _NotStarted()
            u = self.units[uid]
            check = (lambda d: r.check(self, u, d, ctx)) if r.check else (lambda d: [])
            return caller.run(system, r.user(self, u, ctx), r.schema, check, r.max_tokens)

        try:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futures = {pool.submit(work, uid): uid for uid in todo}
                for fut in as_completed(futures):
                    uid = futures[fut]
                    u = self.units[uid]
                    if fut.cancelled():                    # the round was stopped (below) before this unit started
                        skipped += 1
                        continue
                    try:
                        data, meta = fut.result()
                    except _NotStarted:
                        skipped += 1
                        continue
                    except anthropic.AuthenticationError:
                        print("\nInvalid API key - stopping.")
                        self.stopped = "invalid API key"
                        for f in futures:
                            f.cancel()
                        skipped += sum(1 for f in futures if f.cancelled() and f is not fut)
                        break
                    except Exception as e:  # noqa: BLE001 - report, continue with the other units
                        failures.append((uid, str(e)))
                        print(f"  FAILED  {_truncate(u.label, 50)}: {_truncate(e, 300)}", flush=True)
                        streak += 1
                        if streak >= STOP_AFTER and not self.stopped:
                            # nothing gets through any more (usage limit, no network, no credit, a broken check):
                            # stop instead of failing every remaining unit and running the later rounds on the rest
                            self.stopped = f"round {name} stopped after {streak} failures in a row"
                            print(f"\nSTOPPING: {streak} units failed in a row, last error: {_truncate(e, 200)}\n"
                                  "The calls that are still running are awaited, the rest is not started.", flush=True)
                            for f in futures:
                                f.cancel()
                        continue
                    streak = 0
                    meta["prompt"] = version
                    if r.depends:
                        meta["dep"] = self.dep_version(name, uid)
                    self.stores[name].add(uid, data, meta)
                    done += 1
                    totals.update(meta["tokens"])
                    line = r.summary(u, data) if r.summary else ""
                    print(f"[{done}/{len(todo)}] {_truncate(u.label, 50)}" + (f"  →  {_truncate(line, 120)}" if line else "")
                          + (f"  (attempt {meta['attempts']})" if meta["attempts"] > 1 else ""), flush=True)
        except KeyboardInterrupt:
            print("\nInterrupted - results so far are saved; re-run to continue.")
            raise SystemExit(130)

        print(f"round {name}: {done} done, {len(failures)} failed"
              + (f", {skipped} not started ({self.stopped})" if skipped else "")
              + f", {(time.time() - start) / 60:.1f} min; tokens: "
              + ", ".join(f"{k}={v}" for k, v in totals.items()), flush=True)
        if failures:
            print("Failed units (re-run the round to retry them):")
            for uid, err in failures:
                print(f"  {uid}: {_truncate(err, 200)}")
        self.failed += len(failures) + skipped
        return len(failures) + skipped

    def build(self) -> None:
        if self._build is None:
            print("no build step defined")
            return
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._build(self)

    def status(self) -> None:
        print(f"{len(self.ids)} units in {self.folder.name}/")
        for name in self.rounds:
            st = self.stores[name]
            sel = self.rounds[name].select
            pool = sel(self) if sel else self.ids
            done = sum(1 for u in pool if u in st)
            opt = f"   optional: only with --with {name}" if self.rounds[name].optional else ""
            stale = self.stale(name)
            dep = [u for u in stale if self.dep_changed(name, u)]
            shape = [u for u in st.data if u in self.units and self.old_shape(name, u)]
            old = (f"   stale: {len(stale)} (other or unknown prompt version {self.prompt_version(name)}"
                   + (f"; {len(dep)} built from changed input, due again" if dep else "")
                   + (f"; {len(shape)} of an older schema, due again" if shape else "") + "; redo with --stale)"
                   if stale else "")
            print(f"  {name:<20} {done}/{len(pool)} done   ({st.path.relative_to(self.folder)}){opt}{old}")

    # -- CLI -----------------------------------------------------------------
    def cli(self, argv: list[str] | None = None,
            extra_commands: dict[str, Callable[["Project", argparse.Namespace, Any], None]] | None = None) -> None:
        extra_commands = extra_commands or {}
        ap = argparse.ArgumentParser(description=self.description or None,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument("--model", default="", help="force this model for every round (default: each round's own model, else " + DEFAULT_MODEL + ")")
        ap.add_argument("--effort", default=DEFAULT_EFFORT, choices=["low", "medium", "high", "xhigh", "max"])
        ap.add_argument("--workers", type=int, default=8, help="parallel requests (default 8)")
        ap.add_argument("--limit", type=int, default=0, help="only the first N units that are not done")
        ap.add_argument("--id", action="append", default=[], help="only this unit id (repeatable)")
        ap.add_argument("--force", action="store_true", help="redo units that already have a result")
        ap.add_argument("--stale", action="store_true",
                        help="also redo stored answers made with another or an unknown prompt version (see status)")
        ap.add_argument("--dry-run", action="store_true", help="print the prompts for one unit, no API call")
        ap.add_argument("--api-key", default=None)
        ap.add_argument("--backend", default="api", choices=["api", "cli"],
                        help="api = Anthropic API key (default); cli = local `claude -p` on the claude.ai login (core/claude_cli.py)")
        ap.add_argument("--no-fallback", action="store_true", help="disable the server-side refusal fallback")
        optional = [n for n, r in self.rounds.items() if r.optional]
        ap.add_argument("--with", dest="with_rounds", action="append", default=[], choices=optional, metavar="ROUND",
                        help="also run this optional round in `all` (repeatable)"
                             + (f"; optional: {', '.join(optional)}" if optional else "; none in this pipeline"))
        sub = ap.add_subparsers(dest="cmd", required=True)
        sub.add_parser("run", help="run one round").add_argument("round", choices=list(self.rounds))
        if "all" not in extra_commands:                    # a workflow may replace `all` (e.g. rounds -> audio -> build)
            sub.add_parser("all", help="run the rounds in order (optional ones only with --with), then build")
        sub.add_parser("build", help="write output/ from the stored results (no API calls)")
        sub.add_parser("status", help="how many units each round has done, how many answers are stale")
        for name, fn in extra_commands.items():
            sub.add_parser(name, help=(fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else None)
        args = ap.parse_args(argv)

        print(f"{len(self.ids)} units loaded")
        if args.cmd == "build":
            if args.dry_run:                       # --dry-run never writes: say what build would do
                print(f"dry run: build would write {self.output_dir}/ from the stored results; nothing written")
                return None
            return self.build()
        if args.cmd == "status":
            return self.status()
        client = None if args.dry_run else self.client(args)
        if args.cmd == "run":
            self.run_round(args.round, args, client)
        elif args.cmd == "all" and "all" not in extra_commands:
            failed = sum(self.run_round(name, args, client) for name in self.active(args))
            if not args.dry_run:
                self.build()
                if failed:
                    print(f"\n{failed} unit(s) failed or were not run - re-run `all` to retry them, then build again.")
        else:
            extra_commands[args.cmd](self, args, client)
        if self.failed:                            # a background run or a chain of jobs must see that it is not done
            raise SystemExit(1)

    def client(self, args: argparse.Namespace) -> Any:
        if getattr(args, "backend", "api") == "cli":
            from claude_cli import ClaudeCLIClient
            return ClaudeCLIClient()
        import anthropic
        key = resolve_api_key(args.api_key, self.folder)
        return anthropic.Anthropic(api_key=key, max_retries=5) if key else anthropic.Anthropic(max_retries=5)


def _redact_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For --dry-run: do not print base64 payloads."""
    out = []
    for b in blocks:
        b = json.loads(json.dumps(b))
        src = b.get("source")
        if isinstance(src, dict) and "data" in src:
            src["data"] = f"<{len(src['data'])} base64 chars>"
        out.append(b)
    return out


# ---------------------------------------------------------------------------
# Jobs: one workflow folder, many inputs (one lecture, one book, one deck ... per job)
# ---------------------------------------------------------------------------
JOB_DIRS = ("input", "results", "output", "logs", "cache")


def _is_job(d: Path) -> bool:
    return (d / "job.json").exists() or any((d / x).is_dir() for x in JOB_DIRS)


def list_jobs(jobs_dir: Path) -> list[str]:
    """All jobs under jobs/ as 'Job' (or 'Group/Job') paths; a folder without job markers is a group and is searched."""
    out: list[str] = []
    if jobs_dir.exists():
        for d in sorted(p for p in jobs_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if _is_job(d):
                out.append(d.name)
            else:
                out += [f"{d.name}/{j}" for j in list_jobs(d)]
    return out


def job_id(job: Path) -> str:
    """Stable id of a job: its path below jobs/ joined by '-' (jobs/Lecture01 -> 'Lecture01',
    jobs/Physics/Lecture01 -> 'Physics-Lecture01').

    Use it wherever the job name ends up in an output that must stay stable (Anki guids, seeds, file names);
    `job.name` alone is only the leaf and repeats across groups. Unique only within one workflow (two workflows can
    both have a job Lecture01): prefix the workflow name for ids shared across workflows (examprep: anki_id).
    """
    parts = job.resolve().parts
    i = len(parts) - 1 - parts[::-1].index("jobs")
    return "-".join(parts[i + 1:])


def pick_job(workflow_dir: Path | str, argv: list[str] | None = None) -> tuple[Path, list[str]]:
    """Strip `--job NAME` (and `--new-job`) from argv and return (workflow_dir/jobs/NAME, remaining argv).

    One folder per input: jobs/<Job>/; a workflow with many related jobs may group them, jobs/<Group>/<Job>/, and then
    NAME is GROUP/JOB - see guides/00-workflows.md.
    Without --job: the only existing job is used; with several, they are listed and the program exits.
    --new-job creates the job skeleton (input/ results/ output/ logs/ cache/, and the group folder if new); an
    unknown job without it is an error, so a typo never starts an empty run. Put the inputs into the job's input/.
    """
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--job", default="")
    ap.add_argument("--new-job", action="store_true")
    known, rest = ap.parse_known_args(sys.argv[1:] if argv is None else argv)
    jobs_dir = Path(workflow_dir).resolve() / "jobs"
    existing = list_jobs(jobs_dir)
    name = known.job.strip("/")
    if not name:
        if len(existing) == 1:
            name = existing[0]
        else:
            raise SystemExit("choose a job with --job NAME (before the command). Jobs: "
                             + (", ".join(existing) or "none yet - create one with --job NAME --new-job"))
    job = jobs_dir / name
    if name not in existing:
        if job.exists():
            raise SystemExit(f"{name!r} is a group, not a job; jobs: {', '.join(existing) or 'none'}")
        if not known.new_job:
            raise SystemExit(f"job {name!r} does not exist (jobs: {', '.join(existing) or 'none'}); "
                             "add --new-job to create it")
        for d in JOB_DIRS:
            (job / d).mkdir(parents=True, exist_ok=True)
        print(f"created job {job.relative_to(Path(workflow_dir).resolve())}/ - put the input files into its input/")
    print(f"job: {name}")
    return job, rest


def load_job_config(job: Path, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    """jobs/<Job>/job.json (optional): per-input settings such as title, language, description."""
    cfg = dict(defaults or {})
    p = job / "job.json"
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    return cfg


# ---------------------------------------------------------------------------
# Small helpers task folders tend to need
# ---------------------------------------------------------------------------
def write_changelog(path_md: Path, entries: list[dict[str, Any]], title: str = "Changelog") -> None:
    """entries: {"unit", "field", "old", "new", "source", "reason"} and optionally "label" (a readable name for the
    unit, used in the heading) - writes <path>.md and <path>.json."""
    path_md.parent.mkdir(parents=True, exist_ok=True)
    path_md.with_suffix(".json").write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# {title}", "", f"{len(entries)} change(s).", ""]
    by_unit: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        by_unit.setdefault(str(e.get("unit", "")), []).append(e)
    for unit, es in by_unit.items():
        label = next((str(e["label"]) for e in es if e.get("label")), "")
        lines.append(f"## {label} ({unit})" if label and label != unit else f"## {unit}")
        for e in es:
            lines.append(f"- **{e.get('field', '')}** ({e.get('source', '')}): {e.get('reason', '')}")
            if e.get("old") is not None:
                lines.append(f"  - old: {e['old']}")
            if e.get("new") is not None:
                lines.append(f"  - new: {e['new']}")
        lines.append("")
    path_md.write_text("\n".join(lines), encoding="utf-8")


def must_contain(text: str, part: str, what: str) -> list[str]:
    """Typical code check: a quoted part has to occur verbatim in a text."""
    return [] if part and part in text else [f"{what} {part!r} does not occur verbatim in the text"]
