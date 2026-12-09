# model: m6 -> m7 (test F1 69.5% -> 72.7%)

Layer 1 run `teach_20261209_142204` on pipeline `v1` (TypeSafe Jev).

| | m6 (live) | m7 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 69.5% | 72.7% |
| auto-accept coverage at 95% precision | 48.4% | 57.8% |

- Qwen labelled rows trained on: **211** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.349**
- promoted for: **coverage**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
