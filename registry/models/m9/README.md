# model: m8 -> m9 (test F1 79.0% -> 79.0%)

Layer 1 run `teach_20261209_142317` on pipeline `v1` (TypeSafe Jev).

| | m8 (live) | m9 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 79.0% | 79.0% |
| auto-accept coverage at 95% precision | 60.0% | 67.1% |

- Qwen labelled rows trained on: **290** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.415**
- promoted for: **coverage**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
