# model: m2 -> m3 (test F1 38.6% -> 56.9%)

Layer 1 run `teach_20261209_142008` on pipeline `v1` (TypeSafe Jev).

| | m2 (live) | m3 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 38.6% | 56.9% |
| auto-accept coverage at 95% precision | 18.2% | 21.8% |

- Qwen labelled rows trained on: **111** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.227**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
