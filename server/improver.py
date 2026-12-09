"""Layer 2, "M2": improve the teacher pipeline, one hypothesis per generation.

  check for work   only run when there is something new to learn from (teacher runs or human labels)
  bench: current   replay the live pipeline on the frozen bench (cached after the first time)
  scorecard        where the misses come from: model confusions, labeler errors vs humans, wasted labels, spend
  researcher       Claude Code reads the scorecard + research log, picks the biggest weakness and edits ONLY
                   pipeline/levers.json and pipeline/labeler_prompt.md in a workspace copy, then explains it
  validate         file protection, clamp levers, refuse no-ops and anything already tried (fingerprint)
  bench: candidate replay the edited pipeline on the same frozen bench
  reward           locked/improve_rule.decide: keep (accuracy up, or same accuracy and cheaper) or revert
  deploy / revert  a kept change becomes the next pipeline version (v2, v3, ...) and goes live
  research log     every generation is recorded, kept or reverted, and shown to the next researcher
  teach            (kept only) run the teacher on the new pipeline, which goes through the usual model gate
"""
from __future__ import annotations

import difflib
import json
import shutil
import time
from collections import Counter
from datetime import datetime

from sklearn.metrics import f1_score

from locked import improve_rule
from locked.score import Gate

from . import bench, claude_runner, engine, pipeline, release, store
from .trace import Trace

RUNS = store.ROOT / "runs"
ALLOWED = ("pipeline/levers.json", "pipeline/labeler_prompt.md")
OUTPUT = "hypothesis.json"
TOOLS = "Read,Write,Edit,Glob,Grep"

IMPROVER_MD = """# Researcher: improve the teacher

You are Layer 2, the optimizer. You never label rows yourself. You improve the **Layer 1 pipeline**: local
Qwen labelers (on CPU) label the rows a small text classifier is unsure about, then plain code trains and gates
the small model. You were woken because Layer 1 stopped improving on its own (see `trigger` in the scorecard). You do it by finding what costs the most accuracy (or
money) and testing **ONE hypothesis** about it with an edit. Code then replays your edit on a frozen bench and
keeps it only when it measurably helps. You never see the bench's human labels and you don't grade yourself.

## Read first
1. `SCORECARD.json`: the evidence. `live_model` (per-class F1, top confusions), `labeler_vs_humans` (how often
   the teacher agreed with people who later labelled the same rows, and its error pairs), `teacher_runs`
   (history: rows, abstains, canaries, spend, teacher effect), `bench_current` (the live pipeline on the frozen
   bench: F1, labeler accuracy, labeler error pairs, wasted labels, spend), `review_queue`.
2. `RESEARCH_LOG.json`: every past generation, kept or reverted, oldest first. **Never repeat a change that was
   reverted**, and don't re-propose one that was kept. Build on what worked.
3. `pipeline/levers.json` and `pipeline/labeler_prompt.md`: the live pipeline.

## Find the weakness first, let the evidence pick it
Start from the cause that costs the most: e.g. labelers confusing two categories, many abstains or labels
below the confidence bar (wasted spend), labeled rows that don't help the categories the model gets wrong,
too little evidence per row, or high spend for no accuracy. Then choose the edit that addresses that cause.

## What you may change (and nothing else)
- `pipeline/levers.json`, allowed values:

{lever_table}

- `pipeline/labeler_prompt.md`: the rubric every labeler reads (max {max_prompt} characters). You may sharpen
  category definitions, add disambiguation rules for confused pairs, change when to abstain, etc. Keep it
  general: describe categories, don't paste specific rows. The output format is enforced elsewhere; don't
  describe a different one.

Any other file you edit is thrown away. One hypothesis per generation; it may touch both files.

## How a change is kept (locked, measured by code)
{rule}

Labeling is done by TypeSafe Jev (`backend: jev`: a typed classifier, ~$0.002 per run, its prompt is the
"## Jev instructions" and "## Category guidance" sections of labeler_prompt.md, plus examples and similar rows)
or by local Qwen (`backend: ollama`: free but slow on CPU, reads the whole prompt). Accuracy is what wins. Labelers make real mistakes: clearer category definitions, rules for confused pairs, better examples/evidence, a different
confidence bar, a different row selection, or the bigger `qwen3:8b` can all move accuracy. `qwen3:8b` is about
2x slower on CPU.

## Finish by writing `hypothesis.json`
```json
{{"summary": "1-3 plain sentences: what you changed, the weakness it targets, why it should help",
  "weakness": "the cause you picked, with the numbers from the scorecard",
  "change": "exactly what you edited",
  "expected": "what should move on the bench (F1 / spend) and why",
  "not_a_repeat": "how this differs from every reverted generation in the research log"}}
```
Use everyday words in `summary`, no file paths. Then stop.
"""


