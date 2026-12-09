"""LOCKED. The promotion gate for models written by agents (Layer 1 code researchers).

The host never unpickles an agent's model. Instead:
  1. Validation, test and vault TEXTS (no labels, shuffled, no split info) go into a fresh sandbox
     together with the candidate's out/ folder, mounted read-only.
  2. sandbox/predict_entry.py loads the model inside the container and writes predictions.json.
  3. The host parses that JSON (size-capped) and scores it here against labels it never shared.

Checks before promotion (all must pass):
  - predictions are well formed and use known classes
  - model folder <= MAX_MODEL_MB, single-row latency p50 <= MAX_LATENCY_MS
  - no class with >= MIN_CLASS_SUPPORT test rows loses more than MAX_CLASS_REGRESSION F1
  - and then the usual rule from score.py: test macro-F1 gain >= PROMOTE_MIN_DELTA with paired
    bootstrap win rate >= PROMOTE_MIN_CONFIDENCE, or a coverage win with F1 no lower.
"""
from __future__ import annotations

import copy
import csv
import random
import shutil
import tempfile
from pathlib import Path

import numpy as np
from sklearn.metrics import f1_score, log_loss

from . import sandbox
from .score import (PROMOTE_MIN_CONFIDENCE, PROMOTE_MIN_COVERAGE_GAIN, PROMOTE_MIN_DELTA, W_COST, W_COVERAGE,
                    W_GAIN, W_MINUTES, Gate, _bootstrap_win_rate, _softmax, coverage_at_precision, macro_f1)

MAX_MODEL_MB = 200
MAX_LATENCY_MS = 20.0
MIN_CLASS_SUPPORT = 5
MAX_CLASS_REGRESSION = 0.10   # test sets here are small (~70 rows); a stricter rule would be noise
PREDICT_TIMEOUT_S = 300


def export_dev_data(ds, labelled_rows: list[int], dest: Path) -> dict:
    """What a code researcher may see: train.csv and val.csv (text,label). Never test or vault."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    lab = set(labelled_rows)
    counts = {}
    for split in ("train", "val"):
        rows = [i for i in ds.rows(split) if i in lab]
        with open(dest / f"{split}.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["text", "label"])
            w.writerows([ds.texts[i], ds.labels[i]] for i in rows)
        counts[split] = len(rows)
    return counts


def _folder_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file()) / 1e6


def sandbox_predict(model_dir: Path, texts: list[str], seed: int = 0, label: str | None = None) -> tuple[dict | None, str]:
    """Predict `texts` with the candidate in a sandbox. Returns (parsed result in input order, log)."""
    order = list(range(len(texts)))
    random.Random(seed).shuffle(order)
    tmp = Path(tempfile.mkdtemp(prefix="rsi-gate-"))
    try:
        data_dir, pred_dir = tmp / "data", tmp / "pred"
        data_dir.mkdir()
        pred_dir.mkdir()
        with open(data_dir / "holdout.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "text"])
            w.writerows([str(k), texts[i]] for k, i in enumerate(order))
        res = sandbox.run(["python", "/opt/rsi/predict_entry.py"],
                          mounts=[(Path(model_dir), "/model", False), (data_dir, "/data", False),
                                  (pred_dir, "/pred", True)],
                          timeout=PREDICT_TIMEOUT_S, workdir="/pred", label=label)
        out = sandbox.read_json(pred_dir / "predictions.json") if res.ok else None
        if not out or len(out.get("pred", [])) != len(texts) or len(out.get("ids", [])) != len(texts):
            return None, res.log + ("\n[gate] timed out" if res.timed_out else "\n[gate] no valid predictions.json")
        back = {int(k): j for j, k in enumerate(out["ids"])}  # shuffled position -> row in output
        pos = [back[k] for k in range(len(texts))]
        inv = [0] * len(texts)
        for k, i in enumerate(order):
            inv[i] = pos[k]
        result = {"pred": [str(out["pred"][j]) for j in inv],
                  "latency_ms_p50": out.get("latency_ms_p50"), "latency_ms_p95": out.get("latency_ms_p95")}
        if isinstance(out.get("proba"), list) and out.get("classes"):
            result["classes"] = [str(c) for c in out["classes"]]
            result["proba"] = np.asarray([out["proba"][j] for j in inv], dtype=float)
        return result, res.log
    except (KeyError, ValueError, TypeError) as e:
        return None, f"[gate] malformed predictions: {e}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _temperature(proba: np.ndarray, classes: list[str], y: list[str]) -> float:
    idx = {c: i for i, c in enumerate(classes)}
    keep = [j for j, v in enumerate(y) if v in idx]
    if not keep:
        return 1.0
    z = np.log(np.clip(proba[keep], 1e-9, 1.0))
    yy = np.array([idx[y[j]] for j in keep])
    best_t, best = 1.0, np.inf
    for t in np.logspace(-2, 2, 81):
        nll = -np.log(np.clip(_softmax(z / t)[np.arange(len(yy)), yy], 1e-12, 1.0)).mean()
        if nll < best:
            best_t, best = float(t), nll
    return best_t


def _per_class(y, pred, classes) -> dict:
    f = f1_score(y, pred, labels=classes, average=None, zero_division=0)
    return {c: round(float(v), 4) for c, v in zip(classes, f)}


def host_val_score(gate: Gate, model_dir: Path, label: str | None = None) -> float | None:
    """Validation macro-F1 measured by the HOST (predictions from the sandbox, labels kept here).
    Used to pick a wave's winner, so no researcher can win by writing a flattering metrics.json."""
    if not (Path(model_dir) / "model.joblib").is_file() or not gate._Xva:
        return None
    out, _ = sandbox_predict(Path(model_dir), gate._Xva, label=label)
    return None if out is None else round(macro_f1(gate._yva, out["pred"], gate._ds.classes), 4)


