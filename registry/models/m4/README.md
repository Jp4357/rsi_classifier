# model: m3 -> m4 (test F1 62.1% -> 65.8%)

Layer 1 run `teach_20261209_142037` on pipeline `v1` (TypeSafe Jev).

| | m3 (live) | m4 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 62.1% | 65.8% |
| auto-accept coverage at 95% precision | 20.7% | 22.4% |

- Qwen labelled rows trained on: **136** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.343**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
