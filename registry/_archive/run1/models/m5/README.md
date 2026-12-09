# model: m4 -> m5 (test F1 93.6% -> 97.4%)

Layer 1 run `teach_20261209_132802` on pipeline `v3` (Qwen qwen3:4b-instruct).

| | m4 (live) | m5 (candidate) |
|---|---|---|
| test macro-F1 (human-labelled rows) | 93.6% | 97.4% |
| auto-accept coverage at 95% precision | 98.7% | 100.0% |

- Qwen labelled rows trained on: **89** (training only, never graded on)
- canaries (hidden human-labelled rows): **100.0%** agreement
- teacher effect (same config with vs without Qwen labels): **+0.078**
- promoted for: **f1**

The locked gate (`locked/code_gate.py`) already passed, so this PR merges automatically; merging is what makes the model live. Model weights stay local; the manifest records how it was made.
