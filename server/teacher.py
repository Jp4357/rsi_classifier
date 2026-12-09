"""Teacher lane: a big model labels the rows the live model is unsure about, and a challenger trains on them.

Inspired by distillation: the small, fast classifier learns from a slower, smarter labeller.

One run:
  1. pick    the least-confident rows in the review queue (never the random checks: those must stay human,
             they build the unbiased test set), plus a few human-labelled validation rows as hidden canaries.
  2. evidence for every row: the 3 most similar human-labelled TRAIN rows and the live model's guess.
  3. label   Claude Code (headless, your login) or Qwen labels each row with a category, a confidence and a
             one-sentence reason, or abstains. Graded by a rubric: a wrong label costs more than an abstain.
  4. measure canary accuracy = how often the teacher agrees with humans on rows it didn't know were checks.
  5. train   the same config, retrained on human train labels + confident teacher labels (TRAIN only).
  6. gate    locked/code_gate.judge_extra_train: human-labelled val/test/vault, the shared promotion rule.
  7. publish if promoted. Teacher labels stay suggestions on the Review page; a human label always wins.
"""
from __future__ import annotations

import json
import random
import threading
import time
from datetime import datetime

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

import local_llm
from locked import code_gate
from locked.score import Gate, macro_f1

from . import claude_runner, engine, jev, pipeline, release, store
from .trace import Trace

RUNS = store.ROOT / "runs"
LABEL_SCHEMA = {"type": "object", "properties": {"labels": {"type": "array", "items": {
    "type": "object", "properties": {"id": {"type": "string"}, "category": {"type": "string"},
                                     "abstain": {"type": "boolean"}, "confidence": {"type": "number"},
                                     "reason": {"type": "string"}},
    "required": ["id", "category", "abstain", "confidence", "reason"]}}}, "required": ["labels"]}

RUBRIC = """You are the teacher for a small text classifier. You label the rows it is unsure about, so it can
learn from you. Your labels are used for TRAINING ONLY; the model is judged later on human labels you never see.

## Rules
- Label every row in batch.json exactly once, by its exact `id`.
- `category` must be one of `categories`, spelled exactly. Never invent one.
- Learn the categories from `examples` (human labels): they define what each category means here.
- Each row comes with `similar` (the most similar human-labelled rows, with their labels) and `model_guess`
  (the small model's guess and confidence). Both are evidence, not the answer. The model is often wrong:
  that is why these rows are here.
- If you can't choose with confidence, abstain: `abstain: true`, `category: ""`. A wrong label costs more
  than a missing one.
- `confidence` is 0-1: how sure you'd stand behind it. `reason` is ONE short sentence naming the evidence.

## How you are graded
1. A category that is not in `categories`, or an id that was not sent: invalid.
2. Some rows are secretly checked against human labels. A confident wrong label there counts against you.
3. A row left out, or labelled twice.
4. A reason that is empty or longer than one sentence.
"""


def _event(kind: str, text: str, data: dict | None = None) -> None:
    engine.log_event("teacher", kind, text, data or {})


# ------------------------------------------------------------------ shared pieces (live runs and bench replays)
def select_rows(cands: list[dict], n: int, how: str, rng: random.Random) -> list[dict]:
    """cands carry "pred" and "confidence". least_confident | class_balanced | random."""
    if how == "random":
        return rng.sample(cands, min(n, len(cands)))
    order = sorted(cands, key=lambda r: float(r.get("confidence") or 0))
    if how != "class_balanced":
        return order[:n]
    by: dict[str, list] = {}
    for r in order:
        by.setdefault(r.get("pred") or "", []).append(r)
    out, queues = [], list(by.values())
    while len(out) < n and any(queues):
        for q in queues:
            if q and len(out) < n:
                out.append(q.pop(0))
    return out


