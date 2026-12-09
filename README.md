# Self-improving classifier — minimal local RSI

A small version of the plan that runs on one laptop. Simulated "users" label
support tickets over time, Layer 1 builds better models, and Layer 2 improves
Layer 1.

```
day loop (Layer 0/1)                         every 7 days (Layer 2)
oracle reveals 60 new labels                 director writes K researcher specs
  -> researcher tries configs on VALIDATION    -> each runs Layer 1 R times on the
  -> locked Gate: champion vs challenger          SAME frozen snapshot
     on TEST (paired bootstrap)                -> mean reward from locked Gate
  -> promote only if clearly better            -> promote spec only if clearly better
```

| File | Role | Plan equivalent |
|---|---|---|
| `data.py` | Synthetic tickets (or 20 Newsgroups), hashed stratified splits, label oracle | User app + DB |
| `locked/model_space.py` | Allowed configs and how they're built | Training code sandbox |
| `locked/score.py` | `Lab` (train+val only) and `Gate` (test+vault, reward) | Locked scoring script |
| `researcher.py` | Layer 1: searches configs, steered by a *spec* | Inkwell |
| `director.py` | Layer 2: evolves the spec | infinite-agentic-loop |
| `run.py` | Day-by-day simulation, SQLite log, CSV, plot | Scheduler |

Agents can only change the spec and propose configs. They never touch `locked/`, the splits, or the reward weights.

## The app (Next.js + FastAPI)

```
web/ (Next.js, :3000)  --/api/* proxy-->  server/ (FastAPI, :8000)  -->  app_data/app.sqlite + models/
  Dashboard · Upload · Review                  upload, review queues, background worker running
                                               bootstrap / rescore / Layer 1 / Layer 2 jobs
```

1. **Upload** a CSV and pick the text column, plus an optional label column. The live model scores
   every row. Rows below the confidence threshold go to **Needs review**. The rest are **Auto-accepted**.
   A random 10% of rows also goes to review, whatever its confidence. These are the **random checks**.
2. **Review**: confirm or fix labels. Only human-reviewed rows count as labels. Each row's
   train/val/test/vault split is fixed by a hash when it's uploaded.
   - **Unbiased test set:** every label records its `source` (`upload`, `random`, `review`,
     `auto_confirm`, `auto_fix`). Only `upload` and `random` labels can grade a model in test/vault.
     Labels on rows the model was unsure about are used for training only. Otherwise the test set
     would fill up with hard rows and scores would fall even as the model improves.
   - **Calibrated confidence:** each model gets a temperature fitted on validation, so confidence
     means the same thing whichever classifier is live.
   - **Coverage:** the dashboard shows the share of test rows that can be auto-accepted at 95% precision,
     and the confidence threshold that achieves it ("Use suggested threshold").
   - **Like-for-like scores:** every saved model version is re-scored on today's test set after each run.
3. Once there are 10 train labels, a **bootstrap model** is trained. After that, every 50 new labels
   trigger **Layer 1**. If its challenger wins on test, it's published and every row is re-scored.
4. Every 5 Layer 1 runs trigger **Layer 2**, which may promote a new researcher spec.
   Both thresholds can be changed on the dashboard, and both layers can be run by hand.

Run it (two terminals, from `experiments/rsi_classifier`):

```powershell
..\..\.venv\Scripts\python -m uvicorn server.app:app --port 8000
```
```powershell
cd web; npm run dev
```

Open http://localhost:3000. To try it without labelling by hand, run `..\..\.venv\Scripts\python make_samples.py`,
upload `samples/tickets_seed.csv` (labels in the `label` column), then `samples/tickets_new.csv`. The new file has a hidden
`_true_label` column, so the dashboard's **Simulate reviewers** button can label 60 rows at a time.
To start over, call `POST /api/dev/reset` or delete `app_data/`.

## The agents: local Qwen (Layer 1) and your Claude Code (Layer 2)

No API key is needed. Choose both on the dashboard's **Agents** card. Watch them work in the **Live** feed.

