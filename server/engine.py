"""Model lifecycle for the app: bootstrap, scoring, review routing, Layer 1 and Layer 2.

All heavy work runs on one background worker thread (see jobs below), so the
API stays responsive and only one job touches models at a time.
"""
from __future__ import annotations

import json
import queue
import time
import threading
import traceback

import joblib

import data
import director
import researcher
from locked.model_space import DEFAULT
from locked.score import CalibratedModel, Gate, Lab, Timer, fit_calibrated

from . import store

MIN_TRAIN_LABELS = 10      # before the first (bootstrap) model is trained
MIN_TEST_LABELS = 10       # before Layer 1 can be judged on held-out rows
MIN_VAL_LABELS = 5

# Labels picked without looking at the model's confidence. Only these may sit in
# test/vault; a row the model was unsure about would make the test set "hard rows only".
UNBIASED_SOURCES = ("upload", "random")
EFFECTIVE_SPLIT = (
    "CASE WHEN split IN ('test','vault') AND COALESCE(source,'review') NOT IN ('upload','random') "
    "THEN 'train' ELSE split END")


# ------------------------------------------------------------------ data view
def labelled_dataset() -> tuple[data.Dataset, list[int]]:
    """Human-labelled rows as a data.Dataset (what Lab and Gate expect).
    Biased labels whose hash put them in test/vault are used for training instead,
    so test/vault only ever contain randomly chosen rows."""
    rows = store.q(f"SELECT text, label, {EFFECTIVE_SPLIT} AS split FROM rows "
                   "WHERE status='labeled' ORDER BY id")
    texts = [r["text"] for r in rows]
    labels = [r["label"] for r in rows]
    split = [r["split"] for r in rows]
    ds = data.Dataset(texts, labels, split, sorted(set(labels)))
    return ds, list(range(len(rows)))


def split_counts() -> dict:
    out = {s: 0 for s in data.SPLITS}
    for r in store.q(f"SELECT {EFFECTIVE_SPLIT} AS s, COUNT(*) n FROM rows WHERE status='labeled' GROUP BY s"):
        out[r["s"]] = r["n"]
    out["classes_in_train"] = len(store.q(
        f"SELECT DISTINCT label FROM rows WHERE status='labeled' AND {EFFECTIVE_SPLIT}='train'"))
    out["by_source"] = {r["source"] or "review": r["n"] for r in store.q(
        "SELECT source, COUNT(*) n FROM rows WHERE status='labeled' GROUP BY source")}
    return out


def readiness() -> dict:
    c = split_counts()
    live = live_model()
    if not live:
        ok = c["train"] >= MIN_TRAIN_LABELS and c["classes_in_train"] >= 2
        why = None if ok else (f"need {MIN_TRAIN_LABELS} labelled train rows across 2+ classes "
                               f"(have {c['train']} rows, {c['classes_in_train']} classes)")
        return {"bootstrap": ok, "layer1": False, "reason": why}
    ok = c["test"] >= MIN_TEST_LABELS and c["val"] >= MIN_VAL_LABELS and c["vault"] >= 1
    why = None if ok else (f"need {MIN_TEST_LABELS} test, {MIN_VAL_LABELS} val and 1 vault labels "
                           f"(have {c['test']} test, {c['val']} val, {c['vault']} vault)")
    return {"bootstrap": False, "layer1": ok, "reason": why}


# --------------------------------------------------------------- models
def live_model() -> dict | None:
    return store.one("SELECT * FROM models WHERE live=1")


_model_cache: dict[str, object] = {}


def load_model(version: str):
    if version not in _model_cache:
        m = store.one("SELECT path, config, temperature FROM models WHERE version=?", (version,))
        cfg = json.loads(m["config"])
        if cfg.get("kind") == "sandbox":  # agent-written: only ever run inside the sandbox
            from locked.code_gate import SandboxModel
            _model_cache[version] = SandboxModel(m["path"], cfg["classes"], m["temperature"] or 1.0)
            return _model_cache[version]
        model = joblib.load(m["path"])["model"]
        _model_cache[version] = model if isinstance(model, CalibratedModel) else CalibratedModel(model)
    return _model_cache[version]


def next_version() -> str:
    n = (store.one("SELECT MAX(n) n FROM models") or {}).get("n") or 0
    return f"m{n + 1}"


