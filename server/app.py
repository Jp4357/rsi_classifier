"""FastAPI backend for the self-improving CSV classifier.

Run from experiments/rsi_classifier:
    ..\\..\\.venv\\Scripts\\python -m uvicorn server.app:app --port 8000 --reload
"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import data
import local_llm

from . import engine, store

TRUTH_COLUMN = "_true_label"  # optional hidden column, used only by the demo simulator


@asynccontextmanager
async def lifespan(_app):
    store.con()
    _migrate_qwen_labeling()
    engine.start_worker()
    yield


def _pipe_brief() -> dict:
    from . import pipeline
    p = pipeline.load()
    return {"version": p["version"], **{k: p["levers"][k] for k in ("batch", "labelers", "backend", "labeler_model")}}


def _migrate_qwen_labeling() -> None:
    """Layer 1 labels with local Qwen; Claude is only the Layer 2 optimizer. Runs once, on startup."""
    from . import pipeline
    v = pipeline.ensure_qwen_labeling()
    if v:
        print(f"[rsi] labeling moved to local Qwen: pipeline {v} is live")
    v = pipeline.ensure_jev_labeling()
    if v:
        print(f"[rsi] labeling moved to TypeSafe Jev (Qwen is the backup): pipeline {v} is live")
    if not store.get("qwen_auto_label_since"):  # once: count from now, so old labels don't fire the auto-labeler
        store.put("labels_at_last_teach", store.one("SELECT COUNT(*) n FROM rows WHERE status='labeled'")["n"])
        store.put("qwen_auto_label_since", store.now())
        for k in ("auto_layer1_every", "auto_layer2_every"):  # retired timers
            store.put(k, 0)


app = FastAPI(title="RSI classifier", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000"], allow_methods=["*"],
                   allow_headers=["*"])


def _split_for(uid: str) -> str:
    h, acc = data._h("split" + uid), 0.0
    for name, share in data.SPLITS.items():
        acc += share
        if h < acc:
            return name
    return "vault"


# ------------------------------------------------------------------ state
_sandbox_cache: dict = {"at": 0.0, "value": None}


def _sandbox_status() -> dict:
    """Docker engine + sandbox image readiness (cached 30 s; `docker info` is slow)."""
    import time
    from locked import sandbox
    if time.time() - _sandbox_cache["at"] > 30 or _sandbox_cache["value"] is None:
        _sandbox_cache.update(at=time.time(), value=sandbox.available())
    return _sandbox_cache["value"]


@app.get("/api/state")
def state():
    counts = {s: 0 for s in ("unscored", "review", "auto", "labeled")}
    for r in store.q("SELECT status, COUNT(*) n FROM rows GROUP BY status"):
        counts[r["status"]] = r["n"]
    counts["audit"] = store.one("SELECT COUNT(*) n FROM rows WHERE status='review' AND audit=1")["n"]
    live = engine.live_model()
    if live:
        live["config"] = json.loads(live["config"])
    labelled = counts["labeled"]
    return {
        "categories": store.get("categories"),
        "settings": {k: store.get(k) for k in ("threshold", "audit_rate", "auto_teach_every", "plateau_runs",
                                              "plateau_min_gain", "canary_floor", "l2_max_failures")},
        "plateau": engine.plateau(),
        "layer1_pipeline": _pipe_brief(),
        "release": {"mode": store.get("release_mode"), "repo": store.get("release_repo"),
                    "pending_pipeline": store.get("pending_pipeline")},
        "labels_until_teach": max(0, (store.get("auto_teach_every") or 0)
                                  - (labelled - (store.get("labels_at_last_teach") or 0))) if store.get("auto_teach_every") else None,
        "agents": {k: store.get(k) for k in ("layer1_backend", "ollama_model", "director",
                                             "director_requires_approval", "director_max_evals", "director_repeats",
                                             "code_max_sandbox_runs", "code_timeout_min", "code_parallel",
                                             "teacher_backend", "teacher_batch", "teacher_min_conf", "teacher_parallel")},
        "sandbox": _sandbox_status(),
        "ollama": local_llm.available(),
        "claude_code": bool(shutil.which("claude")),
        "pending_spec": store.get("pending_spec"),
        "counts": counts,
        "labelled_by_split": engine.split_counts(),
        "labels_since_layer1": labelled - store.get("labels_at_last_l1"),
        "layer1_runs_since_layer2": store.get("l1_runs_since_l2"),
        "live_model": live,
        "researcher": engine.default_spec(),
        "readiness": engine.readiness(),
        "has_truth": bool(store.one("SELECT 1 x FROM rows WHERE truth IS NOT NULL AND status!='labeled' LIMIT 1")),
        "jobs_active": store.q("SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY id"),
    }


# ------------------------------------------------------------------ upload
@app.post("/api/upload/preview")
async def upload_preview(file: UploadFile = File(...)):
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    rows = [r for _, r in zip(range(5), reader)]
    return {"columns": reader.fieldnames or [], "sample": rows}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), text_column: str = Form(...),
                 label_column: str = Form(""), categories: str = Form("")):
    raw = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames or text_column not in reader.fieldnames:
        raise HTTPException(400, f"column {text_column!r} not found in CSV")
    cats = list(store.get("categories"))
    for c in (c.strip() for c in categories.split(",")):
        if c and c not in cats:
            cats.append(c)
    batch_id = store.x("INSERT INTO batches (filename, text_column, n_rows, created_at) VALUES (?,?,?,?)",
                       (file.filename, text_column, 0, store.now()))
    records, n_labelled = [], 0
    for r in reader:
        text = (r.get(text_column) or "").strip()
        if not text:
            continue
        uid = uuid.uuid4().hex
        label = (r.get(label_column) or "").strip() if label_column else ""
        if label and label not in cats:
            cats.append(label)
        truth = (r.get(TRUTH_COLUMN) or "").strip() or None
        if truth and truth not in cats:
            cats.append(truth)
        n_labelled += bool(label)
        records.append((uid, batch_id, text, label or None, store.now() if label else None,
                        "upload" if label else None, "labeled" if label else "unscored",
                        _split_for(uid), truth))
    if not cats:
        raise HTTPException(400, "give at least two categories (or a label column)")
    store.xmany("INSERT INTO rows (uid, batch_id, text, label, labeled_at, source, status, split, truth) "
                "VALUES (?,?,?,?,?,?,?,?,?)", records)
    store.x("UPDATE batches SET n_rows=? WHERE id=?", (len(records), batch_id))
    store.put("categories", cats)
    if engine.live_model():
        engine.enqueue("rescore")
    engine.after_labels_changed()
    return {"batch_id": batch_id, "rows": len(records), "labelled": n_labelled, "categories": cats}


# ------------------------------------------------------------------ rows
@app.get("/api/rows")
def rows(status: str = "review", limit: int = 50, offset: int = 0, search: str = ""):
    order = {"review": "r.audit DESC, r.confidence ASC", "auto": "r.confidence ASC",
             "labeled": "r.labeled_at DESC", "unscored": "r.id"}.get(status, "r.id")
    where, args = "r.status=?", [status]
    if search:
        where += " AND r.text LIKE ?"
        args.append(f"%{search}%")
    total = store.one(f"SELECT COUNT(*) n FROM rows r WHERE {where}", args)["n"]
    items = store.q(f"SELECT r.id, r.text, r.pred, r.confidence, r.label, r.source, r.status, r.audit, r.split, "
                    f"r.model_version, t.label AS teacher_label, t.confidence AS teacher_conf, "
                    f"t.reason AS teacher_reason FROM rows r LEFT JOIN teacher_labels t ON t.row_id = r.id "
                    f"WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", [*args, limit, offset])
    return {"total": total, "items": items}


class LabelIn(BaseModel):
    label: str


class BulkIn(BaseModel):
    items: list[dict]  # [{"id": 1, "label": "billing"}]


def _apply_labels(items: list[tuple[str, int]]) -> int:
    cats = set(store.get("categories"))
    bad = [lab for lab, _ in items if lab not in cats]
    if bad:
        raise HTTPException(400, f"unknown category {bad[0]!r}")
    # Record HOW each label was chosen. Only "random" (audit) and "upload" labels are
    # unbiased enough for test/vault; see engine.EFFECTIVE_SPLIT.
    ids = [i for _, i in items]
    current = {r["id"]: r for r in store.q(
        f"SELECT id, status, audit, pred, source FROM rows WHERE id IN ({','.join('?' * len(ids))})", ids)}
    updates = []
    for lab, i in items:
        r = current.get(i)
        if r is None:
            raise HTTPException(404, f"row {i} not found")
        if r["status"] == "labeled":
            source = r["source"]  # a relabel keeps its original provenance
        elif r["audit"]:
            source = "random"
        elif r["status"] == "auto":
            source = "auto_confirm" if lab == r["pred"] else "auto_fix"
        else:
            source = "review"
        updates.append((lab, store.now(), source, i))
    store.xmany("UPDATE rows SET label=?, status='labeled', labeled_at=?, source=? WHERE id=?", updates)
    engine.after_labels_changed()
    return len(items)


@app.post("/api/rows/{row_id}/label")
def label_row(row_id: int, body: LabelIn):
    return {"labelled": _apply_labels([(body.label, row_id)])}


@app.post("/api/rows/label-bulk")
def label_bulk(body: BulkIn):
    return {"labelled": _apply_labels([(str(it["label"]), int(it["id"])) for it in body.items])}


# ------------------------------------------------------------------ layers & history
@app.post("/api/jobs/{kind}")
def run_job(kind: str):
    if kind not in ("layer1", "layer2", "rescore", "bootstrap", "teacher", "improve"):
        raise HTTPException(404, kind)
    return {"job_id": engine.enqueue(kind)}


@app.post("/api/labeler/test")
def labeler_test():
    """One real Jev call on a human-labelled row, to check the key and the setup. Costs a fraction of a cent."""
    from . import jev, pipeline
    if not jev.available():
        raise HTTPException(400, "no TYPESAFE_API_KEY: put it in the project's .env file and restart the API")
    r = store.one("SELECT text, label FROM rows WHERE status='labeled' ORDER BY RANDOM() LIMIT 1")
    q = jev.build_question(pipeline.load()["prompt"], store.get("categories"), [])
    try:
        lab, usage = jev.label_one({"id": "t1", "text": r["text"], "similar": []}, q, jev.api_key())
    except jev.JevError as e:
        raise HTTPException(502, str(e))
    return {"line": r["text"], "human_label": r["label"], "jev": lab, "usage": usage}


@app.post("/api/release/check")
def release_check():
    """Check the waiting pipeline PR now (the watcher also checks every minute)."""
    return {"result": engine.watch_release(), "pending_pipeline": store.get("pending_pipeline")}


@app.get("/api/jobs")
def jobs(limit: int = 20):
    return store.q("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))


@app.get("/api/models")
def models():
    out = store.q("SELECT * FROM models ORDER BY n DESC")
    for m in out:
        m["config"] = json.loads(m["config"])
    return out


@app.get("/api/layer1/runs")
def layer1_runs(limit: int = 30):
    return [{"id": r["id"], "created_at": r["created_at"], **json.loads(r["report"])}
            for r in store.q("SELECT * FROM l1_runs ORDER BY id DESC LIMIT ?", (limit,))]


@app.get("/api/layer2/waves")
def layer2_waves(limit: int = 20):
    return [{"id": r["id"], "created_at": r["created_at"], **json.loads(r["report"])}
            for r in store.q("SELECT * FROM l2_waves ORDER BY id DESC LIMIT ?", (limit,))]


@app.get("/api/specs")
def specs():
    out = store.q("SELECT * FROM specs ORDER BY created_at DESC")
    for s in out:
        s["spec"] = json.loads(s["spec"])
    return out


# ------------------------------------------------------------------ settings & dev
class SettingsIn(BaseModel):
    threshold: float | None = None
    audit_rate: float | None = None
    auto_layer1_every: int | None = None
    auto_layer2_every: int | None = None
    auto_teach_every: int | None = None
    release_mode: str | None = None
    release_repo: str | None = None
    plateau_runs: int | None = None
    plateau_min_gain: float | None = None
    canary_floor: float | None = None
    l2_max_failures: int | None = None
    layer1_backend: str | None = None
    ollama_model: str | None = None
    director: str | None = None
    director_requires_approval: bool | None = None
    director_max_evals: int | None = None
    director_repeats: int | None = None
    code_max_sandbox_runs: int | None = None
    code_timeout_min: int | None = None
    code_parallel: int | None = None
    teacher_backend: str | None = None
    teacher_batch: int | None = None
    teacher_min_conf: float | None = None
    teacher_parallel: int | None = None


# ------------------------------------------------------------------ live events
@app.get("/api/events")
def events(after: int = 0, limit: int = 200):
    """Live feed of what Layer 1 / Layer 2 are doing (the dashboard polls this)."""
    rows_ = store.q("SELECT e.*, j.kind AS job_kind FROM events e LEFT JOIN jobs j ON j.id = e.job_id "
                    "WHERE e.id > ? ORDER BY e.id DESC LIMIT ?", (after, limit))
    for r in rows_:
        r["data"] = json.loads(r["data"] or "{}")
    return list(reversed(rows_))


# ------------------------------------------------------------------ Layer 1 code researcher sandbox
class SandboxRunIn(BaseModel):
    run_id: str
    script: str = "train.py"


@app.post("/api/sandbox/run")
def sandbox_run(body: SandboxRunIn, format: str = "json"):
    """Called by `bash sandbox.sh <script>` from a research run folder. Runs the script in the locked sandbox."""
    from . import code_researcher
    try:
        r = code_researcher.sandbox_run(body.run_id, body.script)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        if format == "text":
            return PlainTextResponse(f"refused: {e}", status_code=409)
        raise HTTPException(409, str(e))
    return PlainTextResponse(code_researcher.format_text(r)) if format == "text" else r


@app.get("/api/teacher/stats")
def teacher_stats():
    """How the teacher's labels compare with humans who later labelled the same rows."""
    from . import teacher
    return teacher.stats()


