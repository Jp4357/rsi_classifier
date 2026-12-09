# model: m5 -> m6 (test F1 69.7% -> 71.1%)

Layer 1 run `teach_20261209_142135` on pipeline `v1` (TypeSafe Jev).

| | m5 (live) | m6 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 69.7% | 71.1% |
| auto-accept coverage at 95% precision | 36.1% | 50.8% |

- Qwen labelled rows trained on: **186** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.357**
- promoted for: **coverage**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