def build_items(picked: list[dict], canaries: list[dict], train: list[dict], evidence_k: int,
                examples_per_class: int, rng: random.Random) -> tuple[list[dict], dict, dict, list[dict]]:
    """Opaque shuffled ids (r1, r2, ...) so canaries can't be told apart. Evidence = most similar train rows.
    Returns (items, {item id: canary truth}, {item id: row id}, examples)."""
    queries = [("u", r) for r in picked] + [("c", c) for c in canaries]
    sims = None
    if train and evidence_k > 0 and queries:
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1)
        Xtr = vec.fit_transform([t["text"] for t in train])
        sims = linear_kernel(vec.transform([r["text"] for _, r in queries]), Xtr)
    order = list(range(len(queries)))
    rng.shuffle(order)
    items, truth, row_of = [], {}, {}
    for pos, k in enumerate(order):
        kind, r = queries[k]
        iid = f"r{pos + 1}"
        similar = []
        if sims is not None:
            for j in sims[k].argsort()[::-1][:evidence_k]:
                similar.append({"text": train[j]["text"][:200], "label": train[j]["label"],
                                "similarity": round(float(sims[k][j]), 2)})
        items.append({"id": iid, "text": r["text"][:600], "similar": similar,
                      "model_guess": {"category": r.get("pred"), "confidence": round(float(r.get("confidence") or 0), 2)}})
        if kind == "c":
            truth[iid] = r["label"]
        else:
            row_of[iid] = r["id"]
    by_cls: dict[str, list] = {}
    for t in train:
        by_cls.setdefault(t["label"], []).append(t["text"])
    examples = ([{"category": c, "examples": [x[:160] for x in rng.sample(v, min(examples_per_class, len(v)))]}
                 for c, v in sorted(by_cls.items())] if examples_per_class > 0 else [])
    return items, truth, row_of, examples


def _clean(raw: list, ids: set, cats: set) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for x in raw or []:
        if not isinstance(x, dict) or str(x.get("id")) not in ids or str(x.get("id")) in out:
            continue
        cat = str(x.get("category") or "")
        abstain = bool(x.get("abstain")) or cat not in cats
        try:
            conf = max(0.0, min(1.0, float(x.get("confidence") or 0)))
        except (TypeError, ValueError):
            conf = 0.0
        out[str(x["id"])] = {"category": None if abstain else cat, "confidence": 0.0 if abstain else conf,
                             "reason": str(x.get("reason") or "")[:300]}
    return out


RUNNER_PROMPT = ("Follow TEACHER.md. Read batch.json, then write labels.json: a JSON object "
                 '{"labels": [{"id", "category", "abstain", "confidence", "reason"}, ...]} with one entry per row. '
                 "Then stop. Keep any message to one or two lines.")


def _label_claude(lane_dir, brief: dict, timeout_s: int, emit, prompt: str, model: str | None) -> tuple[list, dict]:
    lane_dir.mkdir(parents=True, exist_ok=True)
    (lane_dir / "TEACHER.md").write_text(prompt, encoding="utf-8")
    (lane_dir / "batch.json").write_text(json.dumps(brief, indent=1), encoding="utf-8")
    info = claude_runner.run(lane_dir, RUNNER_PROMPT, "Read,Write", max_turns=12, timeout_s=timeout_s, emit=emit,
                             model=None if model in (None, "", "default") else model)
    p = lane_dir / "labels.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8")).get("labels", []) if p.is_file() else []
    except (ValueError, AttributeError):
        raw = []
    return raw, info


def _label_qwen(brief: dict, model: str, deadline: float, on_chunk, prompt: str) -> list:
    raw: list = []
    items = brief["rows"]
    head = {k: v for k, v in brief.items() if k != "rows"}
    for i in range(0, len(items), 8):
        if time.time() > deadline:
            on_chunk(None, i, len(items))
            break
        chunk = items[i:i + 8]
        out = local_llm.ask_json(prompt, json.dumps({**head, "rows": chunk}), LABEL_SCHEMA, model=model) or {}
        got = out.get("labels", []) if isinstance(out, dict) else []
        raw += got
        on_chunk(got, i + len(chunk), len(items))
    return raw