@app.get("/api/sandbox/stats")
def sandbox_stats():
    """Live CPU / memory of running sandbox containers (names carry the run id, so the wave view can match lanes)."""
    from locked import sandbox
    return sandbox.stats()


@app.get("/api/runs/{run_id}/files/{name}")
def run_file(run_id: str, name: str):
    """Read-only view of a run folder's text files for the dashboard (hypothesis, train.py, diff, notes, log)."""
    from . import code_researcher
    allowed = {"hypothesis.txt", "train.py", "patch.diff", "notes.md", "console.log", "report.json", "brief.json",
               "wave_report.json", "directions.json"}
    if not code_researcher.RUN_ID_RE.match(run_id) or name not in allowed:
        raise HTTPException(404, "not found")
    p = code_researcher.RUNS / run_id / name
    if not p.is_file():
        raise HTTPException(404, "not found")
    return PlainTextResponse(p.read_text(encoding="utf-8", errors="replace")[-200_000:])


TEACH_ID_RE = re.compile(r"^(teach|m2)_[0-9]{8}_[0-9]{6}$")
SOURCE_FILES = {"server/teacher.py", "server/engine.py", "server/trace.py", "locked/code_gate.py", "server/bench.py",
                "server/improver.py", "server/pipeline.py", "locked/improve_rule.py"}
