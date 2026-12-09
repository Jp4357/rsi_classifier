# model: m11 -> m12 (test F1 82.7% -> 87.8%)

Layer 1 run `teach_20261209_142512` on pipeline `v1` (TypeSafe Jev).

| | m11 (live) | m12 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 82.7% | 87.8% |
| auto-accept coverage at 95% precision | 87.8% | 91.9% |

- Qwen labelled rows trained on: **423** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.387**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
