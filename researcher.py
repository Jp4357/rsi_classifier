"""Layer 1: the Researcher. Builds the next model (challenger) from the labels.

It only sees a Lab (train + validation). It proposes configs from the locked
model space, checks each on validation, and returns the best one. Whether that
challenger goes live is decided by locked/score.py, not by the researcher.

How it searches is set by a *spec* (researcher version), which Layer 2 evolves:
  n_experiments  - experiment budget per run
  explore_prob   - offline: chance of a random config vs mutating the best one
  mutate_k       - offline: how many knobs to change per mutation
  param_weights  - offline: which knobs to try changing first
  prompt         - claude: the researcher's instructions
"""
from __future__ import annotations

import json
import random
from typing import Literal, Optional

from pydantic import BaseModel

from locked.model_space import SCHEMA, validate_config

BASE_SPEC = {
    "version": "v0",
    "n_experiments": 6,
    "explore_prob": 0.5,
    "mutate_k": 2,
    "param_weights": {k: 1.0 for k in SCHEMA},
    "prompt": (
        "You are an ML researcher improving a text classifier. Propose model configs "
        "that are likely to raise validation macro-F1. Rare classes matter."
    ),
}


# ----------------------------- offline backend ----------------------------- #
def _random_config(rng: random.Random) -> dict:
    return {k: rng.choice(v) for k, v in SCHEMA.items()}


def _mutate(cfg: dict, spec: dict, rng: random.Random) -> dict:
    out = dict(cfg)
    keys, weights = list(SCHEMA), [max(1e-3, spec["param_weights"].get(k, 1.0)) for k in SCHEMA]
    for k in set(rng.choices(keys, weights, k=spec["mutate_k"])):
        out[k] = rng.choice([v for v in SCHEMA[k] if v != cfg[k]] or SCHEMA[k])
    return out


def _offline_propose(spec, best_cfg, rng):
    if rng.random() < spec["explore_prob"]:
        return [_random_config(rng)]
    return [_mutate(best_cfg, spec, rng)]


# ------------------------------ claude backend ----------------------------- #
class ModelConfig(BaseModel):
    features: Literal["word", "char", "word+char"]
    word_ngram_max: Literal[1, 2, 3]
    char_ngram_max: Literal[3, 4, 5]
    min_df: Literal[1, 2, 3]
    sublinear_tf: bool
    max_features: Optional[Literal[5000, 20000]]
    clf: Literal["logreg", "linear_svc", "complement_nb"]
    C: Literal[0.1, 0.3, 1.0, 3.0, 10.0, 30.0]
    class_weight: Optional[Literal["balanced"]]
    nb_alpha: Literal[0.01, 0.1, 0.3, 1.0]


class Proposals(BaseModel):
    rationale: str
    configs: list[ModelConfig]


def _claude_propose(spec, lab, champion_cfg, history, n):
    from llm import ask

    user = (
        f"Data stats (train/validation only):\n{json.dumps(lab.stats(), indent=1)}\n\n"
        f"Current live model config:\n{json.dumps(champion_cfg)}\n\n"
        f"Experiments so far this run (config -> validation macro-F1):\n"
        + "\n".join(f"{json.dumps(c)} -> {s:.4f}" for c, s in history)
        + f"\n\nAllowed values per key:\n{json.dumps(SCHEMA)}\n\n"
        f"Propose exactly {n} new, distinct configs to try next."
    )
    parsed, cost = ask(spec["prompt"], user, Proposals)
    lab.add_llm_cost(cost)
    if parsed is None:
        return []
    return [c.model_dump() for c in parsed.configs][:n]


# ------------------------------ ollama backend ----------------------------- #
OLLAMA_SCHEMA = {
    "type": "object",
    "properties": {
        "plan": {"type": "string", "description": "one or two sentences: what you will try and why"},
        "configs": {"type": "array", "items": {
            "type": "object",
            "properties": {k: {"enum": v} for k, v in SCHEMA.items()},
            "required": list(SCHEMA),
        }},
    },
    "required": ["plan", "configs"],
}


def _ollama_propose(spec, lab, champion_cfg, history, n, model, emit):
    import local_llm

    best_cfg, best = max(history, key=lambda h: h[1])
    user = (
        f"Training data (train split only): {json.dumps(lab.stats()['train_label_counts'])}, "
        f"{lab.stats()['n_train']} rows; validation rows: {lab.stats()['n_val']}.\n"
        f"Live model config: {json.dumps(champion_cfg)}\n"
        f"Best so far this run (validation macro-F1 {best:.4f}): {json.dumps(best_cfg)}\n"
        f"Already tried (config -> validation macro-F1):\n"
        + "\n".join(f"- {json.dumps(c)} -> {s:.4f}" for c, s in history[-8:])
        + f"\n\nAllowed values per key:\n{json.dumps(SCHEMA)}\n\n"
        f"Propose exactly {n} NEW configs (not already tried) likely to beat the best."
    )
    emit("thinking", f"asking {model or 'local model'} for {n} configs")
    out = local_llm.ask_json(spec["prompt"], user, OLLAMA_SCHEMA, model=model)
    if not out:
        emit("error", "local model gave no usable answer; falling back to offline search for this step")
        return []
    emit("plan", out.get("plan", ""))
    return out.get("configs", [])[:n]


# --------------------------------- run ------------------------------------ #
def run(spec: dict, lab, champion_cfg: dict, seed: int, backend: str = "offline",
        model: str | None = None, on_event=None) -> tuple[dict, list]:
    """Returns (best config by validation, list of tried notes).
    on_event(kind, text, data) receives a live stream of what the researcher is doing."""
    def emit(kind, text, data=None):
        if on_event:
            on_event(kind, text, data or {})

    rng = random.Random(seed)
    best_cfg = validate_config(champion_cfg)
    best = lab.try_config(best_cfg)
    emit("start", f"researcher {spec['version']} ({backend}), budget {spec['n_experiments']} experiments; "
                  f"live model scores {best:.3f} on validation",
         {"config": best_cfg, "val": best, "budget": int(spec["n_experiments"])})
    history = [(best_cfg, best)]
    tried = []
    budget = int(spec["n_experiments"])
    while budget > 0:
        if backend == "claude":
            batch = _claude_propose(spec, lab, champion_cfg, history, min(4, budget))
        elif backend == "ollama":
            batch = _ollama_propose(spec, lab, champion_cfg, history, min(4, budget), model, emit)
        else:
            batch = []
        if not batch:
            batch = _offline_propose(spec, best_cfg, rng)
        for cfg in batch:
            budget -= 1
            try:
                cfg = validate_config(cfg)
            except ValueError as e:
                tried.append(f"rejected config: {e}")
                emit("error", f"rejected config: {e}")
                continue
            score = lab.try_config(cfg)
            history.append((cfg, score))
            changed = {k: v for k, v in cfg.items() if best_cfg.get(k) != v}
            tried.append(f"{changed} -> val {score:.3f} ({score - best:+.3f})")
            emit("experiment", f"{changed or 'same as best'} -> val {score:.3f} ({score - best:+.3f})",
                 {"changed": changed, "val": score, "delta": score - best})
            if score > best:
                best, best_cfg = score, cfg
            if budget <= 0:
                break
    emit("done", f"best on validation {best:.3f}", {"config": best_cfg})
    return best_cfg, tried