TRACE_FILES = {"IMPROVER.md", "SCORECARD.json", "RESEARCH_LOG.json", "hypothesis.json", "candidate.diff",
               "report.json", "manifest.json", "labels_clean.json"}


@app.get("/api/traces")
def traces(limit: int = 20):
    """Runs that wrote a trace.json, newest first (for the run page picker)."""
    from . import teacher
    out = []
    dirs = [d for d in teacher.RUNS.iterdir() if d.is_dir() and TEACH_ID_RE.match(d.name)]
    for d in sorted(dirs, key=lambda d: d.name.split("_", 1)[1], reverse=True)[:limit]:
        p = d / "trace.json"
        if p.is_file():
            try:
                t = json.loads(p.read_text(encoding="utf-8"))
                out.append({**{k: t.get(k) for k in ("run_id", "kind", "title", "status", "started_at", "finished_at",
                                                     "totals", "lanes")},
                            "meta": {k: (t.get("meta") or {}).get(k) for k in ("verdict", "new_version", "promoted",
                                                                               "pipeline", "generation")},
                            "phases": [{k: p.get(k) for k in ("lane", "sub", "title", "start", "end", "status")}
                                       for p in t.get("phases", [])]})
            except ValueError:
                pass
    return out


@app.get("/api/runs/{run_id}/tracefile/{name}")
def trace_file(run_id: str, name: str):
    """Files the run page links to from a step (the researcher's brief, scorecard, hypothesis, diff...)."""
    from . import teacher
    if not TEACH_ID_RE.match(run_id) or name not in TRACE_FILES:
        raise HTTPException(404, "not found")
    p = teacher.RUNS / run_id / name
    if not p.is_file():
        raise HTTPException(404, "not found")
    return PlainTextResponse(p.read_text(encoding="utf-8", errors="replace")[-300_000:])