def _event(kind: str, text: str, data: dict | None = None) -> None:
    engine.log_event("layer2", kind, text, data or {})


def research_log() -> list[dict]:
    out = []
    for r in store.q("SELECT * FROM research_log ORDER BY gen"):
        for k in ("hypothesis", "bench", "verdict_detail"):
            r[k] = json.loads(r[k] or "null")
        out.append(r)
    return out


def _log_for_researcher() -> list[dict]:
    return [{"generation": r["gen"], "verdict": r["verdict"], "summary": r["summary"],
             "change": (r["hypothesis"] or {}).get("change"), "diff": (r["diff"] or "")[:1500],
             "reward": r["reward"], "why": r["reason"], "pipeline_after": r["new_version"]} for r in research_log()]


# ------------------------------------------------------------------ evidence
def scorecard(live_pipe: dict, bench_cur: list[dict]) -> dict:
    live = engine.live_model()
    ds, idx = engine.labelled_dataset()
    gate = Gate(ds, idx)
    model = engine.load_model(live["version"])
    X, y = gate._Xte + gate._Xvt, gate._yte + gate._yvt
    pred = model.predict_conf(X)[0] if X else []
    cats = ds.classes
    per_class = {c: round(float(v), 3) for c, v in zip(cats, f1_score(y, pred, labels=cats, average=None, zero_division=0))} if X else {}
    confusions = Counter(f"{t} → {p}" for t, p in zip(y, pred) if t != p).most_common(8)

    min_conf = float(live_pipe["levers"]["min_conf"])
    lab = store.q("SELECT t.label tl, t.confidence tc, r.label hl FROM teacher_labels t JOIN rows r ON r.id = t.row_id "
                  "WHERE r.status='labeled'")
    answered = [x for x in lab if x["tl"]]
    hi = [x for x in answered if (x["tc"] or 0) >= min_conf]
    tot = store.one("SELECT COUNT(*) n, SUM(CASE WHEN label IS NULL THEN 1 ELSE 0 END) a, "
                    f"SUM(CASE WHEN label IS NOT NULL AND confidence < {min_conf} THEN 1 ELSE 0 END) low FROM teacher_labels")
    runs = [json.loads(r["report"]) for r in store.q("SELECT report FROM l1_runs ORDER BY id DESC LIMIT 30")]
    teach = [r for r in runs if r.get("kind") == "teacher"][:8]
    queue = Counter(r["pred"] for r in store.q("SELECT pred FROM rows WHERE status='review'"))
    total_rows = store.one("SELECT COUNT(*) n FROM rows")["n"] or 1
    return {
        "live_model": {"version": live["version"], "test_f1": live.get("test_f1"), "coverage": live.get("coverage"),
                       "scored_on_rows": len(y), "per_class_f1": per_class,
                       "top_confusions": [{"human → model": k, "count": n} for k, n in confusions]},
        "labeler_vs_humans": {
            "rows_later_labelled_by_humans": len(lab),
            "agreement": round(sum(x["tl"] == x["hl"] for x in answered) / len(answered), 3) if answered else None,
            "agreement_at_or_above_min_conf": round(sum(x["tl"] == x["hl"] for x in hi) / len(hi), 3) if hi else None,
            "error_pairs": [{"human → teacher": k, "count": n} for k, n in
                            Counter(f"{x['hl']} → {x['tl']}" for x in answered if x["tl"] != x["hl"]).most_common(8)],
            "all_teacher_labels": tot["n"] or 0, "abstained": tot["a"] or 0,
            "below_min_conf_not_trained_on": tot["low"] or 0},
        "teacher_runs": [{k: r.get(k) for k in ("run_id", "pipeline", "canary_accuracy", "teacher_rows",
                                                "teacher_effect", "token_cost_usd", "promoted", "runtime_seconds",
                                                "test_macro_f1_before", "test_macro_f1_after")} for r in teach],
        "bench_current": {"pipeline": live_pipe["version"], "results": bench_cur,
                          "bench": bench.describe(bench.load_or_build())},
        "review_queue": {"rows": sum(queue.values()), "share": round(sum(queue.values()) / total_rows, 3),
                         "by_predicted_class": dict(queue.most_common())},
        "live_pipeline": {"version": live_pipe["version"], "levers": live_pipe["levers"],
                          "prompt_chars": len(live_pipe["prompt"])},
    }