**Layer 1 researcher: a local LLM through Ollama.** Install [Ollama](https://ollama.com) and run
`ollama pull qwen3:4b-instruct`. The researcher reads the run history and its spec's `prompt`, then asks
Qwen for model configs. Ollama's JSON-schema output limits Qwen to valid knob values. Every config is
then trained and scored on validation. A run takes about 1.5 minutes on CPU (about 19 s per LLM call).
`qwen3:8b` is smarter but about twice as slow. If Ollama is down, the run falls back to the offline search.
Settings: `layer1_backend` (`ollama` | `offline`), `ollama_model`. Override the URL with the `OLLAMA_URL` env var.

**Layer 2 director: your own Claude Code, run headless.** The backend runs
`claude -p "<run one wave, follow CLAUDE.md>"` inside `director_ws/`. That uses your normal Claude Code login, so no key is needed.
Claude Code works like an engineer in a small repo:

| `director_ws/` file | Role |
|---|---|
| `CLAUDE.md` | The director's job and the wave procedure |
| `evaluate.sh` | Its only tool with side effects: `start`, `eval <candidate.json>`, `status`, `finish` (curl to the API) |
| `wave.json`, `current_spec.json`, `reports.json` | Written by the backend: baseline reward, levers, budget, recent Layer 1 reports |
| `hypotheses.md` | The director's own log across waves (its memory) |
| `candidates/`, `results/`, `decision.json` | Its proposals, the measured results, and its pick |

One wave:
1. The backend freezes the labels and scores the current researcher spec. That's the baseline.
2. Claude Code reads the reports and hypotheses and writes 2–4 candidate specs. For an Ollama
   researcher these change the prompt and budget.
3. Each `eval` runs Layer 1 a few times with that candidate (`director_repeats`). The budget is `director_max_evals`.
4. Claude Code logs its verdicts in `hypotheses.md`, writes `decision.json`, then runs `finish`.
5. **The agent proposes, the code decides.** The backend promotes only a candidate it measured itself,
   and only if its mean reward beats the baseline by at least 2.0. With `director_requires_approval`
   (the default), you approve or reject the new spec on the dashboard first.

Permissions are limited by `director_ws/.claude/settings.json` and `--allowedTools`. The director can run
`bash evaluate.sh …` and write only its own files. It never sees the data, the scorer or the model.
To run a wave yourself and watch it in the terminal:

```powershell
cd director_ws; claude "/director"
```

Settings: `director` (`claude_code` | `offline`), `director_max_evals`, `director_repeats`,
`director_requires_approval`, `director_timeout_min`. A wave with 3 evaluations × 2 repeats took 32 minutes on a laptop CPU;
almost all of it is Qwen (Claude Code itself spent about a minute over 14 turns).

## Headless simulation (offline, no API key, ~6 min)

From the repo root (the root `.venv` already has scikit-learn):

```powershell
cd experiments\rsi_classifier
..\..\.venv\Scripts\python run.py
```

Useful flags: `--days 14`, `--director-every 7`, `--variants 4`, `--repeats 3`,
`--seed 1`, `--no-director` (Layer 1 only — compare it with a normal run to see what Layer 2 adds),
`--dataset newsgroups` (downloads ~14 MB through scikit-learn on first use).

Outputs land in `results/`: `rsi.sqlite` (every Layer 1 report, Layer 2 wave and spec version),
`history_<run>.csv`, `curves_<run>.png`, and each promoted model in `models/<run>/dayNN.joblib`.

## Run with Claude as researcher + director

Sign in with `ant auth login`, or set `ANTHROPIC_API_KEY`. Then:

```powershell
uv run --with anthropic python run.py --backend claude --days 14 --variants 3 --repeats 2
```

The model defaults to `claude-opus-5-5`. Set `RSI_MODEL=claude-haiku-5-5` for a much cheaper run.
In this mode the researcher proposes configs in batches of 4 using its spec's `prompt`, and the
director rewrites that prompt and the experiment budget. If a call fails or is refused, that step
falls back to the offline search. This path has not been run yet.

## Reward (computed in `locked/score.py` only)

```
reward = 100 * (test_after - test_before) / (1 - test_before)   # F1 gain relative to headroom
       +  50 * (coverage_after - coverage_before)                # more rows auto-accepted at 95% precision
       - 0.5 * cost_usd - 0.1 * minutes
```

A challenger is promoted if either condition holds:
- it gains at least +0.005 test macro-F1 and wins in at least 80% of paired bootstrap resamples, or
- it auto-accepts at least 5 points more test rows at 95% precision, with test F1 no lower than the champion's.
