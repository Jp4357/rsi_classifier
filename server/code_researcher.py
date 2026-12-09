"""Layer 1 as code-writing researchers, fanned out in parallel (phases 3-4 of ROADMAP.md).

A wave (infinite-agentic-loop pattern; N = setting code_parallel, 1 = a single researcher):
  0. plan     an orchestrator (Claude Code, or Qwen, or a fixed pool) assigns each researcher a DIFFERENT
              direction aimed at the champion's validation errors, avoiding ideas that already lost.
  1-2.        each researcher gets its own run folder and works in parallel (below).
  3. select   the HOST measures each researcher's validation macro-F1 through the sandbox and picks the
              winner (no agent can win with a flattering metrics.json). Only the winner sees the test gate.

Each researcher (lane):
  1. prepare  runs/{run_id}/ gets CLAUDE.md, researcher_prompt.md, baseline_train.py, sandbox.sh and a
              brief.json (classes, counts, the champion's validation errors, budget, recent runs).
              train.csv / val.csv go to app_data/dev_data/{run_id}/ (never test or vault).
  2. research Claude Code (headless, your login) or a local Qwen loop writes hypothesis.txt + train.py
              and runs `bash sandbox.sh train.py`; the API runs it in the locked sandbox (sandbox_run).
  3. gate     locked/code_gate.judge_code scores runs/{run_id}/out through a fresh sandbox.
  4. publish  if promoted, out/ + train.py are copied to app_data/models/mN/ and served as a SandboxModel.
  5. ledger   report.json + patch.diff in the run folder, and a row in l1_runs.
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import local_llm
from locked import code_gate, sandbox
from locked.code_gate import SandboxModel
from locked.score import COST_PER_EXPERIMENT_USD, Gate, fit_calibrated

from . import claude_runner, engine, store

RUNS = store.ROOT / "runs"
TEMPLATE = store.ROOT / "researcher_ws"
DEV_DATA = store.APP_DIR / "dev_data"
ALLOWED_TOOLS = "Read,Write,Edit,Glob,Grep,TodoWrite,Bash(bash sandbox.sh:*)"
HEADLESS_PROMPT = ("Do one research run now. Follow CLAUDE.md step by step: read brief.json and "
                   "researcher_prompt.md, write hypothesis.txt and train.py, run `bash sandbox.sh train.py`, "
                   "iterate within the budget, leave your best model in out/, write notes.md, then stop.")
RUN_ID_RE = re.compile(r"^run_[0-9]{8}_[0-9]{6}(_[a-z0-9]+)?$")
SCRIPT_RE = re.compile(r"^[A-Za-z0-9_\-]+\.py$")

_lock = threading.Lock()
_runs: dict[str, dict] = {}   # run_id -> {"data": Path, "used": int, "max": int, "best_val": float}


def _event(kind: str, text: str, data: dict | None = None, lane: int | None = None,
           run_id: str | None = None) -> None:
    d = dict(data or {})
    if lane is not None:
        d["lane"] = lane
    if run_id:
        d["run_id"] = run_id
    engine.log_event("layer1", kind, text, d)


def _lane_emit(lane: int, run_id: str):
    return lambda kind, text, data=None: _event(kind, text, data, lane=lane, run_id=run_id)


# ------------------------------------------------------------------ champion info
def _champion(live: dict):
    """(champion for the gate: config dict or SandboxModel, short description, train.py text or None)."""
    cfg = json.loads(live["config"])
    if cfg.get("kind") == "sandbox":
        script = Path(live["path"]) / "train.py"
        return (engine.load_model(live["version"]), f"{live['version']}: agent-written model ({cfg.get('summary', '')})",
                script.read_text(encoding="utf-8") if script.is_file() else None)
    return cfg, f"{live['version']}: scikit-learn config {json.dumps(cfg)}", None


def _champion_val_errors(champion, ds, idx) -> dict:
    lab = set(idx)
    tr = [i for i in ds.rows("train") if i in lab]
    va = [i for i in ds.rows("val") if i in lab]
    Xva, yva = [ds.texts[i] for i in va], [ds.labels[i] for i in va]
    if isinstance(champion, dict):
        model = fit_calibrated(champion, [ds.texts[i] for i in tr], [ds.labels[i] for i in tr], Xva, yva)
    else:
        model = champion
    pred, conf = model.predict_conf(Xva)
    from locked.score import macro_f1
    errs = [(t, y, p, float(c)) for t, y, p, c in zip(Xva, yva, pred, conf) if y != p]
    pairs = Counter(f"{y} -> {p}" for _, y, p, _ in errs)
    return {"val_macro_f1": round(macro_f1(yva, pred, ds.classes), 4),
            "val_errors": len(errs), "val_rows": len(yva),
            "confusions": dict(pairs.most_common(8)),
            "error_examples": [{"text": t[:240], "true": y, "pred": p, "confidence": round(c, 3)}
                               for t, y, p, c in errs[:15]]}


def _history(n: int = 8) -> list[dict]:
    out = []
    for r in store.q("SELECT report FROM l1_runs ORDER BY id DESC LIMIT 30"):
        rep = json.loads(r["report"])
        if rep.get("run_id"):
            out.append({k: rep.get(k) for k in ("run_id", "backend", "hypothesis", "val_macro_f1",
                                                "test_macro_f1_before", "test_macro_f1_after", "promoted",
                                                "checks")})
        if len(out) >= n:
            break
    return out


# ------------------------------------------------------------------ prepare
def _context(ds, idx, live: dict) -> dict:
    champion, desc, champ_script = _champion(live)
    return {"champion": champion, "desc": desc, "script": champ_script,
            "errors": _champion_val_errors(champion, ds, idx), "history": _history()}


def prepare_lane(ctx: dict, ds, idx, run_id: str, lane: int, direction: str | None,
                 others: list[str]) -> Path:
    run_dir = RUNS / run_id
    (run_dir / "out").mkdir(parents=True, exist_ok=True)
    for f in ("CLAUDE.md", "researcher_prompt.md", "baseline_train.py"):
        shutil.copy(TEMPLATE / f, run_dir / f)
    if direction:
        with open(run_dir / "researcher_prompt.md", "a", encoding="utf-8") as f:
            f.write(f"\n## Your assigned direction (researcher {lane + 1} of {len(others) + 1})\n\n{direction}\n\n"
                    "Stay on this direction. Other researchers are exploring these in parallel, so don't duplicate them:\n"
                    + "".join(f"- {o}\n" for o in others))
    (run_dir / "sandbox.sh").write_text((TEMPLATE / "sandbox.sh").read_text(encoding="utf-8")
                                        .replace("__RUN_ID__", run_id), encoding="utf-8", newline="\n")
    data_dir = DEV_DATA / run_id
    counts = code_gate.export_dev_data(ds, idx, data_dir)
    if ctx["script"]:
        (run_dir / "champion_train.py").write_text(ctx["script"], encoding="utf-8")
    lab = set(idx)
    brief = {
        "run_id": run_id, "lane": lane, "assigned_direction": direction, "classes": ds.classes,
        "label_counts": {s_: dict(Counter(ds.labels[i] for i in ds.rows(s_) if i in lab)) for s_ in ("train", "val")},
        "rows": counts,
        "champion": {"description": ctx["desc"], **ctx["errors"],
                     "script": "champion_train.py" if ctx["script"] else None},
        "budget": {"sandbox_runs": int(store.get("code_max_sandbox_runs")),
                   "sandbox_timeout_s": int(store.get("code_sandbox_timeout_s")),
                   "minutes": int(store.get("code_timeout_min"))},
        "recent_runs": ctx["history"],
        "promotion_rule": "the best researcher of this wave (by validation, measured by the host) goes to a locked "
                          "gate that publishes it only if it beats the champion on hidden test data (macro-F1 "
                          "+0.005 with 80% bootstrap confidence, or +5 pt auto-accept coverage) and no class loses "
                          "more than 0.10 F1",
    }
    (run_dir / "brief.json").write_text(json.dumps(brief, indent=2), encoding="utf-8")
    with _lock:
        _runs[run_id] = {"data": data_dir, "used": 0, "max": brief["budget"]["sandbox_runs"], "lane": lane,
                         "best_val": None, "champion_val": ctx["errors"]["val_macro_f1"]}
    return run_dir


# ------------------------------------------------------------------ sandbox endpoint
def sandbox_run(run_id: str, script: str) -> dict:
    """Called by `bash sandbox.sh <script>` (via the API). Runs the script in the locked sandbox."""
    if not RUN_ID_RE.match(run_id or "") or not SCRIPT_RE.match(script or ""):
        raise ValueError("bad run_id or script name")
    with _lock:
        meta = _runs.get(run_id)
        if not meta:
            raise RuntimeError("this research run is not active")
        if meta["used"] >= meta["max"]:
            raise RuntimeError(f"sandbox budget used up ({meta['max']} runs); leave your best model in out/ and stop")
        meta["used"] += 1
        n, left = meta["used"], meta["max"] - meta["used"]
    run_dir = RUNS / run_id
    if not (run_dir / script).is_file():
        raise ValueError(f"{script} not found in the run folder")
    lane = meta["lane"]
    _event("sandbox", f"sandbox run {n}: python {script}", {"run": n, "runs_left": left}, lane, run_id)
    res = sandbox.run(["python", script], mounts=[(run_dir, "/work", True), (meta["data"], "/data", False)],
                      timeout=int(store.get("code_sandbox_timeout_s")), label=run_id)
    with open(run_dir / "console.log", "a", encoding="utf-8") as f:
        f.write(f"\n===== sandbox run {n}: python {script} | exit {res.exit_code} | {res.seconds}s"
                f"{' | TIMED OUT' if res.timed_out else ''} =====\n{res.log}\n")
    metrics = sandbox.read_json(run_dir / "out" / "metrics.json") if res.ok else None
    val = metrics.get("val_macro_f1") if isinstance(metrics, dict) else None
    if isinstance(val, (int, float)):
        with _lock:
            meta["best_val"] = val if meta["best_val"] is None else max(meta["best_val"], val)
        _event("experiment", f"sandbox run {n}: val macro-F1 {val:.3f} ({val - meta['champion_val']:+.3f} vs champion)",
               {"val": float(val), "delta": float(val - meta["champion_val"]), "seconds": res.seconds, "run": n,
                "log_tail": res.log[-700:]}, lane, run_id)
    else:
        last = (res.log.strip().splitlines() or [""])[-1][:300]
        _event("error", f"sandbox run {n} {'timed out' if res.timed_out else f'failed (exit {res.exit_code})'}: {last}",
               {"run": n, "sandbox_failed": True, "log_tail": res.log[-700:]}, lane, run_id)
    return {"run": n, "runs_left": left, "exit_code": res.exit_code, "timed_out": res.timed_out,
            "seconds": res.seconds, "val_macro_f1": val, "log": res.log[-4000:]}


def format_text(r: dict) -> str:
    head = (f"sandbox run {r['run']} | exit {r['exit_code']}{' (TIMED OUT)' if r['timed_out'] else ''} | "
            f"{r['seconds']}s | runs left {r['runs_left']}"
            + (f" | val_macro_f1 {r['val_macro_f1']:.4f}" if isinstance(r.get("val_macro_f1"), (int, float)) else ""))
    return f"{head}\n{'-' * 60}\n{r['log']}"


# ------------------------------------------------------------------ Qwen loop (fallback)
QWEN_SCHEMA = {"type": "object", "properties": {"hypothesis": {"type": "string"}, "code": {"type": "string"}},
               "required": ["hypothesis", "code"]}


def _qwen_research(run_id: str, run_dir: Path, errors: dict, model: str, deadline: float, emit=None) -> None:
    _event = emit or (lambda kind, text, data=None: globals()["_event"](kind, text, data))  # noqa: N806
    contract = (TEMPLATE / "CLAUDE.md").read_text(encoding="utf-8").split("## The contract your train.py must keep")[1]
    contract = contract.split("## A run, step by step")[0]
    system = ("You are an ML engineer. Write ONE complete Python training script.\n"
              + (run_dir / "researcher_prompt.md").read_text(encoding="utf-8") + "\nContract:" + contract)
    base = (run_dir / "baseline_train.py").read_text(encoding="utf-8")
    best, last_code, last_log = None, base, ""
    for attempt in range(1, int(store.get("code_max_sandbox_runs")) + 1):
        if time.time() > deadline:
            _event("error", "time budget used up")
            break
        user = (f"Champion validation macro-F1: {errors['val_macro_f1']}. Its most common confusions: "
                f"{errors['confusions']}. Error examples: {json.dumps(errors['error_examples'][:6])}\n\n"
                f"Current script:\n```python\n{last_code}\n```\n"
                + (f"\nIts sandbox output (tail):\n{last_log[-1500:]}\n" if last_log else "")
                + ("\nFix the error." if last_log and "Traceback" in last_log else
                   "\nPropose ONE change that should raise validation macro-F1, and return the full new script."))
        _event("thinking", f"asking {model} for train.py (attempt {attempt})")
        try:
            out = local_llm.ask_json(system, user, QWEN_SCHEMA, model=model)
        except Exception as e:  # noqa: BLE001
            _event("error", f"local model failed: {e}")
            break
        code, hyp = str(out.get("code", "")), str(out.get("hypothesis", ""))
        if "joblib.dump" not in code:
            _event("error", "the script does not save out/model.joblib; asking again")
            last_log = "The script must call joblib.dump(model, 'out/model.joblib')."
            continue
        _event("plan", hyp)
        (run_dir / "train.py").write_text(code, encoding="utf-8")
        (run_dir / "hypothesis.txt").write_text(hyp, encoding="utf-8")
        try:
            r = sandbox_run(run_id, "train.py")
        except RuntimeError:
            break
        last_code, last_log = code, r["log"]
        val = r.get("val_macro_f1")
        if isinstance(val, (int, float)) and (best is None or val > best[0]):
            best = (val, code, hyp)
            shutil.copytree(run_dir / "out", run_dir / "best_out", dirs_exist_ok=True)
    if best:  # leave the best version's model in out/, as the Claude procedure does
        shutil.rmtree(run_dir / "out", ignore_errors=True)
        shutil.copytree(run_dir / "best_out", run_dir / "out")
        (run_dir / "train.py").write_text(best[1], encoding="utf-8")
        (run_dir / "hypothesis.txt").write_text(best[2], encoding="utf-8")
        (run_dir / "notes.md").write_text(f"Best of {attempt} Qwen attempts: val macro-F1 {best[0]:.4f}\n",
                                          encoding="utf-8")


# ------------------------------------------------------------------ publish
def _publish(model: SandboxModel, run_id: str, run_dir: Path, summary: str, n_labels: int) -> str:
    n = (store.one("SELECT MAX(n) n FROM models") or {}).get("n") or 0
    version = f"m{n + 1}"
    dest = store.MODELS_DIR / version
    shutil.copytree(run_dir / "out", dest)                     # immutable copy; the run folder can change
    for f in ("train.py", "hypothesis.txt"):
        if (run_dir / f).is_file():
            shutil.copy(run_dir / f, dest / f)
    served = SandboxModel(dest, model.classes_, model.temperature)
    served._cache.update(model._cache)
    cfg = {"kind": "sandbox", "run_id": run_id, "features": "code", "clf": summary[:60],
           "summary": summary[:200], "classes": list(model.classes_)}
    store.x("UPDATE models SET live=0")
    store.x("INSERT INTO models (version, n, config, source, n_labels, path, live, created_at, temperature) "
            "VALUES (?,?,?,?,?,?,1,?,?)", (version, n + 1, json.dumps(cfg), "layer1", n_labels, str(dest),
                                           store.now(), model.temperature))
    engine._model_cache[version] = served
    return version


def _summary_of(script: str) -> str:
    names = re.findall(r"\b(LogisticRegression|LinearSVC|SGDClassifier|ComplementNB|MultinomialNB|LGBMClassifier|"
                       r"XGBClassifier|VotingClassifier|StackingClassifier|CalibratedClassifierCV|RidgeClassifier|"
                       r"TruncatedSVD|TfidfVectorizer|CountVectorizer|HashingVectorizer)\b", script)
    return " + ".join(dict.fromkeys(names)) or "custom pipeline"


# ------------------------------------------------------------------ plan (orchestrator)
DIRECTION_POOL = [
    "Character n-grams tuned for typos (char_wb 2-6, min_df) with a regularized logistic regression",
    "Rare-class focus: class weights or resampling so 'security' is recalled without losing precision",
    "A calibrated linear SVM (CalibratedClassifierCV) for sharper, better-calibrated confidences",
    "Soft-voting ensemble of two different linear models on word and character features",
    "LightGBM or XGBoost on TruncatedSVD-reduced TF-IDF features",
    "Feature selection (chi2 / SelectKBest) to drop noisy tokens before a linear model",
    "SGDClassifier with modified_huber loss and elasticnet regularization, tuned by cross-validation",
    "Stacking: linear models' probabilities combined by a small meta-classifier",
]
PLAN_SCHEMA = {"type": "object", "properties": {"directions": {"type": "array", "items": {"type": "string"}}},
               "required": ["directions"]}


def _plan(backend: str, ctx: dict, n: int, wave_id: str) -> tuple[list[str], str]:
    """Return n distinct directions and who chose them."""
    tried = [h.get("hypothesis") for h in ctx["history"] if h.get("hypothesis")]
    fallback = [d for d in DIRECTION_POOL if not any(d[:30].lower() in (t or "").lower() for t in tried)]
    fallback = (fallback + DIRECTION_POOL)[:n]
    brief = {"n": n, "champion": ctx["desc"], "champion_errors": {k: ctx["errors"][k] for k in
                                                                   ("val_macro_f1", "confusions", "error_examples")},
             "recent_runs": ctx["history"], "idea_pool": DIRECTION_POOL,
             "constraints": "CPU only scikit-learn / LightGBM / XGBoost, no neural nets, no network, "
                            "the saved model may contain only library classes"}
    try:
        if backend == "claude_code":
            wdir = RUNS / wave_id
            wdir.mkdir(parents=True, exist_ok=True)
            (wdir / "planner_brief.json").write_text(json.dumps(brief, indent=2), encoding="utf-8")
            prompt = (f"You are the orchestrator of {n} parallel ML researchers. Read planner_brief.json. "
                      f"Write directions.json: a JSON list of exactly {n} strings. Each is ONE distinct, testable "
                      "research direction (one sentence) aimed at the champion's validation errors. Make them "
                      "genuinely different from each other and from ideas in recent_runs that did not win. "
                      "Then stop. Keep any message to one line.")
            claude_runner.run(wdir, prompt, "Read,Write", max_turns=6, timeout_s=180,
                              emit=lambda k, t, d=None: _event(k, t, d) if k in ("say", "error") else None)
            got = json.loads((wdir / "directions.json").read_text(encoding="utf-8"))
            who = "Claude Code orchestrator"
        else:
            got = local_llm.ask_json("You plan parallel ML experiments. Answer in JSON.",
                                     f"Give exactly {n} distinct research directions (one sentence each) for this "
                                     f"text classifier:\n{json.dumps(brief)[:6000]}", PLAN_SCHEMA,
                                     model=store.get("ollama_model"))["directions"]
            who = f"{store.get('ollama_model')} orchestrator"
        got = [str(d).strip()[:400] for d in got if str(d).strip()]
        if len(got) >= n:
            return got[:n], who
    except Exception as e:  # noqa: BLE001 - any planner failure falls back to the pool
        _event("error", f"planner failed ({e}); using the idea pool")
    return fallback, "idea pool"


# ------------------------------------------------------------------ one researcher
def _lane(backend: str, ctx: dict, run_id: str, run_dir: Path, lane: int, deadline: float) -> dict:
    emit = _lane_emit(lane, run_id)
    t0 = time.time()
    emit("lane_start", f"researcher {lane + 1} started", {"direction": json.loads(
        (run_dir / "brief.json").read_text(encoding="utf-8")).get("assigned_direction")})
    info: dict = {}
    try:
        if backend == "claude_code":
            info = claude_runner.run(run_dir, HEADLESS_PROMPT, ALLOWED_TOOLS,
                                     max_turns=int(store.get("code_max_turns")),
                                     timeout_s=max(60, int(deadline - time.time())), emit=emit)
        else:
            _qwen_research(run_id, run_dir, ctx["errors"], store.get("ollama_model"), deadline, emit=emit)
    except Exception as e:  # noqa: BLE001 - one broken lane must not sink the wave
        emit("error", f"researcher {lane + 1} crashed: {e}")
    finally:
        with _lock:
            meta = _runs.pop(run_id, {"used": 0, "best_val": None})
    script = (run_dir / "train.py").read_text(encoding="utf-8") if (run_dir / "train.py").is_file() else ""
    hyp = (run_dir / "hypothesis.txt").read_text(encoding="utf-8").strip() if (run_dir / "hypothesis.txt").is_file() else ""
    base_name, base = ("champion_train.py", ctx["script"]) if ctx["script"] else (
        "baseline_train.py", (run_dir / "baseline_train.py").read_text(encoding="utf-8"))
    diff = "".join(difflib.unified_diff(base.splitlines(True), script.splitlines(True), base_name, "train.py"))
    (run_dir / "patch.diff").write_text(diff, encoding="utf-8")
    shutil.rmtree(DEV_DATA / run_id, ignore_errors=True)
    res = {"lane": lane, "run_id": run_id, "hypothesis": hyp, "script": script, "sandbox_runs": meta["used"],
           "claimed_val": meta["best_val"], "claude": info, "seconds": round(time.time() - t0, 1),
           "token_cost_usd": float(info.get("total_cost_usd") or 0.0),
           "code_diff_lines": sum(1 for ln in diff.splitlines() if ln[:1] in "+-" and ln[:3] not in ("+++", "---"))}
    emit("lane_done", f"researcher {lane + 1} finished: {meta['used']} sandbox runs, its own best val "
                      + (f"{meta['best_val']:.3f}" if meta["best_val"] is not None else "none"),
         {k: res[k] for k in ("sandbox_runs", "claimed_val", "seconds", "hypothesis")})
    return res


# ------------------------------------------------------------------ one Layer 1 run = one wave
def run_layer1(backend: str) -> str:
    live = engine.live_model()
    ds, idx = engine.labelled_dataset()
    t0 = time.time()
    n = max(1, min(4, int(store.get("code_parallel"))))
    wave_id = f"run_{datetime.now():%Y%m%d_%H%M%S}"
    ctx = _context(ds, idx, live)
    budget = int(store.get("code_max_sandbox_runs"))
    who = "Claude Code" if backend == "claude_code" else store.get("ollama_model")
    _event("start", f"{wave_id}: {n} {who} researcher{'s' if n > 1 else ''} write training code; champion "
                    f"{live['version']} scores {ctx['errors']['val_macro_f1']:.3f} on validation "
                    f"({ctx['errors']['val_errors']} errors); {budget} sandbox runs each",
           {"val": ctx["errors"]["val_macro_f1"], "budget": budget * n, "wave_id": wave_id})
    if n > 1:
        directions, planner = _plan(backend, ctx, n, wave_id)
    else:
        directions, planner = [None], "none"
    run_ids = [wave_id if n == 1 else f"{wave_id}_r{k + 1}" for k in range(n)]
    dirs = [prepare_lane(ctx, ds, idx, rid, k, d, [o for o in directions if o and o != d])
            for k, (rid, d) in enumerate(zip(run_ids, directions))]
    _event("wave_start", f"{planner} assigned {n} direction{'s' if n > 1 else ''}" if n > 1 else "one researcher",
           {"wave_id": wave_id, "planner": planner, "budget": budget, "champion_val": ctx["errors"]["val_macro_f1"],
            "lanes": [{"lane": k, "run_id": rid, "direction": d} for k, (rid, d) in enumerate(zip(run_ids, directions))]})

    deadline = t0 + int(store.get("code_timeout_min")) * 60
    results: list[dict] = [None] * n  # type: ignore[list-item]

    def work(k):
        results[k] = _lane(backend, ctx, run_ids[k], dirs[k], k, deadline)

    threads = [threading.Thread(target=work, args=(k,), name=f"lane-{k}") for k in range(n)]
    for th in threads:
        th.start()
        time.sleep(2)  # stagger Claude Code start-up a little
    for th in threads:
        th.join()

    # select: the host measures validation itself; only the winner goes to the test gate
    gate = Gate(ds, idx)
    for r in results:
        r["val_host"] = code_gate.host_val_score(gate, dirs[r["lane"]] / "out", label=r["run_id"])
        _event("lane_val", f"researcher {r['lane'] + 1}: host-measured val macro-F1 "
                           + (f"{r['val_host']:.3f}" if r["val_host"] is not None else "n/a (no usable model)"),
               {"val_host": r["val_host"], "claimed_val": r["claimed_val"]}, r["lane"], r["run_id"])
    scored = [r for r in results if r["val_host"] is not None]
    minutes = (time.time() - t0) / 60
    cost = sum(r["token_cost_usd"] for r in results) + COST_PER_EXPERIMENT_USD * sum(r["sandbox_runs"] for r in results)
    winner = max(scored, key=lambda r: r["val_host"]) if scored else None
    if winner:
        _event("winner", f"researcher {winner['lane'] + 1} wins validation ({winner['val_host']:.3f}); "
                         "sending it to the locked test gate", {"val_host": winner["val_host"]},
               winner["lane"], winner["run_id"])
    _event("done", f"wave finished: {sum(r['sandbox_runs'] for r in results)} sandbox runs across {n} researchers",
           {"config": {"script": "train.py"}})

    win_dir = dirs[winner["lane"]] if winner else dirs[0]
    res = code_gate.judge_code(gate, ctx["champion"], win_dir / "out", cost, minutes)
    model = res.pop("_model", None)
    _event("gate", f"locked gate: test F1 {res.get('test_macro_f1_before', 0):.3f} -> "
                   f"{res.get('test_macro_f1_after') or 0:.3f}: " + ("PUBLISH" if res["promoted"] else "keep champion")
                   + "".join(f" | {c}" for c in res["checks"] if c.startswith("FAIL")),
           {k: v for k, v in res.items() if k != "predict_log"}, winner["lane"] if winner else None,
           winner["run_id"] if winner else None)
    new_version = None
    if res["promoted"] and model is not None and winner:
        new_version = _publish(model, winner["run_id"], win_dir, _summary_of(winner["script"]), len(idx))
        engine.rescore()
    engine.refresh_model_scores()

    w = winner or results[0]
    lanes = [{k: r[k] for k in ("lane", "run_id", "hypothesis", "sandbox_runs", "claimed_val", "val_host", "seconds",
                                "code_diff_lines", "token_cost_usd")} | {"direction": directions[r["lane"]],
                                                                         "winner": r is winner} for r in results]
    report = {
        "run_id": w["run_id"], "wave_id": wave_id, "researcher_version": "code-v0", "backend": backend,
        "parallel": n, "planner": planner, "lanes": lanes,
        "champion_version": live["version"], "new_version": new_version, "labels": len(idx),
        "experiments": sum(r["sandbox_runs"] for r in results), "hypothesis": w["hypothesis"],
        "tried": [f"R{r['lane'] + 1}: {(r['hypothesis'] or directions[r['lane']] or '')[:200]} -> val "
                  + (f"{r['val_host']:.3f}" if r["val_host"] is not None else "n/a") for r in results],
        "val_macro_f1": w["val_host"], "code_diff_lines": w["code_diff_lines"],
        "token_cost_usd": round(sum(r["token_cost_usd"] for r in results), 4),
        "runtime_seconds": round(time.time() - t0, 1), "champion_val_macro_f1": ctx["errors"]["val_macro_f1"], **res,
    }
    report.setdefault("test_macro_f1_after", report.get("test_macro_f1_before"))
    report.setdefault("coverage_after", report.get("coverage_before"))
    report.setdefault("bootstrap_win_rate", 0.0)
    (RUNS / wave_id).mkdir(parents=True, exist_ok=True)
    (RUNS / wave_id / ("report.json" if n == 1 else "wave_report.json")).write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    store.x("INSERT INTO l1_runs (created_at, report) VALUES (?,?)", (store.now(), json.dumps(report, default=str)))
    verdict = f"published {new_version}" if new_version else "champion kept"
    return (f"{wave_id}: {n} researcher(s), winner R{w['lane'] + 1} val {w['val_host'] or 0:.3f}; test F1 "
            f"{res.get('test_macro_f1_before', 0):.3f} -> {report['test_macro_f1_after'] or 0:.3f}, {verdict}, "
            f"reward {res['reward']:.1f}")
