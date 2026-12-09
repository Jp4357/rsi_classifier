"""Runs INSIDE the sandbox for the gate. Loads the candidate model, predicts holdout texts, writes JSON.

Mounts (set by locked/sandbox.py):
  /model  (read-only)  the run's out/ folder, must contain model.joblib
  /data   (read-only)  holdout.csv with columns id,text  (no labels ever enter the sandbox)
  /pred   (writable)   predictions.json is written here
The host never unpickles the agent's model; it only parses this JSON.
"""
import csv
import json
import statistics
import time

import joblib

model = joblib.load("/model/model.joblib")
with open("/data/holdout.csv", encoding="utf-8", newline="") as f:
    rows = list(csv.DictReader(f))
texts = [r["text"] for r in rows]

pred = [str(p) for p in model.predict(texts)]
out = {"ids": [r["id"] for r in rows], "pred": pred}

if hasattr(model, "predict_proba"):
    try:
        proba = model.predict_proba(texts)
        out["classes"] = [str(c) for c in getattr(model, "classes_", [])]
        out["proba"] = [[round(float(v), 6) for v in row] for row in proba]
    except Exception as e:  # a model may not support probabilities; the gate copes
        out["proba_error"] = str(e)[:200]

lat = []
for t in texts[:50]:  # single-row latency, as served by Layer 0
    t0 = time.perf_counter()
    model.predict([t])
    lat.append((time.perf_counter() - t0) * 1000)
out["latency_ms_p50"] = round(statistics.median(lat), 3) if lat else None
out["latency_ms_p95"] = round(sorted(lat)[int(len(lat) * 0.95) - 1], 3) if lat else None

with open("/pred/predictions.json", "w", encoding="utf-8") as f:
    json.dump(out, f)
print(f"predicted {len(pred)} rows; p50 latency {out['latency_ms_p50']} ms")