def _tokens(usage: dict | None) -> int:
    u = usage or {}
    return int(sum(u.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                             "cache_creation_input_tokens")))


_CLAUDE_SLOTS = threading.Semaphore(4)  # at most 4 labeler sessions at once, across live runs and bench replays


def label_items(tr: Trace, items: list[dict], cats: list[str], examples: list[dict], pipe: dict, work_dir,
                deadline: float, sub_prefix: str = "L", on_labels=None, log=None) -> dict:
    """Split items between `labelers` agents working side by side; each is a timed phase in the labeler lane.
    Returns {"raw": [...], "spend": $, "tokens": n, "tool_calls": n}."""
    lv, prompt = pipe["levers"], pipe["prompt"]
    n_lanes = max(1, min(int(lv["labelers"]), len(items)))
    chunks = [items[k::n_lanes] for k in range(n_lanes)]
    results: list[list] = [[] for _ in chunks]
    acc = {"spend": 0.0, "tokens": 0, "tool_calls": 0}
    lock = threading.Lock()
    log = log or (lambda kind, text, data=None: None)

    def labeler(k: int):
        chunk = chunks[k]
        name = f"{sub_prefix}{k + 1}" if n_lanes > 1 or sub_prefix != "L" else "L1"
        ph = tr.begin("labeler", "Label", "Label each unsure line with a category, or abstain",
                      "server/teacher.py:RUBRIC", f"{len(chunk)} rows", sub=name)
        brief = {"categories": cats, "examples": examples, "rows": chunk}
        tools = [0]
        events: list[dict] = []

        def emit(kind, text, data=None):
            if kind == "tool":
                tools[0] += 1
            if kind in ("say", "tool", "error", "claude_done"):
                events.append({"t": round(time.time() - tr.t0, 1), "kind": kind, "text": str(text)[:200]})
                tr.update(ph, tool_calls=tools[0], events=events[-30:],
                          **({"said": str(text)[:300]} if kind == "say" else {}))
            if kind in ("say", "tool", "error"):
                log(kind, f"{name}: {text}", {**(data or {}), "lane": k})
        try:
            if lv["backend"] == "claude_code":
                with _CLAUDE_SLOTS:
                    tr.update(ph, model=lv["labeler_model"])
                    raw, info = _label_claude(work_dir / f"labeler_{name}", brief,
                                              max(60, int(deadline - time.time())), emit, prompt, lv["labeler_model"])
                cost, toks = float(info.get("total_cost_usd") or 0.0), _tokens(info.get("usage"))
                tr.update(ph, cost_usd=round(cost, 4), tokens=toks, turns=info.get("num_turns"))
            elif lv["backend"] == "jev":
                done_n = [0]

                def on_one(lab):
                    with lock:
                        done_n[0] += 1
                    if on_labels:
                        on_labels([lab], k)
                    tr.update(ph, done=done_n[0])
                tr.update(ph, model="TypeSafe Jev")
                try:
                    raw, use = jev.label_items(chunk, prompt, cats, examples, on_label=on_one)
                except jev.JevError as e:
                    raw, use = [], {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "failed": len(chunk),
                                    "errors": [str(e)]}
                cost, toks = float(use["cost_usd"]), use["input_tokens"] + use["output_tokens"]
                tr.update(ph, cost_usd=round(cost, 6), tokens=toks, jev_failed=use["failed"])
                if use["failed"]:  # backup: Qwen labels whatever Jev couldn't
                    got_ids = {x["id"] for x in raw}
                    rest = [it for it in chunk if it["id"] not in got_ids]
                    emit("error", f"Jev failed on {len(rest)} rows ({use['errors'][0] if use['errors'] else '?'}); "
                                  f"Qwen labels them instead")
                    qwen = lv["labeler_model"] if lv["labeler_model"] in pipeline.QWEN_MODELS else store.get("ollama_model")
                    raw += _label_qwen({"categories": cats, "examples": examples, "rows": rest}, qwen, deadline,
                                       lambda got, d, t: got and on_labels and on_labels(got, k), prompt)
            else:
                def on_chunk(got, done, total):
                    if got is None:
                        emit("error", "time limit reached; the rest stays unlabelled")
                    else:
                        if on_labels:
                            on_labels(got, k)
                        tr.update(ph, done=done)
                qwen = lv["labeler_model"] if lv["labeler_model"] in pipeline.QWEN_MODELS else store.get("ollama_model")
                tr.update(ph, model=qwen)
                raw = _label_qwen(brief, qwen, deadline, on_chunk, prompt)
                cost, toks = 0.0, 0
            with lock:
                acc["spend"] += cost
                acc["tokens"] += toks
                acc["tool_calls"] += tools[0]
            tr.add(cost_usd=cost, tokens=toks, tool_calls=tools[0], agents=1)
            if lv["backend"] == "claude_code" and on_labels:
                on_labels(raw, k)
            got = _clean(raw, {it["id"] for it in chunk}, set(cats))
            n_abst = sum(1 for v in got.values() if not v["category"])
            tr.end(ph, "ok" if got else "failed", f"{len(got) - n_abst} labels · {n_abst} abstain",
                   answered=len(got), abstained=n_abst)
            results[k] = raw
        except Exception as e:  # one labeler failing shouldn't sink the others
            tr.end(ph, "failed", "0 labels", detail=f"{type(e).__name__}: {e}")
            log("error", f"{name}: {type(e).__name__}: {e}", {"lane": k})

    threads = [threading.Thread(target=labeler, args=(k,), daemon=True) for k in range(len(chunks))]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return {"raw": [x for r in results for x in (r or [])], "n_lanes": n_lanes,
            "chunks": [len(c) for c in chunks], **acc}


