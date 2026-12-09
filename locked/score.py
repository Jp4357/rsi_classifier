"""LOCKED scoring script. Agents never edit it and never see test/vault rows.

- CalibratedModel: a fitted pipeline plus a temperature fitted on validation, so
  "confidence" means the same thing whichever classifier is live.
- Lab:  what a researcher gets. Train + validation rows only, plus a cost meter.
- Gate: champion vs challenger on the held-out test split (+ vault for humans),
        paired bootstrap for the promotion decision, coverage, and the reward.
"""
from __future__ import annotations

import time

import numpy as np
from sklearn.metrics import f1_score

from .model_space import build_pipeline, key, validate_config

COST_PER_EXPERIMENT_USD = 0.02   # simulated compute cost per training run
PROMOTE_MIN_DELTA = 0.005        # challenger must beat champion by >= 0.5 pt macro-F1 ...
PROMOTE_MIN_CONFIDENCE = 0.80    # ... in >= 80% of paired bootstrap resamples
                                 # (0.90 blocked real +4pt gains while the test set was ~60 rows)
PROMOTE_MIN_COVERAGE_GAIN = 0.05  # or: >= 5 pt more rows auto-accepted at the precision target,
                                  #     with test macro-F1 no lower than the champion's
PRECISION_TARGET = 0.95          # auto-accepted rows must be at least this accurate
W_GAIN, W_COVERAGE, W_COST, W_MINUTES = 100.0, 50.0, 0.5, 0.1


def macro_f1(y_true, y_pred, classes) -> float:
    return float(f1_score(y_true, y_pred, labels=classes, average="macro", zero_division=0))


# ------------------------------------------------------------- calibration
def _raw_scores(pipeline, texts) -> np.ndarray:
    if hasattr(pipeline, "predict_proba"):
        return np.log(np.clip(pipeline.predict_proba(texts), 1e-9, 1.0))
    d = pipeline.decision_function(texts)
    return np.column_stack([-d, d]) if d.ndim == 1 else d