@app.get("/api/research_log")
def get_research_log():
    """Layer 2 generations, newest first, kept or reverted."""
    from . import improver
    return list(reversed(improver.research_log()))


@app.get("/api/pipeline")
def get_pipeline():
    """The live teacher pipeline (levers + labeler prompt) and its version history."""
    from . import pipeline
    live = pipeline.load()
    hist = []
    for v in pipeline.versions():
        p = pipeline.load(v)
        hist.append({"version": v, "levers": p["levers"], "meta": p["meta"]})
    return {"live": live, "versions": hist, "levers_schema": {k: {"kind": a, "allowed": b, "default": c, "what": d}
                                                              for k, (a, b, c, d) in pipeline.LEVERS.items()}}


@app.get("/api/runs/{run_id}/labels")
def run_labels(run_id: str):
    """The teacher events of one Layer 1 run (rows sent, each label, canaries, gate), for its label cards."""
    if not run_id.startswith("teach_") or not TEACH_ID_RE.match(run_id):
        raise HTTPException(404, "not found")
    st = store.one("SELECT id FROM events WHERE layer='teacher' AND kind='start' AND data LIKE ? ORDER BY id DESC",
                   (f'%"{run_id}"%',))
    if not st:
        return {"events": []}
    nxt = store.one("SELECT id FROM events WHERE layer='teacher' AND kind='start' AND id > ? ORDER BY id", (st["id"],))
    rows_ = store.q("SELECT * FROM events WHERE layer='teacher' AND id >= ? AND id < ? ORDER BY id",
                    (st["id"], nxt["id"] if nxt else 2 ** 62))
    for r in rows_:
        r["data"] = json.loads(r["data"] or "{}")
    return {"events": rows_}