class SandboxModel:
    """A published agent-written model. It is only ever run inside the sandbox; the host keeps
    the folder path, the class list and a temperature fitted on validation. Predictions are cached
    per text, so re-scoring and re-routing don't start a container for rows already seen."""
    kind = "sandbox"
    batch_all = True

    def __init__(self, model_dir, classes: list[str], temperature: float = 1.0):
        self.model_dir = Path(model_dir)
        self.classes_ = list(classes)
        self.temperature = float(temperature)
        self._cache: dict[str, tuple[str, float]] = {}

    def predict_conf(self, texts: list[str]) -> tuple[list[str], np.ndarray]:
        missing = list(dict.fromkeys(t for t in texts if t not in self._cache))
        if missing:
            out, log = sandbox_predict(self.model_dir, missing)
            if out is None:
                raise RuntimeError(f"sandbox model {self.model_dir} failed to predict: {log[-300:]}")
            if "proba" in out:
                p = _softmax(np.log(np.clip(out["proba"], 1e-9, 1.0)) / self.temperature)
                k = p.argmax(axis=1)
                for t, i, conf in zip(missing, k, p[np.arange(len(k)), k]):
                    self._cache[t] = (out["classes"][i], float(conf))
            else:
                for t, lab in zip(missing, out["pred"]):
                    self._cache[t] = (lab, 0.5)
        got = [self._cache[t] for t in texts]
        return [g[0] for g in got], np.array([g[1] for g in got])

    def predict(self, texts):
        return self.predict_conf(texts)[0]


def champion_preds(gate: Gate, champion) -> tuple[list[str], np.ndarray, list[str]]:
    """(test preds, test confidences, vault preds) for a champion given as a config (refit on the host,
    trusted code) or as a model object with predict_conf (e.g. a SandboxModel)."""
    if isinstance(champion, dict):
        _, te, conf, vt = gate._preds(champion)
        return te, conf, vt
    n = len(gate._Xte)
    pred, conf = champion.predict_conf(gate._Xte + gate._Xvt)
    return list(pred[:n]), np.asarray(conf[:n]), list(pred[n:])