def publish(model: CalibratedModel, config: dict, source: str, n_labels: int) -> str:
    n = (store.one("SELECT MAX(n) n FROM models") or {}).get("n") or 0
    version = f"m{n + 1}"
    path = store.MODELS_DIR / f"{version}.joblib"
    joblib.dump({"config": config, "model": model}, path)
    store.x("UPDATE models SET live=0")
    store.x("INSERT INTO models (version, n, config, source, n_labels, path, live, created_at, temperature) "
            "VALUES (?,?,?,?,?,?,1,?,?)",
            (version, n + 1, json.dumps(config), source, n_labels, str(path), store.now(), model.temperature))
    _model_cache[version] = model
    return version


def refresh_model_scores() -> int:
    """Re-score EVERY saved model version on today's test/vault, so versions are
    always compared on the same rows (scores from an older, smaller test set go stale)."""
    ds, idx = labelled_dataset()
    if not ds.rows("test"):
        return 0
    gate = Gate(ds, idx)
    models = store.q("SELECT version FROM models")
    for m in models:
        s = gate.evaluate(load_model(m["version"]))
        store.x("UPDATE models SET test_f1=?, vault_f1=?, coverage=?, auto_threshold=?, scored_on=? "
                "WHERE version=?", (s["test_f1"], s["vault_f1"], s["coverage"], s["auto_threshold"],
                                    len(ds.rows("test")), m["version"]))
    return len(models)


def rescore() -> int:
    """Predict every not-yet-labelled row with the live model and route it.
    A random audit_rate share goes to review whatever its confidence (unbiased labels)."""
    live = live_model()
    if not live:
        return 0
    model = load_model(live["version"])
    threshold, audit_rate = store.get("threshold"), store.get("audit_rate")
    rows = store.q("SELECT id, uid, text FROM rows WHERE status!='labeled'")
    updates = []
    step = max(1, len(rows)) if getattr(model, "batch_all", False) else 2000  # one container for sandbox models
    for start in range(0, len(rows), step):
        chunk = rows[start:start + step]
        preds, confs = model.predict_conf([r["text"] for r in chunk])
        for r, p, c in zip(chunk, preds, confs):
            audit = data._h("audit" + r["uid"]) < audit_rate
            status = "review" if (c < threshold or audit) else "auto"
            updates.append((p, float(c), live["version"], status, int(audit), r["id"]))
    store.xmany("UPDATE rows SET pred=?, confidence=?, model_version=?, status=?, audit=? WHERE id=?",
                updates)
    return len(updates)


def bootstrap() -> str:
    ds, idx = labelled_dataset()
    tr, va = ds.rows("train"), ds.rows("val")
    model = fit_calibrated(DEFAULT, [ds.texts[i] for i in tr], [ds.labels[i] for i in tr],
                           [ds.texts[i] for i in va], [ds.labels[i] for i in va])
    v = publish(model, DEFAULT, "bootstrap", len(idx))
    refresh_model_scores()
    n = rescore()
    store.put("labels_at_last_l1", len(idx))
    return f"bootstrap model {v} trained on {len(tr)} rows; {n} rows re-scored"


# ------------------------------------------------------------ researcher specs
def default_spec() -> dict:
    r = store.one("SELECT spec FROM specs WHERE is_default=1")
    if r:
        return json.loads(r["spec"])
    spec = dict(researcher.BASE_SPEC)
    store.x("INSERT OR REPLACE INTO specs VALUES (?,?,1,?)", (spec["version"], json.dumps(spec), store.now()))
    return spec


def set_default_spec(spec: dict) -> None:
    store.x("UPDATE specs SET is_default=0")
    store.x("INSERT OR REPLACE INTO specs VALUES (?,?,1,?)", (spec["version"], json.dumps(spec), store.now()))


def layer1_reports() -> list[dict]:
    return [json.loads(r["report"]) for r in store.q("SELECT report FROM l1_runs ORDER BY id")]


# ------------------------------------------------------------- live events
_current_job: dict = {"id": None, "kind": None}


def log_event(layer: str, kind: str, text: str, data: dict | None = None) -> None:
    store.x("INSERT INTO events (job_id, layer, ts, kind, text, data) VALUES (?,?,?,?,?,?)",
            (_current_job["id"], layer, store.now(), kind, (text or "")[:2000],
             json.dumps(data or {}, default=str)[:8000]))


def layer1_event(kind: str, text: str, data: dict) -> None:
    log_event("layer1", kind, text, data)


def layer1_backend() -> tuple[str, str]:
    return store.get("layer1_backend"), store.get("ollama_model")


CODE_BACKENDS = ("claude_code", "ollama_code")


def search_seed_config() -> dict:
    """Config the search researchers start from: the live model's config, or, when the live model was
    written by an agent (no config), the most recent config-based model's, else the default."""
    for m in store.q("SELECT config FROM models ORDER BY n DESC"):
        cfg = json.loads(m["config"])
        if cfg.get("kind") != "sandbox":
            return cfg
    return dict(DEFAULT)