def _diff(a: dict, b: dict) -> str:
    out = []
    for name, x, y in (("levers.json", json.dumps(a["levers"], indent=2), json.dumps(b["levers"], indent=2)),
                       ("labeler_prompt.md", a["prompt"], b["prompt"])):
        out += difflib.unified_diff(x.splitlines(), y.splitlines(), f"live/{name}", f"candidate/{name}", lineterm="")
    return "\n".join(out)


# ------------------------------------------------------------------ the run
def run() -> str:
    live = engine.live_model()
    if not live or not engine.readiness()["layer1"]:
        return "skipped: Layer 1 is not ready yet"
    trigger = store.get("l2_trigger")  # set by engine.check_plateau when Layer 1 is stuck; None = run by hand
    store.put("l2_trigger", None)
    t0 = time.time()
    gen = (store.one("SELECT MAX(gen) g FROM research_log")["g"] or 0) + 1
    run_id = f"m2_{datetime.now():%Y%m%d_%H%M%S}"
    run_dir = RUNS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    live_pipe = pipeline.load()
    tr = Trace(run_dir, run_id, "improve", f"Improve the teacher · generation {gen}",
               [{"key": "you", "label": "you", "kind": "human",
                 "note": "asked for the run" if not trigger else "not needed: woken by the plateau check"},
                {"key": "code", "label": "code", "kind": "code", "note": "plain code, no model judgment"},
                {"key": "researcher", "label": "researcher", "kind": "agent", "note": "Claude Code · one hypothesis"},
                {"key": "labeler", "label": "labeler", "kind": "agent", "note": "bench replays"}],
               {"generation": gen, "pipeline_before": live_pipe["version"], "trigger": trigger or "manual"})
    try:
        return _run(tr, t0, gen, run_id, run_dir, live_pipe, trigger)
    except Exception as e:
        tr.finish("failed", error=f"{type(e).__name__}: {e}")
        _event("error", f"generation {gen} failed: {type(e).__name__}: {e}")
        raise


