"""Simulate the self-improving classifier for N days.

  day loop:  oracle reveals new labels -> Layer 1 builds a challenger ->
             locked Gate decides promotion -> champion model saved
  every K days: Layer 2 runs a wave and may promote a better researcher spec

Usage:
  python run.py                          # offline, no API key needed
  python run.py --days 28 --director-every 7
  python run.py --backend claude         # needs anthropic + credentials
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
import warnings
from pathlib import Path

import joblib

import data
import director
import researcher
from locked.model_space import DEFAULT
from locked.score import Gate, Lab, Timer

warnings.filterwarnings("ignore", module="sklearn")
HERE = Path(__file__).parent
OUT = HERE / "results"


def db_init(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS layer1 (run_id TEXT, day INT, report TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS layer2 (run_id TEXT, day INT, wave TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS specs (run_id TEXT, version TEXT, spec TEXT)")
    return con


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=28)
    ap.add_argument("--director-every", type=int, default=7)
    ap.add_argument("--backend", choices=["offline", "claude"], default="offline")
    ap.add_argument("--dataset", choices=["synthetic", "newsgroups"], default="synthetic")
    ap.add_argument("--variants", type=int, default=4, help="Layer 2 specs per wave")
    ap.add_argument("--repeats", type=int, default=3, help="Layer 1 runs per spec per wave")
    ap.add_argument("--no-director", action="store_true", help="Layer 1 only (ablation)")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    run_id = f"{args.backend}-{args.dataset}-s{args.seed}{'-nodir' if args.no_director else ''}"
    OUT.mkdir(exist_ok=True)
    (OUT / "models" / run_id).mkdir(parents=True, exist_ok=True)
    con = db_init(OUT / "rsi.sqlite")
    con.execute("DELETE FROM layer1 WHERE run_id=?", (run_id,))
    con.execute("DELETE FROM layer2 WHERE run_id=?", (run_id,))
    con.execute("DELETE FROM specs WHERE run_id=?", (run_id,))

    ds = data.load(args.dataset, seed=args.seed)
    oracle = data.Oracle(ds)
    print(f"[{run_id}] {len(ds.texts)} rows, classes={ds.classes}")
    print(f"split sizes: { {s: len(ds.rows(s)) for s in data.SPLITS} }\n")

    champion = dict(DEFAULT)
    spec = dict(researcher.BASE_SPEC)
    con.execute("INSERT INTO specs VALUES (?,?,?)", (run_id, spec["version"], json.dumps(spec)))
    reports, rows = [], []

    print(f"{'day':>3} {'labels':>6} {'spec':>10} {'champ_test':>10} {'chall_test':>10} "
          f"{'vault':>6} {'promo':>5} {'reward':>7} {'cost$':>6}")
    for day in range(1, args.days + 1):
        labelled = oracle.labelled(day)

        # ---- Layer 1: researcher builds a challenger ----
        lab = Lab(ds, labelled)
        with Timer() as t:
            challenger, tried = researcher.run(spec, lab, champion, seed=args.seed * 1000 + day,
                                               backend=args.backend)
        gate = Gate(ds, labelled)
        res = gate.judge(champion, challenger, lab.cost_usd, t.minutes)
        model = res.pop("_model")
        if res["promoted"]:
            champion = challenger
            joblib.dump({"config": champion, "model": model},
                        OUT / "models" / run_id / f"day{day:02d}.joblib")
        report = {"day": day, "researcher_version": spec["version"], "labels": len(labelled),
                  "experiments": lab.experiments, "tried": tried[-6:], "champion": champion, **res}
        reports.append(report)
        con.execute("INSERT INTO layer1 VALUES (?,?,?)", (run_id, day, json.dumps(report)))
        live_test = res["test_macro_f1_after"] if res["promoted"] else res["test_macro_f1_before"]
        live_vault = res["vault_macro_f1_after"] if res["promoted"] else res["vault_macro_f1_before"]
        rows.append({"day": day, "labels": len(labelled), "spec": spec["version"],
                     "champion_test_f1": live_test, "champion_vault_f1": live_vault,
                     "challenger_test_f1": res["test_macro_f1_after"], "promoted": res["promoted"],
                     "reward": res["reward"], "cost_usd": res["cost_usd"]})
        print(f"{day:>3} {len(labelled):>6} {spec['version']:>10} {res['test_macro_f1_before']:>10.4f} "
              f"{res['test_macro_f1_after']:>10.4f} {live_vault:>6.3f} "
              f"{'YES' if res['promoted'] else '-':>5} {res['reward']:>7.2f} {res['cost_usd']:>6.2f}")

        # ---- Layer 2: director improves the researcher ----
        if not args.no_director and day % args.director_every == 0:
            print(f"    -- Layer 2 wave {day // args.director_every} on frozen day-{day} snapshot --")
            wave = director.run_wave(day // args.director_every, spec, reports, ds, labelled, champion,
                                     backend=args.backend, k=args.variants, repeats=args.repeats,
                                     seed=args.seed)
            for c in wave["candidates"]:
                print(f"       {c['version']:>10}  mean reward {c['mean_reward']:>7.2f}  "
                      f"mean test F1 {c['mean_test_f1']:.4f}")
            if wave["promoted"]:
                spec = wave["new_default"]
                con.execute("INSERT INTO specs VALUES (?,?,?)", (run_id, spec["version"], json.dumps(spec)))
                print(f"       => new default researcher {spec['version']}: "
                      f"n_experiments={spec['n_experiments']} explore={spec['explore_prob']} "
                      f"mutate_k={spec['mutate_k']}")
            else:
                print(f"       => keep {spec['version']} (no candidate beat it by {director.PROMOTE_MARGIN})")
            con.execute("INSERT INTO layer2 VALUES (?,?,?)",
                        (run_id, day, json.dumps({k: v for k, v in wave.items() if k != "new_default"})))
        con.commit()

    # ---- summary + overfitting check ----
    with open(OUT / f"history_{run_id}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    last = rows[-1]
    base_test, base_vault = reports[0]["test_macro_f1_before"], reports[0]["vault_macro_f1_before"]
    print(f"\nhand-written baseline (day 1): test F1 {base_test:.4f}, vault {base_vault:.4f}")
    print(f"live champion (day {last['day']}):       test F1 {last['champion_test_f1']:.4f}, "
          f"vault {last['champion_vault_f1']:.4f}")
    if (last["champion_test_f1"] - base_test) > 0.02 and (last["champion_vault_f1"] - base_vault) < 0.005:
        print("ALERT: test improved but vault did not -> possible overfitting to the test split")
    print(f"total cost ${sum(r['cost_usd'] for r in rows):.2f}; final champion: {json.dumps(champion)}")
    print(f"final researcher spec: {json.dumps({k: spec[k] for k in ('version', 'n_experiments', 'explore_prob', 'mutate_k')})}")
    _plot(rows, run_id)


def _plot(rows, run_id):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    days = [r["day"] for r in rows]
    fig, (a, b) = plt.subplots(1, 2, figsize=(11, 4))
    a.plot(days, [r["champion_test_f1"] for r in rows], label="champion test")
    a.plot(days, [r["champion_vault_f1"] for r in rows], label="champion vault", ls="--")
    a.set(title="Layer 0: live model macro-F1", xlabel="day")
    a.legend()
    b.plot(days, [r["reward"] for r in rows], marker="o", ms=3)
    b.set(title="Layer 1: researcher reward per run", xlabel="day")
    fig.tight_layout()
    fig.savefig(OUT / f"curves_{run_id}.png", dpi=110)
    print(f"plot: {OUT / f'curves_{run_id}.png'}")


if __name__ == "__main__":
    sys.exit(main())
