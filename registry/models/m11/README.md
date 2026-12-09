# model: m10 -> m11 (test F1 81.4% -> 82.7%)

Layer 1 run `teach_20261209_142429` on pipeline `v1` (TypeSafe Jev).

| | m10 (live) | m11 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 81.4% | 82.7% |
| auto-accept coverage at 95% precision | 73.0% | 87.8% |

- Qwen labelled rows trained on: **374** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.391**
- promoted for: **coverage**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
