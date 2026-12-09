"""Layer 2 director run by YOUR Claude Code (headless `claude -p`, your normal login, no API key).

A wave:
  start   backend freezes today's labels, scores the current researcher (baseline), and writes
          the director workspace: wave.json, current_spec.json, reports.json, hypotheses.md
  agent   Claude Code reads the reports, writes hypotheses and candidate researcher specs, and
          runs `bash evaluate.sh eval <file>`; the BACKEND runs Layer 1 on the frozen snapshot
          and the locked Gate computes the reward (Claude never sees data, only scores)
  finish  Claude writes decision.json; the backend re-checks the pick against its own measured
          scores and the promotion margin, then promotes (or waits for human approval)

The same workspace works interactively: open a terminal in director_ws/ and run `claude`,
then `/director`.
"""
from __future__ import annotations

import json
import threading
import time

import director
from locked.model_space import SCHEMA
from locked.score import Gate

from . import claude_runner, engine, store

WS = store.ROOT / "director_ws"
PROMOTE_MARGIN = director.PROMOTE_MARGIN
ALLOWED_TOOLS = "Read,Write,Edit,Glob,Grep,TodoWrite,Task,Agent,Bash(bash evaluate.sh:*)"
HEADLESS_PROMPT = (
    "Run one research-director wave now. Follow CLAUDE.md step by step. "
    "The wave has already been started for you. Finish with `bash evaluate.sh finish`."
)

_lock = threading.RLock()
_wave: dict | None = None


# ------------------------------------------------------------------ helpers
def _event(kind: str, text: str, data: dict | None = None) -> None:
    engine.log_event("layer2", kind, text, data)


def validate_spec(cand: dict, base: dict) -> dict:
    """Clamp a candidate to the fields Layer 2 may change. Unknown fields are ignored."""
    spec = json.loads(json.dumps(base))
    if "n_experiments" in cand:
        spec["n_experiments"] = max(2, min(16, int(cand["n_experiments"])))
    if "explore_prob" in cand:
        spec["explore_prob"] = round(max(0.0, min(1.0, float(cand["explore_prob"]))), 3)
    if "mutate_k" in cand:
        spec["mutate_k"] = max(1, min(4, int(cand["mutate_k"])))
    if isinstance(cand.get("param_weights"), dict):
        for k, v in cand["param_weights"].items():
            if k in SCHEMA:
                spec["param_weights"][k] = round(max(0.05, min(5.0, float(v))), 3)
    if isinstance(cand.get("prompt"), str) and cand["prompt"].strip():
        spec["prompt"] = cand["prompt"].strip()[:4000]
    return spec


def _slim_report(r: dict) -> dict:
    keys = ("researcher_version", "backend", "labels", "experiments", "test_macro_f1_before",
            "test_macro_f1_after", "coverage_before", "coverage_after", "reward", "promoted", "cost_usd")
    out = {k: r.get(k) for k in keys}
    out["tried"] = r.get("tried", [])[-6:]
    return out


def _write(name: str, obj) -> None:
    (WS / name).write_text(json.dumps(obj, indent=2) if not isinstance(obj, str) else obj, encoding="utf-8")


def status() -> dict:
    with _lock:
        if not _wave:
            return {"open": False}
        return {"open": True, "wave": _wave["no"], "incumbent": _wave["incumbent"]["version"],
                "incumbent_reward": _wave["incumbent_reward"], "evals": len(_wave["evals"]),
                "max_evals": _wave["max_evals"], "backend": _wave["backend"]}


