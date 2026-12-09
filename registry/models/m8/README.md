# model: m7 -> m8 (test F1 73.4% -> 78.3%)

Layer 1 run `teach_20261209_142247` on pipeline `v1` (TypeSafe Jev).

| | m7 (live) | m8 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 73.4% | 78.3% |
| auto-accept coverage at 95% precision | 61.2% | 59.7% |

- Qwen labelled rows trained on: **265** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.398**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
