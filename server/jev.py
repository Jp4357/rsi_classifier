"""TypeSafe Jev as the Layer 1 labeler: one typed "choice" question per row, answered with a category, a
confidence and a probability per category. Fast (sub-second), cheap ($0.042 per 1M input tokens, output free),
and it can't skip a row or answer outside the category list.

The key is read from the TYPESAFE_API_KEY environment variable, or from a local `.env` file next to the project
(git-ignored). It is never written to the database, the logs, the traces or the repo.

How the labeling prompt maps onto Jev:
  instructions   the "## Jev instructions" section of the pipeline's labeler_prompt.md (Layer 2 can edit it)
  criteria       one per category: its line from the "## Category guidance" section, plus human-labelled examples
                 (examples_per_class), plus an abstain option for lines that don't say enough
  state          the transaction line and its most similar human-labelled rows (evidence_k)
"""
from __future__ import annotations

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

URL = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-latest"
PRICE_IN_PER_MTOK = 0.042   # USD, launch price; output tokens are free
ABSTAIN = "can't tell"
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
_session = threading.local()


class JevError(RuntimeError):
    pass


def api_key() -> str | None:
    if os.environ.get("TYPESAFE_API_KEY"):
        return os.environ["TYPESAFE_API_KEY"].strip()
    if _ENV_FILE.is_file():
        for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "TYPESAFE_API_KEY" and v.strip():
                return v.strip().strip('"').strip("'")
    return None


def available() -> bool:
    return bool(api_key())


def _section(prompt: str, title: str) -> str:
    m = re.search(rf"^##\s+{re.escape(title)}\s*$(.*?)(?=^##\s|\Z)", prompt, flags=re.M | re.S | re.I)
    return m.group(1).strip() if m else ""


def build_question(prompt: str, cats: list[str], examples: list[dict]) -> dict:
    guide, extra = {}, []
    for line in _section(prompt, "Category guidance").splitlines():
        m = re.match(r"\s*[-*]\s*([^:]+):\s*(.+)", line)
        if m and m.group(1).strip() in cats:
            guide[m.group(1).strip()] = m.group(2).strip()
        else:  # anything else in the section (rules for close categories, notes) goes into the instructions
            extra.append(line)
    extra_text = "\n".join(extra).strip()
    ex = {e["category"]: e["examples"] for e in examples or []}
    criteria = {}
    for c in cats:
        desc = guide.get(c, c)
        if ex.get(c):
            desc += " Human-labelled examples: " + "; ".join(f'"{x}"' for x in ex[c])
        criteria[c] = desc
    criteria[ABSTAIN] = ("The line alone doesn't say which category: unknown or ambiguous merchant, truncated text, "
                         "or it could fit several categories equally.")
    instructions = _section(prompt, "Jev instructions") or (
        "Which spending category does this bank or card transaction line belong to?")
    if extra_text:
        instructions += "\n\n" + extra_text
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def _post(body: dict, key: str, timeout: int = 30) -> dict:
    s = getattr(_session, "s", None)
    if s is None:
        s = _session.s = requests.Session()
    for attempt in range(3):
        try:
            r = s.post(URL, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
        except requests.RequestException as e:
            if attempt == 2:
                raise JevError(f"network: {e}") from e
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
            import time
            time.sleep(1.5 * (attempt + 1))
            continue
        detail = r.text[:300]
        raise JevError(f"HTTP {r.status_code}: {detail}")
    raise JevError("no answer")


def label_one(item: dict, question: dict, key: str) -> tuple[dict, dict]:
    """-> (label in the teacher's raw format, usage)"""
    state = {"transaction_line": item["text"]}
    if item.get("similar"):
        state["similar_human_labelled_rows"] = [{"line": s["text"], "category": s["label"]} for s in item["similar"]]
    out = _post({"model": MODEL, "state": state, "questions": {"category": question}}, key)
    a = (out.get("answers") or {}).get("category") or {}
    choice, conf = a.get("choice"), float(a.get("confidence") or 0)
    probs = a.get("probabilities") or {}
    runner = sorted(((p, c) for c, p in probs.items() if c != choice), reverse=True)[:1]
    reason = f"Jev p={probs.get(choice, conf):.2f}" + (f"; runner-up {runner[0][1]} {runner[0][0]:.2f}" if runner else "")
    abstain = choice == ABSTAIN or not choice
    return ({"id": item["id"], "category": "" if abstain else choice, "abstain": abstain,
             "confidence": 0.0 if abstain else conf, "reason": reason},
            out.get("usage") or {})


def label_items(items: list[dict], prompt: str, cats: list[str], examples: list[dict], on_label=None,
                workers: int = 8) -> tuple[list[dict], dict]:
    """Label every item (in parallel). -> (raw labels, {"input_tokens", "output_tokens", "cost_usd", "failed"})."""
    key = api_key()
    if not key:
        raise JevError("no TYPESAFE_API_KEY (set the env var or put it in the project's .env file)")
    question = build_question(prompt, cats, examples)
    raw, usage = [], {"input_tokens": 0, "output_tokens": 0, "failed": 0, "errors": []}
    lock = threading.Lock()

    def one(it):
        try:
            lab, u = label_one(it, question, key)
        except JevError as e:
            with lock:
                usage["failed"] += 1
                usage["errors"].append(str(e)[:200])
            return
        with lock:
            raw.append(lab)
            usage["input_tokens"] += int(u.get("input_tokens") or 0)
            usage["output_tokens"] += int(u.get("output_tokens") or 0)
        if on_label:
            on_label(lab)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, items))
    usage["cost_usd"] = round(usage["input_tokens"] / 1e6 * PRICE_IN_PER_MTOK, 6)
    usage["errors"] = usage["errors"][:5]
    return raw, usage