# ------------------------------------------------------------------ start
def start_wave() -> dict:
    global _wave
    with _lock:
        if _wave:
            return status()
        live = engine.live_model()
        if not live or not engine.readiness()["layer1"]:
            raise RuntimeError("Layer 1 is not ready yet (needs a live model and enough test/val labels)")
        ds, idx = engine.labelled_dataset()
        spec = engine.default_spec()
        backend, model = engine.layer1_backend()
        no = (store.one("SELECT COUNT(*) n FROM l2_waves")["n"] or 0) + 1
        _wave = {"no": no, "ds": ds, "idx": idx, "champion": engine.search_seed_config(), "incumbent": spec,
                 "repeats": int(store.get("director_repeats")), "max_evals": int(store.get("director_max_evals")),
                 "backend": backend, "model": model, "gate": Gate(ds, idx), "evals": [],
                 "incumbent_reward": None, "started": time.time()}
    _event("start", f"wave {no}: frozen snapshot of {len(idx)} labels; scoring current researcher "
                    f"{spec['version']} as the baseline ({_wave['repeats']} Layer 1 runs, {backend})")
    base = director.evaluate_spec(spec, ds, idx, _wave["champion"], _wave["repeats"], seed=no, backend=backend,
                                  model=model, gate=_wave["gate"], on_event=engine.layer1_event)
    with _lock:
        _wave["incumbent_reward"] = base["mean_reward"]
        _wave["incumbent_result"] = base
    _event("baseline", f"baseline {spec['version']}: mean reward {base['mean_reward']:.1f}", base)

    WS.mkdir(exist_ok=True)
    for sub in ("candidates", "results"):
        d = WS / sub
        d.mkdir(exist_ok=True)
        for f in d.glob("*.json"):
            f.unlink()
    (WS / "decision.json").unlink(missing_ok=True)
    if not (WS / "hypotheses.md").exists():
        _write("hypotheses.md", "# Hypothesis log\n\nOne entry per tested idea: hypothesis -> change -> "
                                "measured reward vs baseline -> verdict.\n")
    _write("current_spec.json", spec)
    _write("reports.json", [_slim_report(r) for r in engine.layer1_reports()[-12:]])
    _write("wave.json", {
        "wave": no, "status": "open",
        "layer1_backend": backend, "layer1_model": model if backend == "ollama" else None,
        "levers_that_matter": ("prompt and n_experiments (the local LLM reads the prompt)" if backend == "ollama"
                               else "n_experiments, explore_prob, mutate_k, param_weights (no LLM reads the prompt)"),
        "baseline": {"version": spec["version"], "mean_reward": base["mean_reward"],
                     "rewards": base["rewards"], "mean_coverage_gain": base["mean_coverage_gain"]},
        "promotion_rule": f"winner's mean reward must beat the baseline by >= {PROMOTE_MARGIN}",
        "evaluations_allowed": _wave["max_evals"], "repeats_per_evaluation": _wave["repeats"],
        "reward": "100*normalised test macro-F1 gain + 50*coverage gain - 0.5*cost_usd - 0.1*minutes",
    })
    return status()


# ------------------------------------------------------------------ evaluate
def evaluate(cand: dict) -> dict:
    with _lock:
        if not _wave or _wave["incumbent_reward"] is None:
            raise RuntimeError("no open wave; run `bash evaluate.sh start` first")
        if len(_wave["evals"]) >= _wave["max_evals"]:
            raise RuntimeError(f"evaluation budget used up ({_wave['max_evals']}); write decision.json and finish")
        k = len(_wave["evals"]) + 1
        version = f"{_wave['incumbent']['version'].split('.')[0]}.w{_wave['no']}.c{k}"
        spec = validate_spec(cand, _wave["incumbent"])
        spec["version"] = version
        slot = {"version": version, "spec": spec, "hypothesis": str(cand.get("hypothesis", ""))[:1000],
                "result": None}
        _wave["evals"].append(slot)
        w = _wave
    _event("evaluate", f"evaluating {version}: {slot['hypothesis'] or 'no hypothesis given'}",
           {"spec": {k2: spec[k2] for k2 in ("n_experiments", "explore_prob", "mutate_k")}})
    res = director.evaluate_spec(spec, w["ds"], w["idx"], w["champion"], w["repeats"], seed=w["no"],
                                 backend=w["backend"], model=w["model"], gate=w["gate"],
                                 on_event=engine.layer1_event)
    slot["result"] = res
    out = {"version": version, "mean_reward": res["mean_reward"], "rewards": res["rewards"],
           "baseline_mean_reward": w["incumbent_reward"], "beats_baseline_by": round(res["mean_reward"] - w["incumbent_reward"], 3),
           "mean_coverage_gain": res["mean_coverage_gain"], "sample_tried": res["sample_tried"],
           "evaluations_left": w["max_evals"] - len(w["evals"])}
    _write(f"results/{version}.json", {**out, "spec": spec, "hypothesis": slot["hypothesis"]})
    _event("result", f"{version}: mean reward {res['mean_reward']:.1f} (baseline {w['incumbent_reward']:.1f})", out)
    return out