def _run(tr: Trace, t0: float, gen: int, run_id: str, run_dir, live_pipe: dict, trigger: str | None = None) -> str:
    deadline = t0 + int(store.get("improver_deadline_min")) * 60
    if trigger:
        ph = tr.begin("code", "Plateau detected", f"Layer 1 is stuck on pipeline {live_pipe['version']}: {trigger}",
                      "server/engine.py:plateau", "Layer 1 run history")
        tr.end(ph, io_out=f"generation {gen}", detail=trigger)
    else:
        ph = tr.begin("you", "Request", f"Improve the teacher (pipeline {live_pipe['version']}), one hypothesis")
        tr.end(ph, io_out=f"generation {gen}")
    _event("start", f"generation {gen}: improving teacher pipeline {live_pipe['version']}",
           {"run_id": run_id, "generation": gen})

    # 1. check for work
    with tr.phase("code", "Check for work", "Run only when there is something new: teacher runs or human labels "
                  "since the last generation", "server/improver.py:_run", "history") as ph:
        last = store.one("SELECT n_teacher_runs, n_labels FROM research_log ORDER BY gen DESC LIMIT 1")
        n_teach = store.one("SELECT COUNT(*) n FROM l1_runs WHERE report LIKE '%\"kind\": \"teacher\"%'")["n"]
        n_labels = store.one("SELECT COUNT(*) n FROM rows WHERE status='labeled'")["n"]
        new_teach = n_teach - (last["n_teacher_runs"] if last else 0)
        new_labels = n_labels - (last["n_labels"] if last else 0)
        ph["out"] = f"+{new_teach} teacher runs, +{new_labels} labels"
        if trigger:
            ph["detail"] = "woken by the plateau check: the plateau is the work"
        elif last and new_teach <= 0 and new_labels <= 0:
            ph["status"], ph["detail"] = "skipped", "nothing new since the last generation"
    if ph["status"] == "skipped":
        tr.finish("succeeded", skipped=True)
        _event("done", f"generation {gen} skipped: nothing new since the last one")
        return "skipped: nothing new since the last generation"

    # 2. the live pipeline on the frozen bench (cached after the first time)
    with tr.phase("code", "Freeze bench", "Human-labelled seed, pool and test rows, built once and never changed",
                  "locked/improve_rule.py:build_bench", "human labels") as ph:
        b = bench.describe(bench.load_or_build())
        ph["out"] = f"{len(b['benches'])} benches · {b['test_rows']} test rows"
    cur = bench.replay(tr, live_pipe, "cur", run_dir / "bench", deadline)

    # 3. scorecard
    with tr.phase("code", "Build scorecard", "Where misses come from: model confusions, labeler errors vs humans, "
                  "wasted labels, spend", "server/improver.py:scorecard", "runs + labels") as ph:
        card = scorecard(live_pipe, cur)
        card = {"trigger": trigger or "run by hand", "plateau": engine.plateau(), **card}
        ph["out"] = f"{len(card['live_model']['top_confusions'])} confusions · {len(card['teacher_runs'])} runs"

    # 4-5. researcher + validation (one retry if it produces a no-op or a repeat)
    ws = run_dir / "ws"
    (ws / "pipeline").mkdir(parents=True, exist_ok=True)
    past = {r["candidate_fp"]: r for r in research_log() if r.get("candidate_fp")}
    feedback = None
    cand = hyp = None
    verdict = None
    for attempt in (1, 2):
        _write_ws(ws, live_pipe, card, feedback)
        hyp_raw = _researcher(tr, ws, run_dir, attempt, feedback)
        with tr.phase("code", "Validate change", "File protection (only the two pipeline files), clamp levers, refuse "
                      "no-ops and anything already tried", "server/improver.py:_validate", "workspace") as ph:
            cand, hyp, problems, notes = _validate(ws, live_pipe, hyp_raw)
            fp = cand["fingerprint"] if cand else None
            if not problems and fp == live_pipe["fingerprint"]:
                problems.append("no change: the candidate is identical to the live pipeline")
            if not problems and fp in past:
                p = past[fp]
                problems.append(f"already tried in generation {p['gen']} ({p['verdict']}): {p['summary']}")
                verdict = "duplicate"
            ph["out"] = "ok" if not problems else "refused"
            ph["detail"] = "; ".join(problems + notes) or None
            if problems:
                ph["status"] = "rejected"
        if not problems:
            break
        feedback = problems
        verdict = verdict or "invalid"
    else:
        return _record(tr, gen, run_id, run_dir, live_pipe, cand, hyp, None, None,
                       verdict or "invalid", "; ".join(feedback or []), n_teach, n_labels)

    (run_dir / "candidate.diff").write_text(_diff(live_pipe, cand), encoding="utf-8")
    _event("say", f"hypothesis: {hyp.get('summary', '')}", {"generation": gen})

    # 6. replay the candidate on the same bench
    cand_res = bench.replay(tr, {**cand, "version": "candidate"}, "cand", run_dir / "bench", deadline)

    # 7. reward
    with tr.phase("code", "Reward", "Locked rule: keep if mean bench F1 rises ≥ 1 pt with no bench down > 1 pt, "
                  "or F1 holds within 0.5 pt and spend falls ≥ 15%", "locked/improve_rule.py:decide",
                  "current vs candidate") as ph:
        dec = improve_rule.decide(cur, cand_res)
        ph["out"] = ("KEEP" if dec["keep"] else "REVERT") + f" · reward {dec['reward']:+.1f}"
        ph["status"] = "ok" if dec["keep"] else "rejected"
        ph["detail"] = dec["reason"]
        ph["stats"].update(mean_delta=dec["mean_delta"], spend_cut=dec["spend_cut"])
    _event("gate", f"generation {gen}: " + ("KEEP" if dec["keep"] else "REVERT") + f" ({dec['reason']})", dec)
    return _record(tr, gen, run_id, run_dir, live_pipe, cand, hyp, {"current": cur, "candidate": cand_res}, dec,
                   "kept" if dec["keep"] else "reverted", dec["reason"], n_teach, n_labels)


