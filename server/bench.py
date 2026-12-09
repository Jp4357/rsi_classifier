"""Replay a teacher pipeline on the frozen bench (see locked/improve_rule.py for the definition and the rule).

One replay of one bench, all plain code except the labelers:
  seed model (frozen trainer config, bench SEED rows) scores the bench POOL
  -> the pipeline's selection picks `batch` rows, with evidence from the SEED rows
  -> labelers label them (the pool's human labels stay hidden; they only grade the labeler afterwards)
  -> small model retrains on SEED + teacher labels with confidence >= min_conf
  -> macro-F1 on the bench TEST rows (human labels)
Results are cached by pipeline fingerprint, so the current pipeline is replayed once, not every generation.
"""
from __future__ import annotations

import json
import random
import threading
import time
from collections import Counter

from locked import improve_rule
from locked.score import fit_calibrated, macro_f1

from . import engine, store, teacher
from .trace import Trace

BENCH_FILE = store.MODELS_DIR.parent / "bench.json"
CACHE_DIR = store.MODELS_DIR.parent / "bench_cache"


def _rows(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    got = {r["id"]: r for r in store.q(f"SELECT id, text, label FROM rows WHERE status='labeled' AND id IN "
                                       f"({','.join('?' * len(ids))})", tuple(ids))}
    return [got[i] for i in ids if i in got]


def load_or_build() -> dict:
    """The frozen bench. Built on first use from today's human labels, then never changed."""
    if BENCH_FILE.is_file():
        b = json.loads(BENCH_FILE.read_text(encoding="utf-8"))
        if len(_rows(b["test"][:5])) == min(5, len(b["test"])):  # still the same dataset
            return b
    split = engine.EFFECTIVE_SPLIT
    q = lambda s: store.q(f"SELECT id, text, label FROM rows WHERE status='labeled' AND {split}=? ORDER BY id", (s,))  # noqa: E731
    b = improve_rule.build_bench(q("train"), q("test") + q("vault"), q("val"), engine.search_seed_config())
    b["created_at"] = store.now()
    BENCH_FILE.write_text(json.dumps(b), encoding="utf-8")
    return b


def describe(b: dict) -> dict:
    return {"benches": [{"name": x["name"], "seed": len(x["seed"]), "pool": len(x["pool"])} for x in b["benches"]],
            "test_rows": len(b["test"]), "val_rows": len(b["val"]), "trainer_config": b["config"],
            "created_at": b.get("created_at")}


def cached(fp: str) -> list[dict] | None:
    p = CACHE_DIR / f"{fp}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def replay(tr: Trace, pipe: dict, tag: str, work_dir, deadline: float, use_cache: bool = True) -> list[dict]:
    """Replay `pipe` on every bench (benches side by side). tag names the labeler rows, e.g. "cur" / "cand"."""
    if use_cache and (hit := cached(pipe["fingerprint"])):
        ph = tr.begin("code", f"Bench: {tag} (cached)", f"Pipeline {pipe.get('version') or 'candidate'} was already "
                      "replayed on this frozen bench; reuse its scores", "server/bench.py:replay", pipe["fingerprint"])
        tr.end(ph, io_out=" · ".join(f"{r['name']} F1 {r['f1']:.3f}" for r in hit))
        return hit
    b = load_or_build()
    test, val = _rows(b["test"]), _rows(b["val"])
    cats = list(store.get("categories"))
    out: list[dict | None] = [None] * len(b["benches"])

    def one(k: int, bench: dict):
        seed_rows, pool = _rows(bench["seed"]), _rows(bench["pool"])
        lv = pipe["levers"]
        t0 = time.time()
        with tr.phase("code", f"{bench['name']} · {tag}: pick rows", f"Seed model ({len(seed_rows)} human rows) scores "
                      f"the pool; {lv['selection'].replace('_', ' ')} picks {lv['batch']}",
                      "server/bench.py:replay", f"{len(pool)} pool rows") as ph:
            seed_model = fit_calibrated(b["config"], [r["text"] for r in seed_rows], [r["label"] for r in seed_rows],
                                        [r["text"] for r in val], [r["label"] for r in val])
            preds, confs = seed_model.predict_conf([r["text"] for r in pool])
            cands = [{**r, "pred": p, "confidence": float(c)} for r, p, c in zip(pool, preds, confs)]
            rng = random.Random(f"{bench['name']}|{pipe['fingerprint']}")
            picked = teacher.select_rows(cands, int(lv["batch"]), lv["selection"], rng)
            items, _, row_of, examples = teacher.build_items(picked, [], seed_rows, int(lv["evidence_k"]),
                                                             int(lv["examples_per_class"]), rng)
            ph["out"] = f"{len(items)} rows"
        lab = teacher.label_items(tr, items, cats, examples, pipe, work_dir / f"{bench['name']}_{tag}", deadline,
                                  sub_prefix=f"{bench['name']}·{tag}·")
        with tr.phase("code", f"{bench['name']} · {tag}: train + score", "Retrain the frozen trainer on seed + teacher "
                      f"labels with confidence ≥ {lv['min_conf']}; macro-F1 on the bench test rows",
                      "locked/improve_rule.py:decide", f"{len(lab['raw'])} raw labels") as ph:
            labels = teacher._clean(lab["raw"], {it["id"] for it in items}, set(cats))
            truth = {iid: next(r["label"] for r in picked if r["id"] == rid) for iid, rid in row_of.items()}
            answered = {i: v for i, v in labels.items() if v["category"]}
            right = [i for i, v in answered.items() if v["category"] == truth[i]]
            used = [(i, v) for i, v in answered.items() if v["confidence"] >= float(lv["min_conf"])]
            used_right = sum(1 for i, v in used if v["category"] == truth[i])
            Xtr = [r["text"] for r in seed_rows] + [next(it["text"] for it in items if it["id"] == i) for i, _ in used]
            ytr = [r["label"] for r in seed_rows] + [v["category"] for _, v in used]
            m = fit_calibrated(b["config"], Xtr, ytr, [r["text"] for r in val], [r["label"] for r in val])
            yte = [r["label"] for r in test]
            pred_te, _ = m.predict_conf([r["text"] for r in test])
            base_te, _ = seed_model.predict_conf([r["text"] for r in test])
            f1, base = macro_f1(yte, pred_te, cats), macro_f1(yte, base_te, cats)
            errors = Counter(f"{truth[i]} → {v['category']}" for i, v in answered.items() if v["category"] != truth[i])
            res = {"name": bench["name"], "f1": round(f1, 4), "seed_only_f1": round(base, 4),
                   "teacher_effect": round(f1 - base, 4), "spend": round(lab["spend"], 4), "tokens": lab["tokens"],
                   "sent": len(items), "answered": len(answered), "abstained": len(labels) - len(answered),
                   "unanswered": len(items) - len(labels),
                   "labeler_accuracy": round(len(right) / len(answered), 4) if answered else None,
                   "trained_on": len(used), "trained_wrong": len(used) - used_right,
                   "wasted": len(items) - len(used), "labeler_errors": dict(errors.most_common(6)),
                   "labelers": lab["n_lanes"], "seconds": round(time.time() - t0, 1)}
            ph["out"] = f"F1 {f1:.3f} (seed only {base:.3f})"
            ph["stats"].update(labeler_accuracy=res["labeler_accuracy"], spend=res["spend"])
        out[k] = res

    threads = [threading.Thread(target=one, args=(k, bn), daemon=True) for k, bn in enumerate(b["benches"])]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if any(r is None for r in out):
        raise RuntimeError("a bench replay failed (see the trace)")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / f"{pipe['fingerprint']}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out  # type: ignore[return-value]