def _after_layer1(n_labels: int) -> None:
    # the old Qwen config-picker is manual now; it no longer wakes Layer 2
    store.put("labels_at_last_l1", n_labels)


# ------------------------------------------------------------------ plateau: when Layer 2 wakes up
def _teacher_reports(limit: int = 50) -> list[dict]:
    out = []
    for r in store.q("SELECT report FROM l1_runs ORDER BY id DESC LIMIT ?", (limit,)):
        rep = json.loads(r["report"])
        if rep.get("kind") == "teacher":
            out.append(rep)
    return out


def _l2_failures() -> int:
    """Reverted Layer 2 generations in a row, newest first, since the last keep or Layer 1 promotion."""
    since = store.get("l2_fail_reset_gen") or 0
    n = 0
    for r in store.q("SELECT gen, verdict FROM research_log WHERE gen > ? ORDER BY gen DESC", (since,)):
        if r["verdict"] == "kept":
            break
        n += 1  # reverted, duplicate or invalid
    return n


def plateau() -> dict:
    """Is Layer 1 stuck on its current pipeline? Layer 2 only wakes up when it is."""
    pipe = store.get("teacher_pipeline")
    runs = [r for r in _teacher_reports() if r.get("pipeline") == pipe]
    need = int(store.get("plateau_runs"))
    last = runs[:need]
    promoted = [r for r in last if r.get("promoted")]
    gain = sum((r.get("test_macro_f1_after") or 0) - (r.get("test_macro_f1_before") or 0) for r in promoted)
    canaries = [r.get("canary_accuracy") for r in runs[:2]]
    floor = float(store.get("canary_floor"))
    reason = None
    if len(last) >= need and not promoted:
        reason = f"{need} Layer 1 runs on pipeline {pipe} without a promotion"
    elif len(last) >= need and gain < float(store.get("plateau_min_gain")):
        reason = f"only {gain * 100:+.1f} F1 points over the last {need} runs on pipeline {pipe}"
    elif len(canaries) == 2 and all(c is not None and c < floor for c in canaries):
        reason = f"Qwen failed the canaries twice in a row (below {floor:.0%})"
    return {"stuck": reason is not None, "reason": reason, "pipeline": pipe, "runs_on_pipeline": len(runs),
            "window": need, "promotions_in_window": len(promoted), "gain_in_window": round(gain, 4),
            "failures": _l2_failures(), "max_failures": int(store.get("l2_max_failures")),
            "needs_human": store.get("l2_needs_human"), "trigger": store.get("l2_trigger")}


def check_plateau(why: str) -> str | None:
    """Wake Layer 2 if Layer 1 is stuck, unless Layer 2 already failed too often in a row."""
    p = plateau()
    if not p["stuck"]:
        return None
    if p["failures"] >= p["max_failures"]:
        msg = (f"Layer 1 is stuck ({p['reason']}) and Layer 2 has failed {p['failures']} times in a row: "
               "needs a human (label more rows, upload new data, or run Layer 2 by hand)")
        if store.get("l2_needs_human") != msg:
            store.put("l2_needs_human", msg)
            log_event("layer2", "stuck", msg, p)
        return None
    if store.one("SELECT id FROM jobs WHERE kind='improve' AND status IN ('queued','running')"):
        return None
    if store.get("pending_pipeline"):  # a kept change is waiting for your merge; don't stack another on top
        return None
    store.put("l2_trigger", f"{p['reason']} ({why})")
    log_event("layer2", "plateau", f"Layer 1 is stuck: {p['reason']}. Waking Layer 2.", p)
    return str(enqueue("improve"))


