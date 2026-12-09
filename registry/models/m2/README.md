# model: m1 -> m2 (test F1 39.8% -> 45.8%)

Layer 1 run `teach_20261209_141841` on pipeline `v1` (TypeSafe Jev).

| | m1 (live) | m2 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 39.8% | 45.8% |
| auto-accept coverage at 95% precision | 15.2% | 21.7% |

- Qwen labelled rows trained on: **30** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.060**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
