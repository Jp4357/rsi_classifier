# model: m12 -> m13 (test F1 87.8% -> 91.0%)

Layer 1 run `teach_20261209_142555` on pipeline `v1` (TypeSafe Jev).

| | m12 (live) | m13 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 87.8% | 91.0% |
| auto-accept coverage at 95% precision | 91.9% | 97.3% |

- Qwen labelled rows trained on: **474** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.358**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