def _decide(gate: Gate, champ, chall_te, chall_conf, chall_vt, cost_usd, minutes, report) -> dict:
    """Shared promotion rule + per-class check + reward. Mutates and returns report."""
    c = gate._ds.classes
    ch_te, ch_conf, ch_vt = champ
    before, after = macro_f1(gate._yte, ch_te, c), macro_f1(gate._yte, chall_te, c)
    cov_before = coverage_at_precision(gate._yte, ch_te, ch_conf)
    cov_after = coverage_at_precision(gate._yte, chall_te, chall_conf)
    pc_before, pc_after = _per_class(gate._yte, ch_te, c), _per_class(gate._yte, chall_te, c)
    support = {k: gate._yte.count(k) for k in c}
    for k in c:
        if support[k] >= MIN_CLASS_SUPPORT and pc_after[k] < pc_before[k] - MAX_CLASS_REGRESSION:
            report["checks"].append(f"FAIL class {k!r} F1 {pc_before[k]:.2f} -> {pc_after[k]:.2f}")
    cov_gain = cov_after["coverage"] - cov_before["coverage"]
    win_rate = _bootstrap_win_rate(gate._yte, ch_te, chall_te, c) if after > before else 0.0
    f1_win = (after - before) >= PROMOTE_MIN_DELTA and win_rate >= PROMOTE_MIN_CONFIDENCE
    coverage_win = cov_gain >= PROMOTE_MIN_COVERAGE_GAIN and after >= before
    passed = not any(x.startswith("FAIL") for x in report["checks"])
    norm_gain = (after - before) / max(1e-6, 1.0 - before)
    reward = float(W_GAIN * norm_gain + W_COVERAGE * cov_gain - W_COST * cost_usd - W_MINUTES * minutes)
    report.update(
        test_macro_f1_before=round(before, 4), test_macro_f1_after=round(after, 4),
        vault_macro_f1_before=round(macro_f1(gate._yvt, ch_vt, c), 4),
        vault_macro_f1_after=round(macro_f1(gate._yvt, chall_vt, c), 4),
        coverage_before=cov_before["coverage"], coverage_after=cov_after["coverage"],
        auto_threshold_after=cov_after["threshold"], per_class_before=pc_before, per_class_after=pc_after,
        bootstrap_win_rate=round(win_rate, 3), reward=round(reward, 3), cost_usd=round(cost_usd, 3),
        minutes=round(minutes, 3), promoted=bool(passed and (f1_win or coverage_win)),
        promoted_for=("f1" if f1_win else "coverage" if coverage_win else None) if passed else None)
    if passed:
        report["checks"].append("PASS safety and per-class checks")
    return report


def _failed(report, msg, cost_usd, minutes) -> dict:
    report["checks"].append(f"FAIL {msg}")
    report.update(promoted=False, promoted_for=None, reward=round(-W_COST * cost_usd - W_MINUTES * minutes, 3),
                  cost_usd=round(cost_usd, 3), minutes=round(minutes, 3))
    return report


