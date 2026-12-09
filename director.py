"""Layer 2: the Research Director. Improves how the researcher works.

One wave:
  1. Take the current default researcher spec (+ recent Layer 1 reports).
  2. Write K new spec variants (offline: mutate the knobs; claude: rewrite them).
  3. Run every candidate (incl. the current default) through Layer 1 on the SAME
     frozen data snapshot and the same starting champion, R times each.
  4. Score = mean reward from the locked Gate. Promote the best spec only if it
     beats the current default by a margin. Nothing here touches the live model.

It can change: n_experiments, explore_prob, mutate_k, param_weights, prompt.
It cannot change: locked/ (scoring, model space), data splits, cost weights.
"""
from __future__ import annotations

import copy
import json
import random

from pydantic import BaseModel

import researcher
from locked.score import Gate, Lab, Timer

PROMOTE_MARGIN = 2.0  # reward points; per-run rewards are noisy (std ~10), so demand a clear win


def _offline_variants(base: dict, k: int, rng: random.Random) -> list[dict]:
    out = []
    for _ in range(k):
        s = copy.deepcopy(base)
        s["n_experiments"] = max(2, min(24, s["n_experiments"] + rng.choice([-3, -2, 2, 3, 5])))
        s["explore_prob"] = round(min(0.95, max(0.0, s["explore_prob"] + rng.uniform(-0.3, 0.3))), 2)
        s["mutate_k"] = max(1, min(4, s["mutate_k"] + rng.choice([-1, 0, 1])))
        for key in rng.sample(list(s["param_weights"]), 3):
            s["param_weights"][key] = round(max(0.05, s["param_weights"][key] * rng.choice([0.3, 2.5])), 2)
        out.append(s)
    return out


class SpecDraft(BaseModel):
    n_experiments: int
    prompt: str


class SpecDrafts(BaseModel):
    specs: list[SpecDraft]


def _claude_variants(base: dict, k: int, reports: list[dict], lab) -> list[dict]:
    from llm import ask

    system = ("You are a research director. You improve the instructions and budget of an "
              "ML researcher agent so that its runs earn a higher reward. Reward = "
              "100*normalised test macro-F1 gain - 0.5*cost_usd - 0.1*minutes; each "
              "experiment costs about $0.02 plus LLM tokens.")
    slim = [{k2: r[k2] for k2 in ("researcher_version", "reward", "promoted", "cost_usd", "tried")}
            for r in reports[-10:]]
    user = (f"Current researcher spec:\n{json.dumps({'n_experiments': base['n_experiments'], 'prompt': base['prompt']}, indent=1)}\n\n"
            f"Recent researcher reports:\n{json.dumps(slim, indent=1)}\n\n"
            f"Write {k} different improved specs (n_experiments between 2 and 16).")
    parsed, cost = ask(system, user, SpecDrafts)
    lab.add_llm_cost(cost)
    out = []
    for d in (parsed.specs if parsed else [])[:k]:
        s = copy.deepcopy(base)
        s["n_experiments"] = max(2, min(16, d.n_experiments))
        s["prompt"] = d.prompt
        out.append(s)
    return out


def evaluate_spec(spec, ds, labelled, champion_cfg, repeats, seed, backend,
                  model=None, on_event=None, gate=None) -> dict:
    rewards, f1s, covs, tried = [], [], [], []
    gate = gate or Gate(ds, labelled)  # frozen snapshot, shared by every candidate
    for r in range(repeats):
        lab = Lab(ds, labelled)
        with Timer() as t:
            challenger, notes = researcher.run(spec, lab, champion_cfg, seed=seed * 100 + r, backend=backend,
                                               model=model, on_event=on_event)
        res = gate.judge(champion_cfg, challenger, lab.cost_usd, t.minutes)
        rewards.append(res["reward"])
        f1s.append(res["test_macro_f1_after"])
        covs.append(res["coverage_after"] - res["coverage_before"])
        tried.extend(notes[-3:])
    return {"mean_reward": round(sum(rewards) / repeats, 3), "rewards": rewards,
            "mean_test_f1": round(sum(f1s) / repeats, 4),
            "mean_coverage_gain": round(sum(covs) / repeats, 4), "sample_tried": tried[-6:]}


def run_wave(wave: int, default_spec: dict, reports: list[dict], ds, labelled, champion_cfg,
             backend="offline", k=4, repeats=3, seed=0) -> dict:
    rng = random.Random(seed + wave)
    meta_lab = Lab(ds, labelled)  # only used to meter the director's own LLM cost
    variants = (_claude_variants(default_spec, k, reports, meta_lab) if backend == "claude"
                else _offline_variants(default_spec, k, rng))
    for i, v in enumerate(variants):
        v["version"] = f"{default_spec['version'].split('.')[0]}.w{wave}.{i + 1}"
    candidates = [default_spec] + variants
    scored = []
    for c in candidates:
        res = evaluate_spec(c, ds, labelled, champion_cfg, repeats, seed + wave, backend)
        scored.append((c, res))
    incumbent = scored[0][1]["mean_reward"]
    best_spec, best_res = max(scored[1:], key=lambda x: x[1]["mean_reward"], default=scored[0])
    promote = bool(best_res["mean_reward"] >= incumbent + PROMOTE_MARGIN)
    new_default = copy.deepcopy(best_spec) if promote else default_spec
    if promote:
        new_default["version"] = f"v{int(default_spec['version'].split('.')[0][1:]) + 1}"
    return {
        "wave": wave, "incumbent": default_spec["version"], "incumbent_reward": incumbent,
        "candidates": [{"version": c["version"], **r} for c, r in scored],
        "promoted": promote, "new_default": new_default, "director_cost_usd": round(meta_lab.cost_usd, 3),
    }