# ------------------------------------------------------------------ finish
def finish_wave(claude_info: dict | None = None) -> str:
    global _wave
    with _lock:
        w, _wave = _wave, None
    if not w:
        return "no open wave"
    decision = {}
    try:
        decision = json.loads((WS / "decision.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        decision = {"winner": None, "reason": "decision.json missing or invalid"}
    measured = {e["version"]: e for e in w["evals"] if e["result"]}
    pick = measured.get(decision.get("winner") or "")
    ok = bool(pick and pick["result"]["mean_reward"] >= w["incumbent_reward"] + PROMOTE_MARGIN)
    verdict = ("rejected: winner was never evaluated" if decision.get("winner") and not pick else
               "no change proposed" if not decision.get("winner") else
               "accepted" if ok else f"rejected: did not beat baseline by {PROMOTE_MARGIN}")
    pending = promoted = False
    new_version = None
    if ok:
        n = int(w["incumbent"]["version"].split(".")[0].lstrip("v") or 0) + 1
        new_spec = dict(pick["spec"], version=f"v{n}", derived_from=pick["version"])
        new_version = new_spec["version"]
        if store.get("director_requires_approval"):
            store.put("pending_spec", {"spec": new_spec, "wave": w["no"], "reason": decision.get("reason", ""),
                                       "mean_reward": pick["result"]["mean_reward"],
                                       "baseline_reward": w["incumbent_reward"]})
            pending = True
        else:
            engine.set_default_spec(new_spec)
            promoted = True
    report = {
        "wave": w["no"], "director": "claude_code", "incumbent": w["incumbent"]["version"],
        "incumbent_reward": w["incumbent_reward"],
        "candidates": [{"version": w["incumbent"]["version"], "mean_reward": w["incumbent_reward"],
                        "mean_test_f1": w["incumbent_result"]["mean_test_f1"], "hypothesis": "current researcher"}]
        + [{"version": e["version"], "mean_reward": e["result"]["mean_reward"],
            "mean_test_f1": e["result"]["mean_test_f1"], "hypothesis": e["hypothesis"]}
           for e in w["evals"] if e["result"]],
        "decision": decision, "verdict": verdict, "promoted": promoted, "pending_approval": pending,
        "new_default_version": new_version or w["incumbent"]["version"],
        "minutes": round((time.time() - w["started"]) / 60, 1), "claude": claude_info or {},
    }
    store.x("INSERT INTO l2_waves (created_at, report) VALUES (?,?)", (store.now(), json.dumps(report)))
    try:
        wave_file = json.loads((WS / "wave.json").read_text(encoding="utf-8"))
        _write("wave.json", {**wave_file, "status": "closed", "verdict": verdict})
    except (OSError, json.JSONDecodeError):
        pass
    msg = (f"wave {w['no']}: Claude Code picked {decision.get('winner') or 'nothing'} -> {verdict}"
           + (f"; {new_version} awaiting approval" if pending else f"; {new_version} is now default" if promoted else ""))
    _event("finish", msg, {"verdict": verdict, "reason": decision.get("reason")})
    return msg


# ------------------------------------------------------------------ headless run
def run_headless_wave() -> str:
    if not claude_runner.available():
        return "skipped: Claude Code CLI (`claude`) not found on PATH"
    try:
        start_wave()
    except RuntimeError as e:
        return f"skipped: {e}"
    _event("claude", "launching your Claude Code as the director (headless, your login)")
    info = claude_runner.run(WS, HEADLESS_PROMPT, ALLOWED_TOOLS, max_turns=60,
                             timeout_s=int(store.get("director_timeout_min")) * 60, emit=_event)
    return finish_wave(info)  # no-op message if Claude already ran `bash evaluate.sh finish`
