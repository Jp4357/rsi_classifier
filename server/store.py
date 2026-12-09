"""SQLite store for the app: uploaded rows, labels, models, researcher specs, runs, jobs."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app_data"
DB_PATH = APP_DIR / "app.sqlite"
MODELS_DIR = APP_DIR / "models"

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY, filename TEXT, text_column TEXT, n_rows INT, created_at TEXT);
CREATE TABLE IF NOT EXISTS rows (
  id INTEGER PRIMARY KEY, uid TEXT UNIQUE, batch_id INT, text TEXT,
  pred TEXT, confidence REAL, model_version TEXT,
  label TEXT, labeled_at TEXT,
  source TEXT,                               -- how the label was chosen: upload | random |
                                             -- review (low confidence) | auto_confirm | auto_fix
  status TEXT NOT NULL DEFAULT 'unscored',   -- unscored | review | auto | labeled
  audit INT NOT NULL DEFAULT 0,              -- random check: sent to review whatever its confidence
  split TEXT NOT NULL,                       -- train | val | test | vault, fixed at insert
  truth TEXT);                               -- optional hidden label, demo simulation only
CREATE INDEX IF NOT EXISTS rows_status ON rows(status);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS models (
  version TEXT PRIMARY KEY, n INT, config TEXT, source TEXT, test_f1 REAL, vault_f1 REAL,
  n_labels INT, path TEXT, live INT DEFAULT 0, created_at TEXT,
  coverage REAL, auto_threshold REAL, temperature REAL, scored_on INT);
CREATE TABLE IF NOT EXISTS specs (
  version TEXT PRIMARY KEY, spec TEXT, is_default INT DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS l1_runs (id INTEGER PRIMARY KEY, created_at TEXT, report TEXT);
CREATE TABLE IF NOT EXISTS l2_waves (id INTEGER PRIMARY KEY, created_at TEXT, report TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, job_id INT, layer TEXT, ts TEXT, kind TEXT, text TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS teacher_labels (
  row_id INTEGER PRIMARY KEY, run_id TEXT, label TEXT, confidence REAL, reason TEXT,
  teacher TEXT, created_at TEXT);                -- label NULL = the teacher abstained
CREATE TABLE IF NOT EXISTS research_log (           -- Layer 2: one row per generation, kept or reverted
  gen INTEGER PRIMARY KEY, run_id TEXT, created_at TEXT, parent_version TEXT, new_version TEXT,
  candidate_fp TEXT, summary TEXT, hypothesis TEXT, diff TEXT, bench TEXT, reward REAL, verdict TEXT,
  reason TEXT, verdict_detail TEXT, cost_usd REAL, n_teacher_runs INT, n_labels INT);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, kind TEXT, status TEXT, created_at TEXT, started_at TEXT,
  finished_at TEXT, message TEXT);
"""

