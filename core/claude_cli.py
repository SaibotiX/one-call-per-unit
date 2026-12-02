"""Backend that runs each call through the local Claude Code CLI (`claude -p`) on the user's claude.ai login
(subscription) instead of the Anthropic API key. Selected with `--backend cli` (see unitpipe.Project.cli).

It mimics the small part of the anthropic client that unitpipe.Caller uses: `client.messages.stream(**kw)` and
`client.beta.messages.stream(**kw)` as context managers whose `get_final_message()` returns an object with
`.content[0].text` (the JSON), `.usage`, `.stop_reason` and `.model`. So rounds, code checks, retries and the
results/*.jsonl format stay exactly the same as with the API.

How one call runs: system prompt -> --system-prompt-file; user content blocks (text + base64 images) -> one
stream-json user message on stdin; schema -> --json-schema; no tools; empty temp dir as cwd (no CLAUDE.md, no
memory); ANTHROPIC_API_KEY removed from the environment so the CLI uses the claude.ai login.
A retry conversation (assistant answer + validation feedback) is folded into one user message, because the CLI
takes no assistant turns as input.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
from typing import Any

TIMEOUT = 1800          # seconds per call (long answers at effort high take 1-3 min)
RETRY_WAIT = (10, 60)   # seconds before the 2nd and 3rd try of a call the CLI failed (the API backend has the SDK's
#                         retries; without these one network blip or overload leaves a unit failed until the next run)


def _blocks(content: Any) -> list[dict[str, Any]]:
    return [{"type": "text", "text": content}] if isinstance(content, str) else list(content)


def _flatten(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[user, assistant, user, ...] -> one user content list (the CLI takes only user turns)."""
    out = _blocks(messages[0]["content"])
    for m in messages[1:]:
        text = "".join(b.get("text", "") for b in _blocks(m["content"]) if b.get("type") == "text")
        who = "Your previous answer" if m["role"] == "assistant" else "Feedback"
        out.append({"type": "text", "text": f"{who}:\n{text}"})
    return out


class _Stream:
    def __init__(self, kw: dict[str, Any]):
        self.kw = kw

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def get_final_message(self) -> Any:
        for wait in (*RETRY_WAIT, None):
            try:
                return self._once()
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                if wait is None or isinstance(e, subprocess.TimeoutExpired) or "not found on PATH" in str(e):
                    raise RuntimeError(str(e)) from e
                time.sleep(wait)

    def _once(self) -> Any:
        kw = self.kw
        system = kw["system"]
        system = "".join(b["text"] for b in system) if isinstance(system, list) else system
        oc = kw.get("output_config", {})
        schema = oc.get("format", {}).get("schema")
        exe = shutil.which("claude")
        if not exe:
            raise RuntimeError("claude CLI not found on PATH")
        with tempfile.TemporaryDirectory(prefix="unitpipe-cli-") as tmp:
            sp = os.path.join(tmp, "system.txt")
            with open(sp, "w", encoding="utf-8") as f:
                f.write(system)
            cmd = [exe, "-p", "--model", kw["model"], "--tools", "", "--no-session-persistence",
                   "--system-prompt-file", sp, "--input-format", "stream-json",
                   "--output-format", "stream-json", "--verbose"]
            if oc.get("effort"):
                cmd += ["--effort", oc["effort"]]
            if schema:
                cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
            msg = {"type": "user", "message": {"role": "user", "content": _flatten(kw["messages"])}}
            env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
            proc = subprocess.run(cmd, input=json.dumps(msg, ensure_ascii=False) + "\n", capture_output=True,
                                  text=True, cwd=tmp, env=env, timeout=TIMEOUT)
        result = None
        for line in proc.stdout.splitlines():
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("type") == "result":
                result = d
        if not result:
            raise RuntimeError(f"claude CLI gave no result (exit {proc.returncode}): {proc.stderr.strip()[-500:]}")
        if result.get("is_error") or result.get("subtype") != "success":
            raise RuntimeError(f"claude CLI error ({result.get('subtype')}): {str(result.get('result'))[:500]}")
        data = result.get("structured_output")
        text = json.dumps(data, ensure_ascii=False) if data is not None else (result.get("result") or "")
        u = result.get("usage") or {}
        usage = SimpleNamespace(**{k: u.get(k, 0) or 0 for k in
                                   ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")})
        model = next(iter(result.get("modelUsage") or {}), kw["model"])
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], usage=usage,
                               stop_reason="end_turn", model=model, cli_cost_usd=result.get("total_cost_usd"))


class _Messages:
    def stream(self, betas: Any = None, fallbacks: Any = None, **kw: Any) -> _Stream:   # API-only args ignored
        return _Stream(kw)


class ClaudeCLIClient:
    def __init__(self) -> None:
        self.messages = _Messages()
        self.beta = SimpleNamespace(messages=self.messages)
