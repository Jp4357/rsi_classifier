"""The teacher pipeline as a versioned, editable thing: its LEVERS and its LABELER PROMPT.

Layer 2 (the improver) edits exactly these two files in a workspace copy; a kept change becomes the next
version (v1, v2, ...) and the teacher runs on whatever version is live. Everything else (the gate, the bench,
the data splits) stays locked.

  app_data/pipelines/v3/levers.json        numbers and choices, clamped by LEVERS below
  app_data/pipelines/v3/labeler_prompt.md  the rubric every labeler reads
  app_data/pipelines/v3/meta.json          where it came from (parent, generation, summary)
"""
from __future__ import annotations

import hashlib
import json

from . import store

DIR = store.MODELS_DIR.parent / "pipelines"

# Layer 1 labels with local Qwen only; Claude is the Layer 2 optimizer and never labels.
QWEN_MODELS = ["qwen3:4b-instruct", "qwen3:8b"]
LEGACY = {"backend": ["claude_code"], "labeler_model": ["default", "sonnet", "haiku", "opus"]}  # old versions only

# name: (kind, choices-or-range, default, what it does) -- the researcher sees this table
LEVERS: dict[str, tuple] = {
    "batch": ("int", (10, 80), 40, "unsure rows labelled per run"),
    "labelers": ("int", (1, 4), 1, "labeler lanes side by side (rows are split between them)"),
    "backend": ("choice", ["jev", "ollama"], "jev", "who labels: TypeSafe Jev (fast, typed answers, ~$0.002/run) "
                "or the local Qwen (free, slow on CPU). Claude never labels; it only optimizes"),
    "labeler_model": ("choice", QWEN_MODELS, QWEN_MODELS[0], "which local Qwen model labels (or backs up Jev)"),
    "selection": ("choice", ["least_confident", "class_balanced", "random"], "least_confident",
                  "which unsure rows to send: lowest confidence first, spread over predicted classes, or random"),
    "evidence_k": ("int", (0, 8), 3, "most similar human-labelled rows shown with each row"),
    "examples_per_class": ("int", (0, 6), 3, "human examples per category shown once at the top"),
    "min_conf": ("float", (0.5, 0.99), 0.8, "teacher labels below this confidence are not trained on"),
    "canaries": ("int", (0, 16), 8, "hidden human-labelled rows mixed in to measure the teacher (live runs only)"),
}
MAX_PROMPT_CHARS = 6000


def clamp(raw: dict, base: dict | None = None) -> tuple[dict, list[str]]:
    """Clamp levers to LEVERS. Unknown keys are dropped. Returns (levers, notes about what was changed)."""
    out = dict(base or defaults())
    notes = []
    for k, v in (raw or {}).items():
        if k not in LEVERS:
            notes.append(f"ignored unknown lever {k!r}")
            continue
        kind, rng, _, _ = LEVERS[k]
        try:
            if kind == "choice":
                if v not in rng:
                    notes.append(f"{k}={v!r} is not one of {rng}; kept {out[k]!r}")
                    continue
                out[k] = v
            else:
                lo, hi = rng
                x = int(round(float(v))) if kind == "int" else round(float(v), 3)
                if x < lo or x > hi:
                    notes.append(f"{k}={v} clamped to [{lo}, {hi}]")
                out[k] = max(lo, min(hi, x))
        except (TypeError, ValueError):
            notes.append(f"{k}={v!r} is not a number; kept {out[k]!r}")
    return out, notes


def defaults() -> dict:
    return {k: spec[2] for k, spec in LEVERS.items()}


def fingerprint(levers: dict, prompt: str) -> str:
    """Same levers + same prompt (ignoring whitespace) = same pipeline. Used to refuse repeats."""
    canon = json.dumps({k: levers.get(k) for k in sorted(LEVERS)}, sort_keys=True) + "\n" + " ".join(prompt.split())
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


def _vdir(version: str):
    return DIR / version


def versions() -> list[str]:
    if not DIR.is_dir():
        return []
    return sorted((d.name for d in DIR.iterdir() if d.is_dir() and d.name.startswith("v")),
                  key=lambda s: int(s[1:]) if s[1:].isdigit() else 0)


def load(version: str | None = None) -> dict:
    """{"version", "levers", "prompt", "meta", "fingerprint"} for a version (default: the live one)."""
    ensure_v1()
    version = version or store.get("teacher_pipeline") or "v1"
    d = _vdir(version)
    if not d.is_dir():
        version, d = "v1", _vdir("v1")
    raw = json.loads((d / "levers.json").read_text(encoding="utf-8"))
    levers, _ = clamp(raw)
    for k, old in LEGACY.items():  # versions from before Qwen-only labeling keep what they were
        if raw.get("backend") in LEGACY["backend"] and raw.get(k) in old:
            levers[k] = raw[k]
    prompt = (d / "labeler_prompt.md").read_text(encoding="utf-8")
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8")) if (d / "meta.json").is_file() else {}
    return {"version": version, "levers": levers, "prompt": prompt, "meta": meta,
            "fingerprint": fingerprint(levers, prompt)}


