"""A run trace: every step of a run, which lane did it (you / code / agent), when, and what went in and out.

Written to <run_dir>/trace.json after every change, so the run page can draw it live:
  Timeline  one row per lane, each step a bar sized by how long it took
  Handoff   the steps as a chain of cards, with what each one handed to the next

Lanes: "you" (the human who asked), "code" (plain, repeatable code: no model judgment), "labeler"
(agents: the only place a model makes decisions). Steps in the code lane are the ones an agent can't fudge.
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path


class Trace:
    def __init__(self, run_dir: Path, run_id: str, kind: str, title: str, lanes: list[dict], meta: dict | None = None):
        self.path = run_dir / "trace.json"
        self.t0 = time.time()
        self._lock = threading.RLock()
        self.doc = {"run_id": run_id, "kind": kind, "title": title, "status": "running", "started_at": self.t0,
                    "finished_at": None, "lanes": lanes, "phases": [], "meta": meta or {},
                    "totals": {"cost_usd": 0.0, "tokens": 0, "tool_calls": 0, "agents": 0, "seconds": 0.0}}
        self.save()

    def _now(self) -> float:
        return round(time.time() - self.t0, 3)

    def save(self) -> None:
        with self._lock:
            self.doc["totals"]["seconds"] = round(time.time() - self.t0, 1)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.doc, default=str), encoding="utf-8")
            for _ in range(5):  # Windows: the reader may hold the file for a moment
                try:
                    os.replace(tmp, self.path)
                    return
                except PermissionError:
                    time.sleep(0.05)

    def begin(self, lane: str, title: str, desc: str, code: str | None = None, io_in: str | None = None,
              sub: str | None = None) -> dict:
        with self._lock:
            ph = {"id": f"p{len(self.doc['phases']) + 1}", "lane": lane, "sub": sub, "title": title, "desc": desc,
                  "code": code, "start": self._now(), "end": None, "status": "running", "in": io_in, "out": None,
                  "detail": None, "stats": {}}
            self.doc["phases"].append(ph)
            self.save()
            return ph

    def end(self, ph: dict, status: str = "ok", io_out: str | None = None, detail: str | None = None, **stats) -> None:
        with self._lock:
            ph.update(end=self._now(), status=status)
            if io_out is not None:
                ph["out"] = io_out
            if detail is not None:
                ph["detail"] = detail
            ph["stats"].update(stats)
            self.save()

    def update(self, ph: dict, **stats) -> None:
        with self._lock:
            ph["stats"].update(stats)
            self.save()

    def add(self, **totals) -> None:
        with self._lock:
            for k, v in totals.items():
                self.doc["totals"][k] = round(self.doc["totals"].get(k, 0) + v, 4)
            self.save()

    @contextmanager
    def phase(self, lane: str, title: str, desc: str, code: str | None = None, io_in: str | None = None):
        """with trace.phase(...) as ph: ...; set ph["out"] / ph["detail"] / ph["status"] inside to report."""
        ph = self.begin(lane, title, desc, code, io_in)
        try:
            yield ph
        except Exception as e:
            self.end(ph, "failed", detail=f"{type(e).__name__}: {e}")
            raise
        if ph["end"] is None:
            self.end(ph, ph["status"] if ph["status"] != "running" else "ok")

    def finish(self, status: str = "succeeded", **meta) -> None:
        with self._lock:
            for ph in self.doc["phases"]:
                if ph["end"] is None:
                    ph.update(end=self._now(), status="failed" if status == "failed" else "ok")
            self.doc.update(status=status, finished_at=time.time())
            self.doc["meta"].update(meta)
            self.save()