def watch_release() -> str | None:
    """A kept Layer 2 change waits as a PR. Merged -> the pipeline goes live and Layer 1 runs on it.
    Closed without merging -> rejected by you: logged, counted as a failed try, never proposed again."""
    from . import release, teacher
    p = store.get("pending_pipeline")
    if not p or not release.enabled():
        return None
    try:
        state = release.pr_state(p["number"])
    except Exception as e:
        return f"could not read PR #{p['number']}: {e}"
    if state == "OPEN":
        return None
    merged = state == "MERGED"
    store.put("pending_pipeline", None)
    if merged:
        store.put("teacher_pipeline", p["version"])
        store.x("UPDATE research_log SET merge_state='merged' WHERE gen=?", (p["gen"],))
        log_event("layer2", "merged", f"you merged PR #{p['number']}: pipeline {p['version']} is live", p)
    else:
        store.x("UPDATE research_log SET merge_state='closed', verdict='rejected', "
                "reason = reason || ' | you closed the PR' WHERE gen=?", (p["gen"],))
        log_event("layer2", "rejected", f"you closed PR #{p['number']}: pipeline {p['version']} rejected, "
                                        f"{p['parent']} stays live", p)
    tf = teacher.RUNS / p["run_id"] / "trace.json"  # finish the run's "Review and merge" step
    try:
        doc = json.loads(tf.read_text(encoding="utf-8"))
        for ph in doc.get("phases", []):
            if ph.get("title") == "Review and merge":
                ph["status"] = "ok" if merged else "rejected"
                ph["out"] = f"merged: {p['version']} live" if merged else "closed: rejected"
        doc.setdefault("meta", {})["merge_state"] = "merged" if merged else "closed"
        tf.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    except (OSError, ValueError):
        pass
    if merged and store.get("improver_teach_after_keep"):
        enqueue("teacher")
    elif not merged:
        check_plateau("after you rejected a pipeline change")
    return f"PR #{p['number']} {state.lower()}"


def _release_watcher() -> None:
    while True:
        time.sleep(60)
        try:
            watch_release()
        except Exception:
            traceback.print_exc()


def after_teacher(promoted: bool) -> None:
    """After every Layer 1 run: a promotion means it is still improving; otherwise check for a plateau."""
    if promoted:
        store.put("l2_fail_reset_gen", store.one("SELECT MAX(gen) g FROM research_log")["g"] or 0)
        store.put("l2_needs_human", None)
        return
    check_plateau("after a Layer 1 run")


def run_layer1() -> str:
    live = live_model()
    if not live:
        return bootstrap() if readiness()["bootstrap"] else "skipped: " + readiness()["reason"]
    if not readiness()["layer1"]:
        return "skipped: " + readiness()["reason"]
    backend, model_name = layer1_backend()
    if backend in CODE_BACKENDS:
        from locked import sandbox
        ok = sandbox.available()
        if ok["engine"] and ok["image"]:
            from . import code_researcher
            n = store.one("SELECT COUNT(*) n FROM rows WHERE status='labeled'")["n"]
            msg = code_researcher.run_layer1(backend)
            _after_layer1(n)
            return msg
        layer1_event("error", "sandbox not ready (start Docker Desktop and build rsi-sandbox:latest); "
                              "using the Qwen config search for this run", ok)
        backend = "ollama"
    ds, idx = labelled_dataset()
    live_cfg = json.loads(live["config"])
    sandbox_champion = live_cfg.get("kind") == "sandbox"
    champion = search_seed_config() if sandbox_champion else live_cfg
    spec = default_spec()
    lab = Lab(ds, idx)
    with Timer() as t:
        challenger, tried = researcher.run(spec, lab, champion, seed=len(idx), backend=backend,
                                           model=model_name, on_event=layer1_event)
    gate = Gate(ds, idx)
    if sandbox_champion:  # judge against the live agent-written model, run in the sandbox
        from locked import code_gate
        res = code_gate.judge_config(gate, load_model(live["version"]), challenger, lab.cost_usd, t.minutes)
    else:
        res = gate.judge(champion, challenger, lab.cost_usd, t.minutes)
    model = res.pop("_model")
    layer1_event("gate", f"locked gate: test F1 {res['test_macro_f1_before']:.3f} -> {res['test_macro_f1_after']:.3f}, "
                         f"coverage {res['coverage_before']:.0%} -> {res['coverage_after']:.0%}: "
                         + ("PUBLISH" if res["promoted"] else "keep champion"),
                 {k: v for k, v in res.items() if k != "_model"})
    new_version = None
    if res["promoted"]:
        new_version = publish(model, challenger, "layer1", len(idx))
        rescore()
    refresh_model_scores()  # every version re-scored on today's (bigger) test set
    report = {"researcher_version": spec["version"], "backend": backend, "champion_version": live["version"],
              "new_version": new_version, "labels": len(idx), "experiments": lab.experiments,
              "challenger": challenger, "tried": tried, **res}
    store.x("INSERT INTO l1_runs (created_at, report) VALUES (?,?)", (store.now(), json.dumps(report, default=str)))
    _after_layer1(len(idx))
    verdict = f"promoted {new_version} ({res['promoted_for']})" if new_version else "champion kept"
    return (f"test F1 {res['test_macro_f1_before']:.3f} -> {res['test_macro_f1_after']:.3f}, "
            f"coverage@95% {res['coverage_before']:.0%} -> {res['coverage_after']:.0%}, "
            f"{verdict}, reward {res['reward']:.1f}")