def save_new(levers: dict, prompt: str, meta: dict, live: bool = True) -> str:
    """Write the next version; make it live unless live=False (then it waits, e.g. for a PR merge)."""
    vs = versions()
    n = max([int(v[1:]) for v in vs if v[1:].isdigit()] or [0]) + 1
    version = f"v{n}"
    d = _vdir(version)
    d.mkdir(parents=True, exist_ok=True)
    (d / "levers.json").write_text(json.dumps(levers, indent=2), encoding="utf-8")
    (d / "labeler_prompt.md").write_text(prompt, encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({**meta, "version": version, "created_at": store.now()}, indent=2),
                                 encoding="utf-8")
    if live:
        store.put("teacher_pipeline", version)
    return version


def ensure_v1() -> None:
    """First use: v1 = today's teacher settings + the original rubric."""
    if (_vdir("v1") / "levers.json").is_file():
        return
    from .teacher import RUBRIC
    lv, _ = clamp({"batch": store.get("teacher_batch"), "labelers": store.get("teacher_parallel"),
                   "backend": store.get("teacher_backend"), "min_conf": store.get("teacher_min_conf"),
                   "canaries": store.get("teacher_canaries")})
    d = _vdir("v1")
    d.mkdir(parents=True, exist_ok=True)
    (d / "levers.json").write_text(json.dumps(lv, indent=2), encoding="utf-8")
    (d / "labeler_prompt.md").write_text(RUBRIC, encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"version": "v1", "parent": None, "generation": 0,
                                             "summary": "the starting pipeline", "created_at": store.now()}, indent=2),
                                 encoding="utf-8")
    store.put("teacher_pipeline", "v1")


def ensure_qwen_labeling() -> str | None:
    """If the live pipeline still labels with Claude, make the next version label with local Qwen
    (same settings otherwise) and make it live. Returns the new version, or None if nothing changed."""
    cur = load()
    if cur["levers"]["backend"] in ("ollama", "jev"):
        return None
    lv, _ = clamp({k: v for k, v in cur["levers"].items() if k not in LEGACY})
    lv.update(backend="ollama", labeler_model=store.get("ollama_model") if store.get("ollama_model") in QWEN_MODELS
              else QWEN_MODELS[0], labelers=1)
    return save_new(lv, cur["prompt"], {"parent": cur["version"], "generation": None,
                                        "summary": "labeling moved to local Qwen; Claude only optimizes (Layer 2)"})


JEV_SECTIONS = """

## Jev instructions
Which spending category does this bank or card transaction line belong to? Judge by the merchant or payee and
what a business pays them for. Use the similar human-labelled rows as evidence: they show how this company
labels things. If the line doesn't say enough, choose "can't tell": a wrong label costs more than a missing one.

## Category guidance
- Meals & entertainment: restaurants, cafes, food delivery, bars, event tickets, client entertainment
- Shipping & postage: postal services, couriers, parcel and freight carriers, postage meters
- Bank & payment fees: bank service charges, card processing fees, wire and transfer fees, account fees
- Payroll & benefits: payroll providers, salaries, payroll taxes, health and retirement benefits
- Office & supplies: office supply stores, hardware and furniture for the office, printing, cleaning supplies
- Cloud & software: SaaS subscriptions, cloud hosting, software licences, developer tools, domains
- Travel: airlines, hotels, car rental, rideshare, rail, airport services, travel agencies
- Advertising: ad platforms, marketing services, sponsored posts, promotional printing
- Insurance: business, liability, property, vehicle and health insurance premiums and carriers
- Utilities & telecom: electricity, gas, water, internet, phone and mobile carriers
"""


def ensure_jev_labeling() -> str | None:
    """If Jev is set up (key present) and the live pipeline labels with Qwen, make the next version label with
    Jev (Qwen stays as its backup) and add the Jev sections to the prompt. Returns the new version or None."""
    from . import jev
    cur = load()
    if cur["levers"]["backend"] != "ollama" or not jev.available():
        return None
    lv = dict(cur["levers"], backend="jev", labelers=1)
    prompt = cur["prompt"] if "## Jev instructions" in cur["prompt"] else cur["prompt"].rstrip() + JEV_SECTIONS
    return save_new(lv, prompt, {"parent": cur["version"], "generation": None,
                                 "summary": "labeling moved to TypeSafe Jev (Qwen is the backup); set by you"})


def lever_table() -> str:
    lines = ["| lever | allowed | default | what it does |", "|---|---|---|---|"]
    for k, (kind, rng, d, what) in LEVERS.items():
        allowed = " / ".join(rng) if kind == "choice" else f"{rng[0]}–{rng[1]}"
        lines.append(f"| `{k}` | {allowed} | {d} | {what} |")
    return "\n".join(lines)