def _softmax(z: np.ndarray) -> np.ndarray:
    e = np.exp(z - z.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


class CalibratedModel:
    """Pipeline + temperature T: confidence = max softmax(scores / T)."""

    def __init__(self, pipeline, temperature: float = 1.0):
        self.pipeline = pipeline
        self.temperature = temperature
        self.classes_ = pipeline.classes_

    def fit_temperature(self, texts, labels) -> "CalibratedModel":
        if not texts:
            return self
        z = _raw_scores(self.pipeline, texts)
        index = {c: i for i, c in enumerate(self.classes_)}
        keep = [j for j, y in enumerate(labels) if y in index]
        if not keep:
            return self
        z, y = z[keep], np.array([index[labels[j]] for j in keep])
        best_t, best_nll = 1.0, np.inf
        for t in np.logspace(-2, 2, 81):  # grid search keeps it dependency-free and robust
            p = _softmax(z / t)[np.arange(len(y)), y]
            nll = -np.log(np.clip(p, 1e-12, 1.0)).mean()
            if nll < best_nll:
                best_t, best_nll = float(t), nll
        self.temperature = best_t
        return self

    def predict_proba(self, texts) -> np.ndarray:
        return _softmax(_raw_scores(self.pipeline, texts) / self.temperature)

    def predict_conf(self, texts) -> tuple[list[str], np.ndarray]:
        p = self.predict_proba(texts)
        idx = p.argmax(axis=1)
        return [str(self.classes_[i]) for i in idx], p[np.arange(len(idx)), idx]

    def predict(self, texts):
        return self.pipeline.predict(texts)


def coverage_at_precision(y_true, y_pred, conf, target: float = PRECISION_TARGET) -> dict:
    """Largest share of rows that can be auto-accepted (most confident first) while the
    accepted rows stay >= target accurate. Also returns the confidence cut-off that does it."""
    n = len(y_true)
    if n == 0:
        return {"coverage": 0.0, "threshold": None}
    order = np.argsort(-np.asarray(conf))
    correct = (np.asarray(y_true)[order] == np.asarray(y_pred)[order]).astype(float)
    precision = np.cumsum(correct) / np.arange(1, n + 1)
    ok = np.nonzero(precision >= target)[0]
    if len(ok) == 0:
        return {"coverage": 0.0, "threshold": None}
    k = int(ok[-1]) + 1
    return {"coverage": round(k / n, 4), "threshold": round(float(np.asarray(conf)[order][k - 1]), 4)}


def fit_calibrated(cfg, Xtr, ytr, Xva, yva) -> CalibratedModel:
    pipeline = build_pipeline(cfg)
    pipeline.fit(Xtr, ytr)
    return CalibratedModel(pipeline).fit_temperature(Xva, yva)


# ------------------------------------------------------------------ Lab
class Lab:
    """Sandbox handed to Layer 1. Exposes train/val only and meters cost."""

    def __init__(self, ds, labelled_rows: list[int]):
        self._ds = ds
        self.classes = ds.classes
        tr = [i for i in labelled_rows if ds.split[i] == "train"]
        va = [i for i in labelled_rows if ds.split[i] == "val"]
        self._Xtr, self._ytr = [ds.texts[i] for i in tr], [ds.labels[i] for i in tr]
        self._Xva, self._yva = [ds.texts[i] for i in va], [ds.labels[i] for i in va]
        self.cost_usd = 0.0
        self.experiments = 0
        self._cache: dict[str, float] = {}

    def stats(self) -> dict:
        counts = {c: self._ytr.count(c) for c in self.classes}
        return {"n_train": len(self._ytr), "n_val": len(self._yva), "train_label_counts": counts,
                "examples": [{"text": t, "label": y} for t, y in zip(self._Xtr[:8], self._ytr[:8])]}

    def try_config(self, cfg: dict) -> float:
        """Train on train split, return validation macro-F1 (reward 1)."""
        cfg = validate_config(cfg)
        k = key(cfg)
        if k in self._cache:
            return self._cache[k]
        self.experiments += 1
        self.cost_usd += COST_PER_EXPERIMENT_USD
        model = build_pipeline(cfg)
        model.fit(self._Xtr, self._ytr)
        score = macro_f1(self._yva, model.predict(self._Xva), self.classes)
        self._cache[k] = score
        return score

    def add_llm_cost(self, usd: float):
        self.cost_usd += usd


# ------------------------------------------------------------------ Gate
def _bootstrap_win_rate(y, pa, pb, classes, n=500, seed=0) -> float:
    rng = np.random.default_rng(seed)
    y, pa, pb = np.asarray(y), np.asarray(pa), np.asarray(pb)
    wins = 0
    for _ in range(n):
        idx = rng.integers(0, len(y), len(y))
        if macro_f1(y[idx], pb[idx], classes) > macro_f1(y[idx], pa[idx], classes):
            wins += 1
    return wins / n


class Gate:
    """Held-out judge. Refits both configs on today's train labels, calibrates on
    validation, and scores on test (and vault, for the overfitting check)."""

    def __init__(self, ds, labelled_rows: list[int]):
        self._ds = ds
        lab = set(labelled_rows)
        pick = lambda s: [i for i in ds.rows(s) if i in lab]  # noqa: E731
        tr, va = pick("train"), pick("val")
        self._Xtr, self._ytr = [ds.texts[i] for i in tr], [ds.labels[i] for i in tr]
        self._Xva, self._yva = [ds.texts[i] for i in va], [ds.labels[i] for i in va]
        te, vt = ds.rows("test"), ds.rows("vault")
        self._Xte, self._yte = [ds.texts[i] for i in te], [ds.labels[i] for i in te]
        self._Xvt, self._yvt = [ds.texts[i] for i in vt], [ds.labels[i] for i in vt]
        self._cache: dict[str, tuple] = {}

    def evaluate(self, model) -> dict:
        """Scores for an already-trained model (used to re-score old versions)."""
        c = self._ds.classes
        if not hasattr(model, "predict_conf"):  # CalibratedModel and SandboxModel both have it
            model = CalibratedModel(model)
        out = {"test_f1": None, "vault_f1": None, "coverage": None, "auto_threshold": None}
        if self._Xte:
            pred, conf = model.predict_conf(self._Xte)
            cov = coverage_at_precision(self._yte, pred, conf)
            out.update(test_f1=round(macro_f1(self._yte, pred, c), 4), coverage=cov["coverage"],
                       auto_threshold=cov["threshold"])
        if self._Xvt:
            out["vault_f1"] = round(macro_f1(self._yvt, model.predict_conf(self._Xvt)[0], c), 4)
        return out

    def _preds(self, cfg):
        k = key(validate_config(cfg))
        if k not in self._cache:
            m = fit_calibrated(cfg, self._Xtr, self._ytr, self._Xva, self._yva)
            te_pred, te_conf = m.predict_conf(self._Xte)
            self._cache[k] = (m, te_pred, te_conf, m.predict_conf(self._Xvt)[0])
        return self._cache[k]

    def judge(self, champion: dict, challenger: dict, cost_usd: float, minutes: float) -> dict:
        c = self._ds.classes
        _, ch_te, ch_conf, ch_vt = self._preds(champion)
        model, cl_te, cl_conf, cl_vt = self._preds(challenger)
        before, after = macro_f1(self._yte, ch_te, c), macro_f1(self._yte, cl_te, c)
        cov_before = coverage_at_precision(self._yte, ch_te, ch_conf)
        cov_after = coverage_at_precision(self._yte, cl_te, cl_conf)
        cov_gain = cov_after["coverage"] - cov_before["coverage"]
        win_rate = _bootstrap_win_rate(self._yte, ch_te, cl_te, c) if after > before else 0.0
        f1_win = (after - before) >= PROMOTE_MIN_DELTA and win_rate >= PROMOTE_MIN_CONFIDENCE
        coverage_win = cov_gain >= PROMOTE_MIN_COVERAGE_GAIN and after >= before
        norm_gain = (after - before) / max(1e-6, 1.0 - before)  # gain relative to headroom
        reward = float(W_GAIN * norm_gain + W_COVERAGE * cov_gain - W_COST * cost_usd - W_MINUTES * minutes)
        return {
            "test_macro_f1_before": round(before, 4), "test_macro_f1_after": round(after, 4),
            "vault_macro_f1_before": round(macro_f1(self._yvt, ch_vt, c), 4),
            "vault_macro_f1_after": round(macro_f1(self._yvt, cl_vt, c), 4),
            "coverage_before": cov_before["coverage"], "coverage_after": cov_after["coverage"],
            "auto_threshold_after": cov_after["threshold"],
            "bootstrap_win_rate": round(win_rate, 3), "promoted": bool(f1_win or coverage_win),
            "promoted_for": "f1" if f1_win else "coverage" if coverage_win else None,
            "reward": round(reward, 3), "cost_usd": round(cost_usd, 3),
            "minutes": round(minutes, 3), "_model": model,
        }


class Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *a):
        self.minutes = (time.perf_counter() - self.t0) / 60