def run_layer2() -> str:
    live = live_model()
    if not live or not readiness()["layer1"]:
        return "skipped: Layer 1 is not ready yet"
    store.put("l1_runs_since_l2", 0)  # reset first, so a failing wave doesn't re-trigger every run
    if store.get("director") == "claude_code":
        from . import director_cc
        return director_cc.run_headless_wave()
    ds, idx = labelled_dataset()
    spec = default_spec()
    wave_no = (store.one("SELECT COUNT(*) n FROM l2_waves")["n"] or 0) + 1
    wave = director.run_wave(wave_no, spec, layer1_reports(), ds, idx, search_seed_config(),
                             backend="offline", k=3, repeats=2)
    new = wave.pop("new_default")
    if wave["promoted"]:
        set_default_spec(new)
    wave["director"] = "offline"
    wave["new_default_version"] = new["version"]
    store.x("INSERT INTO l2_waves (created_at, report) VALUES (?,?)", (store.now(), json.dumps(wave)))
    return (f"wave {wave_no}: " + (f"new default researcher {new['version']}" if wave["promoted"]
                                   else f"kept {spec['version']}"))


def after_labels_changed() -> None:
    """Called after you label rows: bootstrap the first model, or start the Qwen auto-labeler
    once enough new human labels have come in."""
    r = readiness()
    if r["bootstrap"]:
        enqueue("bootstrap")
        return
    every = store.get("auto_teach_every")
    n = store.one("SELECT COUNT(*) n FROM rows WHERE status='labeled'")["n"]
    if every and r["layer1"] and n - (store.get("labels_at_last_teach") or 0) >= every:
        enqueue("teacher")


# ------------------------------------------------------------------ jobs
_queue: "queue.Queue[int]" = queue.Queue()
def _rescore_job() -> str:
    n = rescore()
    m = refresh_model_scores()
    return f"{n} rows re-routed, {m} model versions re-scored"


def _teacher_job() -> str:
    from . import teacher
    store.put("labels_at_last_teach", store.one("SELECT COUNT(*) n FROM rows WHERE status='labeled'")["n"])
    msg = teacher.run()
    if msg == "skipped: no unsure rows":
        note = "nothing left for the labeler: upload more rows or label some (Layer 2 can't create data)"
        store.put("l2_needs_human", note)
        log_event("layer2", "stuck", note, {})
    elif not msg.startswith("skipped"):
        last = _teacher_reports(1)
        after_teacher(bool(last and last[0].get("promoted")))
    return msg


def _improve_job() -> str:
    from . import improver
    auto = bool(store.get("l2_trigger"))
    msg = improver.run()
    last = store.one("SELECT verdict FROM research_log ORDER BY gen DESC LIMIT 1")
    if auto and last and last["verdict"] != "kept":
        check_plateau(f"retry after a {last['verdict']} generation")  # try another idea, up to the limit
    return msg


_RUNNERS = {"bootstrap": bootstrap, "layer1": run_layer1, "layer2": run_layer2, "rescore": _rescore_job,
            "teacher": _teacher_job, "improve": _improve_job}


def enqueue(kind: str) -> int:
    pending = store.one("SELECT id FROM jobs WHERE kind=? AND status='queued'", (kind,))
    if pending:
        return pending["id"]
    job_id = store.x("INSERT INTO jobs (kind, status, created_at) VALUES (?,?,?)", (kind, "queued", store.now()))
    _queue.put(job_id)
    return job_id


def _worker():
    while True:
        job_id = _queue.get()
        job = store.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        store.x("UPDATE jobs SET status='running', started_at=? WHERE id=?", (store.now(), job_id))
        _current_job.update(id=job_id, kind=job["kind"])
        try:
            msg = _RUNNERS[job["kind"]]()
            store.x("UPDATE jobs SET status='done', finished_at=?, message=? WHERE id=?",
                    (store.now(), msg, job_id))
        except Exception as e:  # keep the worker alive
            traceback.print_exc()
            store.x("UPDATE jobs SET status='failed', finished_at=?, message=? WHERE id=?",
                    (store.now(), f"{type(e).__name__}: {e}", job_id))
        finally:
            _current_job.update(id=None, kind=None)


def start_worker():
    # jobs interrupted by a restart are marked failed
    store.x("UPDATE jobs SET status='failed', message='interrupted by restart' "
            "WHERE status IN ('queued','running')")
    threading.Thread(target=_worker, daemon=True, name="rsi-worker").start()
    threading.Thread(target=_release_watcher, daemon=True, name="rsi-release-watcher").start()