def judge_code(gate: Gate, champion, model_dir: Path, cost_usd: float, minutes: float) -> dict:
    """Challenger = agent model folder, scored only via the sandbox. Champion = config or model object.
    On success report["_model"] is a SandboxModel ready to publish."""
    c = gate._ds.classes
    report = {"checks": [], "candidate": str(model_dir)}
    champ = champion_preds(gate, champion)
    cov0 = coverage_at_precision(gate._yte, champ[0], champ[1])
    report.update(test_macro_f1_before=round(macro_f1(gate._yte, champ[0], c), 4), coverage_before=cov0["coverage"],
                  vault_macro_f1_before=round(macro_f1(gate._yvt, champ[2], c), 4))
    mb = _folder_mb(model_dir) if Path(model_dir).is_dir() else 0.0
    if not (Path(model_dir) / "model.joblib").is_file():
        return _failed(report, "no out/model.joblib", cost_usd, minutes)
    if mb > MAX_MODEL_MB:
        return _failed(report, f"model folder {mb:.0f} MB > {MAX_MODEL_MB} MB", cost_usd, minutes)

    nva, nte = len(gate._Xva), len(gate._Xte)
    out, log = sandbox_predict(Path(model_dir), gate._Xva + gate._Xte + gate._Xvt)
    report["predict_log"] = log[-2000:]
    if out is None:
        return _failed(report, "prediction in sandbox failed", cost_usd, minutes)
    unknown = sorted(set(out["pred"]) - set(c))
    if unknown:
        report["checks"].append(f"FAIL unknown classes predicted: {unknown[:5]}")

    T = 1.0
    if "proba" in out and sorted(out["classes"]) == sorted(c):
        T = _temperature(out["proba"][:nva], out["classes"], gate._yva)
        p = _softmax(np.log(np.clip(out["proba"], 1e-9, 1.0)) / T)
        k = p.argmax(axis=1)
        pred = [out["classes"][i] for i in k]          # argmax, consistent with the confidences
        conf = p[np.arange(len(k)), k]
        try:
            report["log_loss_test"] = round(float(log_loss(gate._yte, p[nva:nva + nte], labels=out["classes"])), 4)
        except ValueError:
            pass
    else:
        pred, conf = out["pred"], np.full(len(out["pred"]), 0.5)
        report["checks"].append("note: no predict_proba, so no coverage credit")
    lat = out.get("latency_ms_p50")
    if lat is not None and lat > MAX_LATENCY_MS:
        report["checks"].append(f"FAIL latency p50 {lat} ms > {MAX_LATENCY_MS} ms")

    report.update(val_macro_f1=round(macro_f1(gate._yva, pred[:nva], c), 4), temperature=round(T, 4),
                  latency_ms_p50=lat, latency_ms_p95=out.get("latency_ms_p95"), model_mb=round(mb, 2))
    _decide(gate, champ, pred[nva:nva + nte], conf[nva:nva + nte], pred[nva + nte:], cost_usd, minutes, report)
    model = SandboxModel(model_dir, c, T)
    model._cache.update({t: (pp, float(cc)) for t, pp, cc in zip(gate._Xva + gate._Xte + gate._Xvt, pred, conf)})
    report["_model"] = model
    return report


def judge_config(gate: Gate, champion, challenger_cfg: dict, cost_usd: float, minutes: float) -> dict:
    """A config challenger (from the search researchers) against any champion, e.g. a sandbox model."""
    model, te, conf, vt = gate._preds(challenger_cfg)
    report = _decide(gate, champion_preds(gate, champion), te, conf, vt, cost_usd, minutes, {"checks": []})
    report["_model"] = model
    return report


def judge_extra_train(gate: Gate, champion, cfg: dict, extra_texts: list[str], extra_labels: list[str],
                      cost_usd: float, minutes: float) -> dict:
    """Teacher lane: the same config retrained on human train labels PLUS extra (teacher) labels, judged
    against the champion by the shared rule. The extra rows only ever join TRAIN: validation (for
    calibration), test and vault stay human-labelled, so the teacher can't grade its own work."""
    model, preds = train_extra(gate, cfg, extra_texts, extra_labels)
    report = decide_extra(gate, champion, preds, len(extra_texts), cost_usd, minutes)
    report["_model"] = model
    return report


def train_extra(gate: Gate, cfg: dict, extra_texts: list[str], extra_labels: list[str]):
    """Step 1 of judge_extra_train: fit cfg on human TRAIN + extra rows. Returns (model, (test, conf, vault))."""
    aug = copy.copy(gate)
    aug._Xtr, aug._ytr = list(gate._Xtr) + list(extra_texts), list(gate._ytr) + list(extra_labels)
    aug._cache = {}
    model, te, conf, vt = aug._preds(cfg)
    return model, (te, conf, vt)


def decide_extra(gate: Gate, champion, preds, n_extra: int, cost_usd: float, minutes: float) -> dict:
    """Step 2 of judge_extra_train: score against the champion on human labels, apply the shared rule."""
    te, conf, vt = preds
    return _decide(gate, champion_preds(gate, champion), te, conf, vt, cost_usd, minutes,
                   {"checks": [], "extra_train_rows": n_extra})