def _write_ws(ws, live_pipe: dict, card: dict, feedback: list[str] | None) -> None:
    rule = (f"- accuracy first: mean bench macro-F1 rises at least {improve_rule.MIN_GAIN * 100:.1f} point with no "
            f"bench down more than {improve_rule.MAX_DROP * 100:.1f}\n"
            f"- spend second: F1 stays within {improve_rule.SAME_BAND * 100:.1f} point, no bench down more than "
            f"{improve_rule.MAX_DROP * 100:.1f}, and labeler spend falls at least {improve_rule.MIN_SPEND_CUT:.0%}")
    md = IMPROVER_MD.format(lever_table=pipeline.lever_table(), max_prompt=pipeline.MAX_PROMPT_CHARS, rule=rule,
                            spend_cut=improve_rule.MIN_SPEND_CUT)
    if feedback:
        md += "\n## Your previous attempt was refused\n" + "\n".join(f"- {f}" for f in feedback) + \
              "\nPick a different change.\n"
    (ws / "IMPROVER.md").write_text(md, encoding="utf-8")
    (ws / "SCORECARD.json").write_text(json.dumps(card, indent=1, default=str), encoding="utf-8")
    (ws / "RESEARCH_LOG.json").write_text(json.dumps(_log_for_researcher(), indent=1, default=str), encoding="utf-8")
    (ws / "pipeline" / "levers.json").write_text(json.dumps(live_pipe["levers"], indent=2), encoding="utf-8")
    (ws / "pipeline" / "labeler_prompt.md").write_text(live_pipe["prompt"], encoding="utf-8")
    (ws / OUTPUT).unlink(missing_ok=True)