# ------------------------------------------------------------------ live: pick rows + evidence
def _batch(lv: dict, seed: int) -> tuple[list[dict], dict, dict, list[dict]]:
    split = engine.EFFECTIVE_SPLIT
    train = store.q(f"SELECT text, label FROM rows WHERE status='labeled' AND {split}='train'")
    val = store.q(f"SELECT id, text, label FROM rows WHERE status='labeled' AND {split}='val'")
    cands = store.q("SELECT r.id, r.text, r.pred, r.confidence FROM rows r LEFT JOIN teacher_labels t "
                    "ON t.row_id = r.id WHERE r.status='review' AND r.audit=0 AND t.row_id IS NULL")
    rng = random.Random(seed)
    picked = select_rows(cands, int(lv["batch"]), lv["selection"], rng)
    canaries = rng.sample(val, min(int(lv["canaries"]), len(val)))
    if canaries:
        model = engine.load_model(engine.live_model()["version"])
        preds, confs = model.predict_conf([c["text"] for c in canaries])
        for c, p, k in zip(canaries, preds, confs):
            c["pred"], c["confidence"] = p, float(k)
    return build_items(picked, canaries, train, int(lv["evidence_k"]), int(lv["examples_per_class"]), rng)


# ------------------------------------------------------------------ the run
def run() -> str:
    live = engine.live_model()
    if not live or not engine.readiness()["layer1"]:
        return "skipped: " + (engine.readiness()["reason"] or "no live model yet")
    t0 = time.time()
    pipe = pipeline.load()
    lv = pipe["levers"]
    who = ("Claude Code" + (f" ({lv['labeler_model']})" if lv["labeler_model"] != "default" else "")
           if lv["backend"] == "claude_code" else "TypeSafe Jev" if lv["backend"] == "jev" else
           "Qwen " + (lv["labeler_model"] if lv["labeler_model"] in pipeline.QWEN_MODELS else store.get("ollama_model")))
    run_id = f"teach_{datetime.now():%Y%m%d_%H%M%S}"
    run_dir = RUNS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    tr = Trace(run_dir, run_id, "teacher", f"Teacher run · pipeline {pipe['version']} · {who}",
               [{"key": "you", "label": "you", "kind": "human", "note": "asked for the run"},
                {"key": "code", "label": "code", "kind": "code", "note": "plain code, no model judgment"},
                {"key": "labeler", "label": "labeler", "kind": "agent", "note": who}],
               {"teacher": who, "backend": lv["backend"], "live_version": live["version"], "labelers": lv["labelers"],
                "pipeline": pipe["version"], "levers": lv})
    try:
        return _run(tr, t0, pipe, who, run_id, run_dir, live)
    except Exception as e:
        tr.finish("failed", error=f"{type(e).__name__}: {e}")
        raise