DEFAULT_SETTINGS = {
    "categories": [],
    "threshold": 0.8,          # confidence below this -> review queue
    "audit_rate": 0.10,        # random share of rows always sent to review; these unbiased
                               # labels are the only ones allowed into test/vault
    "auto_layer1_every": 0,    # retired: the old Qwen config-picker now runs only by hand
    "auto_layer2_every": 0,    # retired: Layer 2 now wakes on a plateau (below), not on a timer
    "release_mode": "off",     # github: every promotion is a branch + manifest + PR, and merging deploys
    "release_repo": None,      # owner/name of the GitHub repo the release PRs go to
    "pending_pipeline": None,  # a kept Layer 2 change waiting for your merge: {version, number, url, gen}
    "auto_teach_every": 20,    # new human labels that start the Qwen auto-labeler (0 = manual only)
    "labels_at_last_teach": 0,
    "plateau_runs": 3,         # Layer 1 runs on the same pipeline without a promotion = stuck
    "plateau_min_gain": 0.005, # ...or promotions, but F1 gained less than this over those runs = stuck
    "canary_floor": 0.75,      # ...or Qwen's canary accuracy below this on the last 2 runs = stuck
    "l2_max_failures": 3,      # reverted Layer 2 generations in a row before it stops and asks you
    "l2_trigger": None,        # why Layer 2 was woken (set by the plateau check, read by the improver)
    "l2_needs_human": None,    # set when Layer 2 ran out of ideas; cleared by a promotion or a manual run
    "labels_at_last_l1": 0,
    "l1_runs_since_l2": 0,
    # who does the research
    "layer1_backend": "ollama",           # claude_code | ollama_code (agents write train.py in the sandbox)
                                          # ollama (Qwen picks configs) | offline (no LLM)
    "ollama_model": "qwen3:4b-instruct",
    "director": "claude_code",            # claude_code (your Claude Code login) | offline
    "director_requires_approval": True,   # a human approves a new researcher before it goes live
    "director_max_evals": 5,              # candidate evaluations Claude Code may run per wave
    "director_repeats": 2,                # Layer 1 runs per evaluation (rewards are noisy)
    "director_timeout_min": 40,
    "code_max_sandbox_runs": 8,     # sandbox runs a code researcher may make per Layer 1 run
    "code_sandbox_timeout_s": 300,  # hard limit for one sandbox run
    "code_timeout_min": 15,         # hard limit for one code research run (Claude Code or Qwen)
    "code_max_turns": 40,
    "code_parallel": 3,             # researchers per wave (fan-out); 1 = a single researcher
    # teacher lane: a big model labels the rows the live model is unsure about (training data only)
    "teacher_backend": "ollama",          # Layer 1 labels with local Qwen only
    "teacher_batch": 40,                  # unsure rows sent per teacher run
    "teacher_parallel": 4,
    "teacher_pipeline": "v1",             # live teacher pipeline version (levers + labeler prompt); Layer 2 edits it
    "improver_teach_after_keep": True,    # after Layer 2 keeps a change, run the teacher on it right away
    "improver_deadline_min": 90,          # whole generation, incl. Qwen bench replays on CPU
    "improver_timeout_min": 12,           # researcher time limit per generation                # labeler agents working side by side (the batch is split between them)
    "teacher_canaries": 8,                # human-labelled val rows mixed in, to measure the teacher
    "teacher_min_conf": 0.8,              # teacher labels below this confidence are not trained on
    "teacher_timeout_min": 25,           # Qwen on CPU is slow
    "pending_spec": None,                 # researcher waiting for approval
}

_lock = threading.RLock()
_con: sqlite3.Connection | None = None


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def con() -> sqlite3.Connection:
    global _con
    if _con is None:
        APP_DIR.mkdir(exist_ok=True)
        MODELS_DIR.mkdir(exist_ok=True)
        _con = sqlite3.connect(DB_PATH, check_same_thread=False)
        _con.row_factory = sqlite3.Row
        _con.executescript(SCHEMA)
        for table, col, typ in [("rows", "source", "TEXT"), ("models", "coverage", "REAL"),
                                ("models", "auto_threshold", "REAL"), ("models", "temperature", "REAL"),
                                ("models", "scored_on", "INT"), ("models", "pr_url", "TEXT"),
                                ("research_log", "pr_url", "TEXT"), ("research_log", "merge_state", "TEXT")]:
            cols = {r[1] for r in _con.execute(f"PRAGMA table_info({table})")}
            if col not in cols:  # databases created before this column existed
                _con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        for k, v in DEFAULT_SETTINGS.items():
            _con.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (k, json.dumps(v)))
        _con.commit()
    return _con


def q(sql: str, args=()) -> list[dict]:
    with _lock:
        return [dict(r) for r in con().execute(sql, args).fetchall()]


def one(sql: str, args=()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql: str, args=()) -> int:
    with _lock:
        cur = con().execute(sql, args)
        con().commit()
        return cur.lastrowid


def xmany(sql: str, seq) -> None:
    with _lock:
        con().executemany(sql, seq)
        con().commit()


def get(key: str):
    r = one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else DEFAULT_SETTINGS.get(key)


def put(key: str, value) -> None:
    x("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))


def reset() -> None:
    global _con
    with _lock:
        if _con is not None:
            _con.close()
            _con = None
        if DB_PATH.exists():
            DB_PATH.unlink()
        for f in MODELS_DIR.glob("*.joblib"):
            f.unlink()
        con()