@app.get("/api/runs/{run_id}/trace")
def run_trace(run_id: str):
    """Every step of a run: lane, timing, what went in and out. Written live while the run works."""
    from . import teacher
    if not TEACH_ID_RE.match(run_id):
        raise HTTPException(404, "not found")
    p = teacher.RUNS / run_id / "trace.json"
    for _ in range(3):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise HTTPException(404, "no trace for this run")
        except (ValueError, PermissionError):
            time.sleep(0.05)
    raise HTTPException(503, "trace busy, retry")


@app.get("/api/source")
def source(ref: str):
    """'open code' on the run page: one function (or constant) from an allowlisted file, with line numbers."""
    path, _, name = ref.partition(":")
    if path not in SOURCE_FILES or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name or ""):
        raise HTTPException(404, "not found")
    lines = (store.ROOT / path).read_text(encoding="utf-8").splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(rf"(def|class) {name}\b|{name}\s*[:=]", l)), None)
    if start is None:
        raise HTTPException(404, "not found")
    end = start + 1
    if lines[start].count('"""') == 1:  # a module-level string constant: run to its closing quotes
        while end < len(lines) and '"""' not in lines[end]:
            end += 1
        end += 1
    else:
        while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t)]}"):
            end += 1
    while start > 0 and lines[start - 1].startswith("@"):
        start -= 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return {"path": path, "name": name, "start": start + 1, "code": "\n".join(lines[start:end])}


# ------------------------------------------------------------------ Layer 2 director (Claude Code)
def _director():
    from . import director_cc
    return director_cc


@app.post("/api/director/start")
def director_start():
    try:
        return _director().start_wave()
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.post("/api/director/evaluate")
def director_evaluate(body: dict):
    try:
        return _director().evaluate(body)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except (TypeError, ValueError) as e:
        raise HTTPException(400, f"invalid candidate spec: {e}")


@app.get("/api/director/status")
def director_status():
    return {**_director().status(), "pending": store.get("pending_spec")}


@app.post("/api/director/finish")
def director_finish():
    return {"message": _director().finish_wave()}


@app.post("/api/director/approve")
def director_approve():
    pending = store.get("pending_spec")
    if not pending:
        raise HTTPException(404, "nothing awaiting approval")
    engine.set_default_spec(pending["spec"])
    store.put("pending_spec", None)
    engine.log_event("layer2", "approved", f"human approved researcher {pending['spec']['version']}")
    return {"default": pending["spec"]["version"]}


@app.post("/api/director/reject")
def director_reject():
    pending = store.get("pending_spec")
    store.put("pending_spec", None)
    if pending:
        engine.log_event("layer2", "rejected", f"human rejected researcher {pending['spec']['version']}")
    return {"ok": True}


@app.post("/api/settings")
def settings(body: SettingsIn):
    changed = {k: v for k, v in body.model_dump().items() if v is not None}
    for k, v in changed.items():
        store.put(k, v)
    if {"threshold", "audit_rate"} & changed.keys() and engine.live_model():
        engine.enqueue("rescore")
    return changed


class SimIn(BaseModel):
    n: int = 50


@app.post("/api/dev/simulate-review")
def simulate_review(body: SimIn):
    """Demo only: label up to n rows from the review queue with their hidden _true_label."""
    rows_ = store.q("SELECT id, truth FROM rows WHERE status IN ('review','unscored') AND truth IS NOT NULL "
                    "ORDER BY audit DESC, confidence ASC LIMIT ?", (body.n,))
    if not rows_:
        return {"labelled": 0}
    return {"labelled": _apply_labels([(r["truth"], r["id"]) for r in rows_])}


@app.post("/api/dev/reset")
def reset():
    store.reset()
    engine._model_cache.clear()
    return {"ok": True}