def _run(tr: Trace, t0: float, pipe: dict, who: str, run_id: str, run_dir, live: dict) -> str:
    lv = pipe["levers"]
    ph = tr.begin("you", "Request", f"Run the teacher (pipeline {pipe['version']}) on the rows the live model is "
                                    f"least sure about")
    tr.end(ph, io_out=f"{lv['batch']} rows")
    cats = list(store.get("categories"))

    with tr.phase("code", "Pick unsure rows", f"{lv['selection'].replace('_', ' ')} rows from the review queue, never "
                  f"the random checks; {lv['evidence_k']} similar human rows as evidence for each",
                  "server/teacher.py:_batch", f"{lv['batch']} wanted") as ph:
        items, truth, row_of, examples = _batch(lv, int(t0))
        n_unsure = len(items) - len(truth)
        ph["out"] = f"{n_unsure} rows + {len(truth)} canaries"
        if n_unsure == 0:
            ph["status"], ph["detail"] = "failed", "no unsure rows left (all labelled or already taught)"
    if n_unsure == 0:
        _event("error", "no unsure rows left for the teacher (all are labelled or already taught)")
        tr.finish("failed", error="no unsure rows")
        return "skipped: no unsure rows"
    n_lanes = max(1, min(int(lv["labelers"]), len(items)))
    _event("start", f"{run_id}: {n_lanes} × {who} label {n_unsure} unsure rows (+{len(truth)} hidden canaries); "
                    f"pipeline {pipe['version']}, live model {live['version']}",
           {"run_id": run_id, "teacher": who, "n_rows": n_unsure, "n_canaries": len(truth), "labelers": n_lanes,
            "pipeline": pipe["version"],
            "rows": [{"id": it["id"], "row_id": row_of[it["id"]], "text": it["text"][:140], "guess": it["model_guess"]["category"],
                      "guess_conf": it["model_guess"]["confidence"]} for it in items if it["id"] not in truth]})

    with tr.phase("code", "Split into batches", f"Deal the shuffled rows to {n_lanes} labelers; canaries look "
                  "like any other row", "server/teacher.py:label_items", f"{len(items)} rows") as ph:
        ph["out"] = " · ".join(str(len(items[k::n_lanes])) for k in range(n_lanes))

    deadline = t0 + int(store.get("teacher_timeout_min")) * 60
    ids = {it["id"] for it in items}
    lock = threading.Lock()
    answered_so_far = [0]

    def emit_labels(raw, lane):
        got = _clean(raw, ids, set(cats))
        for iid, lab in got.items():
            if iid in truth:
                continue
            _event("label", f"row {row_of.get(iid, iid)}: " + (f"{lab['category']} ({lab['confidence']:.2f})" if lab["category"]
                                          else "abstained") + f" · {lab['reason']}",
                   {"id": iid, "row_id": row_of.get(iid), "lane": lane, **lab})
        with lock:
            answered_so_far[0] += len(got)
            done = answered_so_far[0]
        _event("progress", f"{done}/{len(items)} rows answered", {"done": done, "total": len(items)})

    out = label_items(tr, items, cats, examples, pipe, run_dir, deadline, on_labels=emit_labels, log=_event)
    raw, cost = out["raw"], out["spend"]

    with tr.phase("code", "Validate labels", "Drop unknown ids and categories, duplicates; empty category = abstain",
                  "server/teacher.py:_clean", f"{len(raw)} raw") as ph:
        labels = _clean(raw, ids, set(cats))
        (run_dir / "labels_clean.json").write_text(json.dumps(labels, indent=1), encoding="utf-8")
        ph["out"] = f"{len(labels)} valid"

    with tr.phase("code", "Check canaries", "Hidden human-labelled rows: how often the teacher agrees with people",
                  "server/teacher.py:_run", f"{len(truth)} canaries") as ph:
        c_answered = [i for i in truth if labels.get(i, {}).get("category")]
        c_right = [i for i in c_answered if labels[i]["category"] == truth[i]]
        canary_acc = len(c_right) / len(c_answered) if c_answered else None
        ph["out"] = f"{len(c_right)}/{len(c_answered)} agree"
        ph["stats"]["accuracy"] = canary_acc
    _event("canary", f"canaries: {len(c_right)}/{len(c_answered)} agree with humans"
                     + (f" ({canary_acc:.0%})" if canary_acc is not None else "")
                     + f", {len(truth) - len(c_answered)} abstained",
           {"right": len(c_right), "answered": len(c_answered), "total": len(truth), "accuracy": canary_acc,
            "misses": [{"id": i, "teacher": labels[i]["category"], "human": truth[i]}
                       for i in c_answered if i not in c_right][:6]})

    with tr.phase("code", "Save labels", "Store as suggestions on the Review page; a human label always wins",
                  "server/teacher.py:_run", f"{len(labels)} labels") as ph:
        now = store.now()
        rows_ = [(row_of[i], run_id, lab["category"], lab["confidence"], lab["reason"], who, now)
                 for i, lab in labels.items() if i in row_of]
        store.xmany("INSERT OR REPLACE INTO teacher_labels (row_id, run_id, label, confidence, reason, teacher, created_at) "
                    "VALUES (?,?,?,?,?,?,?)", rows_)
        ph["out"] = f"{len(rows_)} saved"

    min_conf = float(lv["min_conf"])
    extra = store.q("SELECT r.text, t.label FROM teacher_labels t JOIN rows r ON r.id = t.row_id "
                    "WHERE r.status != 'labeled' AND t.label IS NOT NULL AND t.confidence >= ?", (min_conf,))
    answered = [lab for i, lab in labels.items() if i in row_of]
    n_conf = sum(1 for lab in answered if lab["category"] and lab["confidence"] >= min_conf)
    n_abst = sum(1 for lab in answered if not lab["category"])
    _event("train", f"training a challenger on human labels + {len(extra)} confident teacher labels "
                    f"(this run: {n_conf} confident, {len(answered) - n_conf - n_abst} below {min_conf}, "
                    f"{n_abst} abstained, {n_unsure - len(answered)} unanswered)",
           {"extra": len(extra), "confident": n_conf, "abstained": n_abst, "answered": len(answered)})

    ds, idx = engine.labelled_dataset()
    gate = Gate(ds, idx)
    cfg = engine.search_seed_config()
    # the actual live model, not its config refit on human labels only: a model trained with earlier teacher
    # labels must be beaten as it is, or the bar would drop every time the teacher helped
    champion = engine.load_model(live["version"])

    with tr.phase("code", "Train candidate", f"Same config as the search seed, trained on human labels + teacher "
                  f"labels with confidence ≥ {min_conf} (TRAIN only)", "locked/code_gate.py:train_extra",
                  f"{len(idx)} human + {len(extra)} teacher") as ph:
        model, preds = code_gate.train_extra(gate, cfg, [e["text"] for e in extra], [e["label"] for e in extra])
        ph["out"] = "candidate"

    with tr.phase("code", "Evaluate", "Score candidate and live model on human-labelled test and vault rows",
                  "locked/code_gate.py:decide_extra", f"candidate vs {live['version']}") as ph:
        res = code_gate.decide_extra(gate, champion, preds, len(extra), cost, (time.time() - t0) / 60)
        _, base_te, _, _ = gate._preds(cfg)  # the teacher's own effect: same config without teacher rows
        res["same_config_without_teacher"] = round(macro_f1(gate._yte, base_te, ds.classes), 4)
        res["teacher_effect"] = round(res["test_macro_f1_after"] - res["same_config_without_teacher"], 4)
        ph["out"] = f"F1 {res['test_macro_f1_before']:.3f} → {res['test_macro_f1_after']:.3f}"
        ph["stats"].update(teacher_effect=res["teacher_effect"])

    with tr.phase("code", "Decide promotion", "Promote only a better candidate (bootstrap margin or coverage gain, "
                  "no class regresses); can reject", "locked/code_gate.py:_decide", "scores") as ph:
        fails = [c for c in res["checks"] if c.startswith("FAIL")]
        ph["out"] = "PROMOTE" if res["promoted"] else "REJECT"
        ph["status"] = "ok" if res["promoted"] else "rejected"
        ph["detail"] = ("; ".join(fails) if fails else
                        f"won on {res['promoted_for']} (bootstrap win rate {res['bootstrap_win_rate']:.0%})"
                        if res["promoted"] else
                        f"no clear gain: F1 {res['test_macro_f1_after'] - res['test_macro_f1_before']:+.3f}, "
                        f"coverage {res['coverage_after'] - res['coverage_before']:+.0%}, "
                        f"bootstrap win rate {res['bootstrap_win_rate']:.0%}")
    _event("gate", f"locked gate: test F1 {res['test_macro_f1_before']:.3f} -> {res['test_macro_f1_after']:.3f}, "
                   f"coverage {res['coverage_before']:.0%} -> {res['coverage_after']:.0%}: "
                   + ("PUBLISH" if res["promoted"] else "keep champion")
                   + "".join(f" | {c}" for c in fails)
                   + f" | teacher effect {res['teacher_effect']:+.3f} (same config without teacher labels: "
                     f"{res['same_config_without_teacher']:.3f})", res)

    new_version, pr = None, None
    next_version = engine.next_version()
    with tr.phase("code", "Write manifest", "What changed, measured by the gate: the record that goes into the PR",
                  "server/teacher.py:_run", "gate report") as ph:
        manifest = {"run_id": run_id, "teacher": who, "pipeline": pipe["version"], "levers": lv,
                    "labelers": out["n_lanes"], "champion": live["version"],
                    "new_version": next_version if res["promoted"] else None, "config": cfg,
                    "human_labels": len(idx), "teacher_rows_trained": len(extra),
                    "canary_accuracy": canary_acc, **{k: res.get(k) for k in (
                        "promoted", "promoted_for", "test_macro_f1_before", "test_macro_f1_after", "coverage_before",
                        "coverage_after", "vault_macro_f1_before", "vault_macro_f1_after", "bootstrap_win_rate",
                        "teacher_effect", "same_config_without_teacher", "checks")}}
        (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
        ph["out"] = "manifest.json"

    release_err = None
    if res["promoted"] and release.enabled():
        with tr.phase("code", "Branch + PR", f"Branch model/{next_version}, commit the manifest, open a pull request "
                      "with the results table", "server/release.py:open_pr", "manifest.json") as ph:
            try:
                files, title, body = release.model_pr(next_version, live["version"], manifest)
                pr = release.open_pr(f"model/{next_version}", files, title, body)
                ph["out"] = f"PR #{pr['number']}"
                ph["detail"] = pr["url"]
            except Exception as e:  # GitHub trouble must not stall the loop: deploy anyway, say so
                release_err = f"{type(e).__name__}: {e}"
                ph["status"], ph["out"], ph["detail"] = "failed", "no PR", release_err
        with tr.phase("code", "Merge PR", "The locked gate already passed, so the PR merges automatically; "
                      "merging is what deploys", "server/release.py:merge", f"PR #{pr['number']}" if pr else "no PR") as ph:
            if pr:
                try:
                    release.merge(pr["number"])
                    ph["out"] = "merged"
                except Exception as e:
                    release_err = f"{type(e).__name__}: {e}"
                    ph["status"], ph["out"], ph["detail"] = "failed", "not merged", release_err
            else:
                ph["status"], ph["out"] = "skipped", "deploying without a PR"
        if release_err:
            _event("error", f"release step failed, deploying anyway: {release_err}")

    with tr.phase("code", "Publish", "Register the new model, make it live, re-score every row",
                  "server/engine.py:publish", ("merged" if pr and not release_err else "PROMOTE")
                  if res["promoted"] else "REJECT") as ph:
        if res["promoted"]:
            new_version = engine.publish(model, cfg, "teacher", len(idx))  # config stays schema-clean
            if pr:
                store.x("UPDATE models SET pr_url=? WHERE version=?", (pr["url"], new_version))
            engine.rescore()
            ph["out"] = f"{new_version} live"
        else:
            ph["status"], ph["out"] = "skipped", f"{live['version']} stays"
        engine.refresh_model_scores()

    report = {
        "run_id": run_id, "kind": "teacher", "backend": f"teacher:{lv['backend']}", "researcher_version": pipe["version"],
        "champion_version": live["version"], "new_version": new_version, "labels": len(idx), "pipeline": pipe["version"],
        "experiments": 1, "hypothesis": (f"Pipeline {pipe['version']}: {out['n_lanes']} × {who} labelled "
                                         f"{len(answered)} of {n_unsure} unsure rows "
                                         f"({n_conf} confident, {n_abst} abstained); canary agreement "
                                         + (f"{canary_acc:.0%}" if canary_acc is not None else "n/a")
                                         + f". Trained the same config on {len(extra)} teacher labels."),
        "teacher_rows": len(extra), "canary_accuracy": canary_acc, "token_cost_usd": round(cost, 4),
        "pr_url": pr["url"] if pr else None, "release_error": release_err,
        "runtime_seconds": round(time.time() - t0, 1), **res,
    }
    with tr.phase("code", "Record run", "Record the run's figures, whatever happened, for the scorecard",
                  "server/teacher.py:_run", "report") as ph:
        (run_dir / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        store.x("INSERT INTO l1_runs (created_at, report) VALUES (?,?)", (store.now(), json.dumps(report, default=str)))
        ph["out"] = "l1_runs"
    tr.finish("succeeded", new_version=new_version, promoted=res["promoted"])
    _event("done", f"{run_id} finished in {report['runtime_seconds']:.0f}s: "
                   + (f"published {new_version}" if new_version else "champion kept"), {"new_version": new_version})
    return (f"{run_id}: {len(answered)}/{n_unsure} labelled, canaries "
            + (f"{canary_acc:.0%}" if canary_acc is not None else "n/a")
            + f"; test F1 {res['test_macro_f1_before']:.3f} -> {res['test_macro_f1_after']:.3f}, "
            + (f"published {new_version}" if new_version else "champion kept"))


def stats() -> dict:
    """How often the teacher agreed with humans who later labelled the same rows."""
    r = store.one("SELECT COUNT(*) n, SUM(CASE WHEN t.label = r.label THEN 1 ELSE 0 END) agree "
                  "FROM teacher_labels t JOIN rows r ON r.id = t.row_id "
                  "WHERE r.status='labeled' AND t.label IS NOT NULL")
    total = store.one("SELECT COUNT(*) n, SUM(CASE WHEN label IS NULL THEN 1 ELSE 0 END) abst FROM teacher_labels")
    return {"labelled_total": total["n"] or 0, "abstained_total": total["abst"] or 0,
            "checked_by_humans": r["n"] or 0, "human_agreement": (r["agree"] / r["n"]) if r["n"] else None}
