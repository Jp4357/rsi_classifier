# model: m9 -> m10 (test F1 79.8% -> 80.5%)

Layer 1 run `teach_20261209_142346` on pipeline `v1` (TypeSafe Jev).

| | m9 (live) | m10 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 79.8% | 80.5% |
| auto-accept coverage at 95% precision | 68.1% | 72.2% |

- Qwen labelled rows trained on: **313** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.400**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
