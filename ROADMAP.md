# Roadmap: from config search to a local RSI software factory

Goal: cover the "Local RSI Software Factory" plan on one Windows laptop (8 CPU cores, 32 GB, **no GPU**),
with no API key: Claude via your Claude Code login, Qwen via Ollama.

## Ground rules (apply to every phase)

- **CPU only.** Classifiers: scikit-learn, LightGBM, XGBoost. No PyTorch or transformers anywhere in the loop.
  LLMs: Qwen 4B-class through Ollama (CPU), or Claude Code (runs remotely).
- **The agent proposes, the code decides.** Every change an agent makes is measured by locked code before it counts.
- **Locked zone** (no agent can write it): `locked/` (scorer, `code_gate.py`, `sandbox.py` with the caps), data splits,
  `sandbox/Dockerfile` and `sandbox/predict_entry.py`, the workflow runner.
- **Agent-written code only runs inside the sandbox:** `docker run --rm --network none --cpus 2 --memory 4g
  --pids-limit 100 --read-only`, data mounted read-only, hard timeout, only `out/` is harvested.
- **The host never loads an agent's model file.** The gate sends holdout *features* (no labels) into a fresh
  sandbox, gets predictions back as JSON, and scores them itself.

## Phases

| # | Phase | Done when |
|---|---|---|
| 1 ✅ | **Sandbox**: CPU-only image (Python, scikit-learn, LightGBM, XGBoost, pandas), `sandbox.sh` with the caps above | A test `train.py` runs in the container, has no network, and gets killed at the timeout |
| 2 ✅ | **Safe gate**: candidate predictions come from a container; host scores macro-F1, log-loss, per-class F1, latency | Gate rejects a candidate that regresses any class; a malicious model file can't touch the host |
| 3 ✅ | **Code-writing researcher**: Layer 1 writes `hypothesis.txt` + `train.py` in `runs/{run_id}/`, runs it in the sandbox, fixes errors until a time/turn budget ends. Claude Code (headless) or Qwen fallback | `runs/{id}/` holds `hypothesis.txt`, `train.py`, `patch.diff`, `console.log`, `metrics.json`; the gate can publish its model |
| 4 ✅ | **Parallel waves** (infinite-agentic-loop pattern): an orchestrator picks N distinct directions, launches N researchers, each with its own run folder and container; only the **validation** winner goes to the test gate | A wave of N = 3 runs side by side on the laptop, and no two researchers pursue the same idea |
| 5 ✅ | **Wave view** on the dashboard: one lane per researcher (hypothesis, stage, fixes, CPU/memory, console tail, val score) and the candidates → val winner → gate → published funnel | You can watch a wave live |
| 6 | **Level 1 mutation, wider**: Layer 2 also edits `wave_config.json` (how many slots go to features, tuning, ensembles) | A Layer 2 wave can change slot allocation and is judged on reward |
| 7 | **Level 2 mutation, tools**: Layer 2 writes helpers into `sandbox/tools/` (e.g. `inspect_confusion_slices.py`); tools run only inside the sandbox | A tool is kept only if waves with it beat waves without it |
| 8 | **Level 3 mutation, control flow**: Layer 2 edits `workflow.json`, a graph of stages (screen with fast CV → fully train top k → self-critique → save) run by a locked runner. For a Claude Code researcher, also its procedure and sub-agent files | A new workflow is kept only if it beats the incumbent on reward |
| 9 | **DGM-style archive**: every workflow version kept; new variants can branch from any good ancestor, not only the current best. Versions in Git, auto-rollback if the win rate drops | The archive and lineage show on the dashboard; a bad workflow rolls back by itself |
| 10 | **Quarantine buffer**: flag conflicting labels and outliers; confident-but-wrong gating; Layer 1 triggers on k ≥ 25 matching errors | Poisoned labels in a test CSV are held back |
| 11 | **Tabular CSVs**: choose a target column, numeric/categorical features, LightGBM | A non-text CSV works end to end |

## Status

- **Phase 1 done.** `sandbox/Dockerfile` (python 3.12-slim, scikit-learn 1.7, LightGBM 4.6, `xgboost-cpu` 3.0, pandas; 676 MB,
  no GPU libraries), launched by `locked/sandbox.py`. Verified: no network, read-only root and data, killed at the timeout.
- **Phase 2 done.** `locked/code_gate.py`: researcher sees only `train.csv`/`val.csv`; the gate sends val+test+vault texts
  (shuffled, no labels) into a fresh sandbox, parses `predictions.json`, fits temperature on val, and checks macro-F1,
  bootstrap, coverage, log-loss, per-class regression (≤ 0.10 for classes with ≥ 5 test rows), latency p50 ≤ 20 ms,
  model ≤ 200 MB. Verified on a hand-written candidate and on a booby-trapped pickle (payload stayed in the container).
- **Phase 3 done.** `server/code_researcher.py` + template `researcher_ws/` (CLAUDE.md procedure, `researcher_prompt.md`
  for Layer 2 to edit later, `baseline_train.py`, `sandbox.sh`). Backends `claude_code` (headless, tools limited to
  Read/Write/Edit/Glob/Grep + `bash sandbox.sh`) and `ollama_code` (Qwen loop, JSON {hypothesis, code}).
  `POST /api/sandbox/run` enforces the per-run budget. Published agent models are `SandboxModel`s served only through
  the sandbox (2,600 rows in 1.8 s, then cached). First Claude run: 2 sandbox runs, val 0.806 -> 0.839, but the
  gate kept the champion (test 0.903 -> 0.901), as it should. 93 s, 10 turns.
- **Phases 4-5 done.** `code_researcher.run_layer1` runs a wave: an orchestrator (Claude Code, Qwen, or a fixed idea pool)
  assigns `code_parallel` distinct directions; each researcher works in parallel in `runs/{wave}_r{k}/` with its own
  container (named after the run, so `/api/sandbox/stats` shows its CPU/memory). The host measures each researcher's
  validation score through the sandbox; only the winner sees the test gate. Dashboard: `WaveView` (one live lane per
  researcher + funnel). First 3-lane wave: 8 sandbox runs, ~6 min; R1 (soft-voting ensemble) won val 0.854 and was
  published (test 0.903 -> 0.915). The host check caught R3 claiming 0.842 while its saved model scored 0.830.
- Rebuild the image after changing the Dockerfile: `docker build -t rsi-sandbox:latest sandbox`.

## Budget notes

- About 3 sandboxes at once (2 CPUs, 4 GB each).
- Parallel researchers: Claude sub-agents run in parallel well but use plan quota N times faster.
  Qwen on CPU answers one request at a time, so Qwen researchers take turns and only their training overlaps.
- Scoring a workflow change needs several Layer 1 waves, so Layer 2 tests 2–3 variants per wave, every 5–10 Layer 1 runs.
