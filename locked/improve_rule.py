"""LOCKED: how Layer 2 (the improver) is measured. No agent may edit this file.

The improver changes the teacher pipeline (its levers and its labeler prompt). Each change is replayed on a
frozen BENCH and judged here, by code, so the researcher can't grade its own work.

Bench
  Built once from human labels and then frozen (app_data/bench.json), like his "bench tenants":
  every bench has a small human SEED (what the small model starts from), a POOL of human-labelled rows the
  teacher labels without seeing their human labels, and the shared human TEST rows. A replay:
  seed model scores the pool -> the pipeline picks rows -> labelers label them -> the small model retrains on
  seed + confident teacher labels -> macro-F1 on TEST. The trainer config is frozen too, so only the teacher
  pipeline can move the score.

Keep rule (one hypothesis per generation)
  accuracy first: keep when mean bench F1 rises >= MIN_GAIN and no bench falls more than MAX_DROP;
  spend second:   keep when mean F1 stays within SAME_BAND, no bench falls more than MAX_DROP,
                  and labeler spend falls >= MIN_SPEND_CUT.
  Anything else is reverted, and logged so it is never tried again.
"""
from __future__ import annotations

import random

N_BENCHES = 2
SEED_ROWS = 100       # human labels the bench's small model starts from
POOL_ROWS = 150       # human-labelled rows the teacher may label (their labels stay hidden from it)

MIN_GAIN = 0.010      # +1.0 point mean macro-F1
MAX_DROP = 0.010      # no bench may lose more than 1.0 point
SAME_BAND = 0.005     # "accuracy unchanged" = within 0.5 point
MIN_SPEND_CUT = 0.15  # spend win needs >= 15% less labeler spend

W_ACCURACY = 100.0    # reward: points of mean F1 gained ...
W_SPEND = 10.0        # ... plus a little for spend saved (fraction of current spend)


def build_bench(train: list[dict], test: list[dict], val: list[dict], cfg: dict, seed: int = 2026) -> dict:
    """train/test/val: [{"id", "text", "label"}] human-labelled rows. Returns the frozen bench definition."""
    if len(train) < SEED_ROWS + 40:
        raise ValueError(f"need at least {SEED_ROWS + 40} human-labelled train rows for a bench (have {len(train)})")
    benches = []
    for b in range(N_BENCHES):
        rng = random.Random(seed + b)
        ids = [r["id"] for r in train]
        rng.shuffle(ids)
        benches.append({"name": f"B{b + 1}", "seed": sorted(ids[:SEED_ROWS]),
                        "pool": sorted(ids[SEED_ROWS:SEED_ROWS + POOL_ROWS])})
    return {"benches": benches, "test": sorted(r["id"] for r in test), "val": sorted(r["id"] for r in val),
            "config": cfg, "seed": seed}


def decide(current: list[dict], candidate: list[dict]) -> dict:
    """current/candidate: one result per bench, same order: {"name", "f1", "spend"}. Returns the verdict."""
    deltas = [round(c["f1"] - b["f1"], 4) for b, c in zip(current, candidate)]
    mean = round(sum(deltas) / len(deltas), 4)
    worst = min(deltas)
    spend_b = sum(b.get("spend") or 0 for b in current)
    spend_c = sum(c.get("spend") or 0 for c in candidate)
    spend_cut = round((spend_b - spend_c) / spend_b, 4) if spend_b > 0 else 0.0
    no_crash = worst >= -MAX_DROP
    if mean >= MIN_GAIN and no_crash:
        keep, why = True, f"accuracy: mean bench F1 {mean:+.3f} (>= {MIN_GAIN:+.3f}), worst bench {worst:+.3f}"
    elif mean >= -SAME_BAND and no_crash and spend_cut >= MIN_SPEND_CUT:
        keep, why = True, f"spend: F1 {mean:+.3f} (within {SAME_BAND}), labeler spend {-spend_cut:+.0%}"
    else:
        keep = False
        why = ("a bench fell " + f"{worst:+.3f} (limit -{MAX_DROP})" if not no_crash else
               f"not enough: mean F1 {mean:+.3f} (need {MIN_GAIN:+.3f}) and spend {-spend_cut:+.0%} "
               f"(need -{MIN_SPEND_CUT:.0%} at equal accuracy)")
    reward = round(W_ACCURACY * mean + W_SPEND * spend_cut, 3)
    return {"keep": keep, "reason": why, "reward": reward, "mean_delta": mean, "worst_delta": worst,
            "deltas": deltas, "spend_current": round(spend_b, 4), "spend_candidate": round(spend_c, 4),
            "spend_cut": spend_cut,
            "rule": {"min_gain": MIN_GAIN, "max_drop": MAX_DROP, "same_band": SAME_BAND,
                     "min_spend_cut": MIN_SPEND_CUT}}
