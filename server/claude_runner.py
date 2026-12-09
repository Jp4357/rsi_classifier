"""Run YOUR Claude Code headless (`claude -p`, your normal login, no API key) and stream what it does."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Callable

Emit = Callable[[str, str, dict], None]


def available() -> bool:
    return bool(shutil.which("claude"))


def summarise(msg: dict) -> list[tuple[str, str, dict]]:
    """Turn one stream-json line from Claude Code into dashboard events."""
    out = []
    t = msg.get("type")
    if t == "system" and msg.get("subtype") == "init":
        out.append(("claude", f"Claude Code session started ({msg.get('model', '')})", {}))
    elif t == "assistant":
        for block in msg.get("message", {}).get("content", []):
            if block.get("type") == "text" and block.get("text", "").strip():
                out.append(("say", block["text"].strip(), {}))
            elif block.get("type") == "tool_use":
                inp = block.get("input", {})
                what = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("description") or ""
                out.append(("tool", f"{block.get('name')}: {str(what)[:300]}", {"input": inp}))
    elif t == "user":
        for block in msg.get("message", {}).get("content", []):
            if isinstance(block, dict) and block.get("type") == "tool_result":
                content = block.get("content")
                if isinstance(content, list):
                    content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
                out.append(("tool_result", str(content)[:400], {"is_error": block.get("is_error", False)}))
    elif t == "result":
        out.append(("claude_done", f"Claude Code finished: {msg.get('subtype')} after {msg.get('num_turns')} turns",
                    {k: msg.get(k) for k in ("num_turns", "duration_ms", "total_cost_usd", "is_error")}))
    return out


def run(cwd: Path, prompt: str, allowed_tools: str, max_turns: int, timeout_s: int, emit: Emit,
        model: str | None = None) -> dict:
    """Blocks until Claude Code exits (or is killed at timeout_s). Returns a small info dict."""
    claude = shutil.which("claude")
    if not claude:
        return {"error": "Claude Code CLI (`claude`) not found on PATH", "exit_code": None}
    env = dict(os.environ, BASH_DEFAULT_TIMEOUT_MS="900000", BASH_MAX_TIMEOUT_MS="1800000")
    args = [claude, "-p", prompt, "--output-format", "stream-json", "--verbose",
            "--max-turns", str(max_turns), "--allowedTools", allowed_tools]
    if model:
        args += ["--model", model]
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    killed = threading.Event()

    def _kill():
        killed.set()
        proc.kill()

    timer = threading.Timer(timeout_s, _kill)
    timer.start()
    info: dict = {}
    try:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                emit("say", line[:500], {})
                continue
            if msg.get("type") == "result":
                info = {k: msg.get(k) for k in ("subtype", "num_turns", "duration_ms", "total_cost_usd", "is_error", "usage")}
            for kind, text, data in summarise(msg):
                emit(kind, text, data)
        proc.wait()
    finally:
        timer.cancel()
    info["exit_code"] = proc.returncode
    if killed.is_set():
        info["timed_out"] = True
        emit("error", f"Claude Code stopped at the {timeout_s // 60}-minute limit", {})
    elif proc.returncode != 0:
        emit("error", f"Claude Code exited with code {proc.returncode}: {(proc.stderr.read() or '')[-800:]}", {})
    return info