def _researcher(tr: Trace, ws, run_dir, attempt: int, feedback) -> dict | None:
    ph = tr.begin("researcher", "Propose and edit" if attempt == 1 else "Propose again",
                  "Find the teacher's biggest weakness and test ONE hypothesis with an edit",
                  None, "scorecard + research log")
    events: list[dict] = []
    tools = [0]
    tr.update(ph, config={"agent": "Claude Code (headless, your login)", "tools": TOOLS.split(","),
                          "allowed_paths": list(ALLOWED), "max_turns": 30,
                          "purpose": "Find the teacher's biggest weakness and test one hypothesis"},
              files=["IMPROVER.md", "SCORECARD.json", "RESEARCH_LOG.json"])

    def emit(kind, text, data=None):
        if kind == "tool":
            tools[0] += 1
        if kind in ("say", "tool", "tool_result", "error", "claude", "claude_done"):
            events.append({"t": round(time.time() - tr.t0, 1), "kind": kind, "text": str(text)[:240]})
            tr.update(ph, events=events[-60:], tool_calls=tools[0],
                      **({"said": str(text)[:400]} if kind == "say" else {}))
        if kind in ("say", "tool", "error"):
            _event(kind, str(text), data)

    info = claude_runner.run(ws, "Run one generation now. Follow IMPROVER.md step by step and finish by writing "
                                 "hypothesis.json.", TOOLS, max_turns=30,
                             timeout_s=int(store.get("improver_timeout_min")) * 60, emit=emit)
    from .teacher import _tokens
    cost, toks = float(info.get("total_cost_usd") or 0), _tokens(info.get("usage"))
    tr.add(cost_usd=cost, tokens=toks, tool_calls=tools[0], agents=1)
    try:
        hyp = json.loads((ws / OUTPUT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hyp = None
    for name in ("IMPROVER.md", "SCORECARD.json", "RESEARCH_LOG.json", OUTPUT):
        if (ws / name).is_file():
            shutil.copy(ws / name, run_dir / name)
    tr.end(ph, "ok" if hyp else "failed", "hypothesis.json" if hyp else "no hypothesis",
           detail=(hyp or {}).get("summary"), cost_usd=round(cost, 4), tokens=toks, turns=info.get("num_turns"),
           files=["IMPROVER.md", "SCORECARD.json", "RESEARCH_LOG.json"] + ([OUTPUT] if hyp else []))
    return hyp


def _validate(ws, live_pipe: dict, hyp) -> tuple[dict | None, dict, list[str], list[str]]:
    problems, notes = [], []
    if not isinstance(hyp, dict) or not str(hyp.get("summary", "")).strip():
        problems.append("no hypothesis.json with a summary")
        hyp = hyp if isinstance(hyp, dict) else {}
    # file protection: anything outside the allowed files (plus the inputs and the hypothesis) is ignored
    known = set(ALLOWED) | {"IMPROVER.md", "SCORECARD.json", "RESEARCH_LOG.json", OUTPUT}
    extra = [p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()
             and p.relative_to(ws).as_posix() not in known]
    if extra:
        notes.append(f"ignored edits outside the allowed paths: {', '.join(extra[:5])}")
    try:
        raw_levers = json.loads((ws / "pipeline" / "levers.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        problems.append(f"levers.json is not valid JSON ({e})")
        raw_levers = live_pipe["levers"]
    levers, lnotes = pipeline.clamp(raw_levers, live_pipe["levers"])
    notes += lnotes
    prompt = (ws / "pipeline" / "labeler_prompt.md").read_text(encoding="utf-8") if (ws / "pipeline" / "labeler_prompt.md").is_file() else ""
    if len(prompt.strip()) < 200:
        problems.append("labeler_prompt.md is missing or too short")
        prompt = live_pipe["prompt"]
    if len(prompt) > pipeline.MAX_PROMPT_CHARS:
        notes.append(f"labeler_prompt.md cut to {pipeline.MAX_PROMPT_CHARS} characters")
        prompt = prompt[:pipeline.MAX_PROMPT_CHARS]
    cand = {"levers": levers, "prompt": prompt, "fingerprint": pipeline.fingerprint(levers, prompt)}
    return cand, hyp, problems, notes


def _record(tr: Trace, gen: int, run_id: str, run_dir, live_pipe: dict, cand, hyp, bench_res, dec, verdict: str,
            reason: str, n_teach: int, n_labels: int) -> str:
    new_version, pr, waiting = None, None, False
    if verdict == "kept":
        meta = {"parent": live_pipe["version"], "generation": gen, "run_id": run_id, "summary": (hyp or {}).get("summary")}
        if release.enabled():
            with tr.phase("code", "Save pipeline (not live)", "Write the kept change as the next version; it goes live "
                          "only when you merge its PR", "server/pipeline.py:save_new", live_pipe["version"]) as ph:
                new_version = pipeline.save_new(cand["levers"], cand["prompt"], meta, live=False)
                ph["out"] = f"{new_version} saved"
            with tr.phase("code", "Branch + PR", f"Branch pipeline/{new_version}, commit levers + prompt, open a pull "
                          "request with the bench table", "server/release.py:open_pr", new_version) as ph:
                try:
                    files, title, body = release.pipeline_pr(new_version, live_pipe["version"], cand["levers"],
                                                             cand["prompt"], {**meta, "version": new_version},
                                                             hyp or {}, dec or {}, _diff(live_pipe, cand))
                    pr = release.open_pr(f"pipeline/{new_version}", files, title, body)
                    ph["out"], ph["detail"] = f"PR #{pr['number']}", pr["url"]
                except Exception as e:
                    ph["status"], ph["out"], ph["detail"] = "failed", "no PR", f"{type(e).__name__}: {e}"
            if pr:
                ph = tr.begin("you", "Review and merge", f"Merge PR #{pr['number']} to make {new_version} live, or close "
                              "it to reject the change", "server/engine.py:watch_release", pr["url"])
                tr.end(ph, "running", "waiting for you", detail=pr["url"])
                store.put("pending_pipeline", {"version": new_version, "number": pr["number"], "url": pr["url"],
                                               "gen": gen, "run_id": run_id, "parent": live_pipe["version"]})
                waiting = True
            else:  # no PR could be opened: fall back to deploying directly, as before
                with tr.phase("code", "Deploy pipeline", "No PR (GitHub step failed): the kept change goes live "
                              "directly", "server/pipeline.py", new_version) as ph:
                    store.put("teacher_pipeline", new_version)
                    ph["out"] = f"{new_version} live"
        else:
            with tr.phase("code", "Deploy pipeline", "The kept change becomes the next pipeline version and goes live",
                          "server/pipeline.py:save_new", live_pipe["version"]) as ph:
                new_version = pipeline.save_new(cand["levers"], cand["prompt"], meta)
                ph["out"] = f"{new_version} live"
    else:
        ph = tr.begin("code", "Revert", "Throw the candidate away; the live pipeline stays", "server/improver.py:_record",
                      verdict)
        tr.end(ph, "skipped", f"{live_pipe['version']} stays", detail=reason)
    with tr.phase("code", "Record in research log", "Every generation is logged, kept or reverted, and shown to the "
                  "next researcher so nothing is tried twice", "server/improver.py:_record", verdict) as ph:
        diff = _diff(live_pipe, cand) if cand else ""
        store.x("INSERT INTO research_log (gen, run_id, created_at, parent_version, new_version, candidate_fp, summary, "
                "hypothesis, diff, bench, reward, verdict, reason, verdict_detail, cost_usd, n_teacher_runs, n_labels) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gen, run_id, store.now(), live_pipe["version"], new_version, cand["fingerprint"] if cand else None,
                 (hyp or {}).get("summary") or "(no hypothesis)", json.dumps(hyp or {}), diff, json.dumps(bench_res),
                 dec["reward"] if dec else None, verdict, reason, json.dumps(dec), tr.doc["totals"]["cost_usd"],
                 n_teach, n_labels))
        if pr:
            store.x("UPDATE research_log SET pr_url=?, merge_state=? WHERE gen=?", (pr["url"], "waiting", gen))
        ph["out"] = f"generation {gen}: {verdict}"
    if new_version and not waiting and store.get("improver_teach_after_keep"):
        with tr.phase("code", "Queue teacher run", f"Teach on {new_version} now; the new small model still has to "
                      "pass the usual model gate", "server/engine.py:enqueue", new_version) as ph:
            job = engine.enqueue("teacher")
            ph["out"] = f"job {job}"
    report = {"generation": gen, "run_id": run_id, "verdict": verdict, "reason": reason, "hypothesis": hyp,
              "pipeline_before": live_pipe["version"], "pipeline_after": new_version, "decision": dec,
              "bench": bench_res, "cost_usd": tr.doc["totals"]["cost_usd"]}
    (run_dir / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    tr.finish("succeeded", verdict=verdict, reason=reason, new_version=new_version, decision=dec, bench=bench_res,
              hypothesis=hyp, pipeline_after=new_version, promoted=verdict == "kept", pr_url=pr["url"] if pr else None,
              waiting_for_merge=waiting)
    where = (f", pipeline {new_version} waits for your merge: {pr['url']}" if waiting
             else f", pipeline {new_version} is live" if new_version else "")
    _event("done", f"generation {gen}: {verdict}{where} ({reason})",
           {"verdict": verdict, "new_version": new_version, "pr_url": pr["url"] if pr else None})
    return f"generation {gen}: {verdict}" + (f" -> pipeline {new_version}" if new_version else "")         + (" (waiting for your merge)" if waiting else "") + f" ({reason})"
