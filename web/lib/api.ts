export type Counts = { unscored: number; review: number; auto: number; labeled: number; audit: number };

export type ModelConfig = Record<string, string | number | boolean | null>;

export type Model = {
  version: string;
  pr_url?: string | null;
  config: ModelConfig;
  source: "bootstrap" | "layer1";
  test_f1: number | null;
  vault_f1: number | null;
  coverage: number | null;        // share of test rows auto-acceptable at >= 95% precision
  auto_threshold: number | null;  // confidence cut-off that achieves it
  scored_on: number | null;       // test rows these scores were computed on
  n_labels: number;
  live: number;
  created_at: string;
};

export type Job = {
  id: number;
  kind: string;
  status: "queued" | "running" | "done" | "failed";
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  message: string | null;
};

export type Spec = {
  version: string;
  n_experiments: number;
  explore_prob: number;
  mutate_k: number;
  param_weights: Record<string, number>;
  prompt: string;
};

export type Plateau = {
  stuck: boolean; reason: string | null; pipeline: string; runs_on_pipeline: number; window: number;
  promotions_in_window: number; gain_in_window: number; failures: number; max_failures: number;
  needs_human: string | null; trigger: string | null;
};

export type State = {
  categories: string[];
  settings: { threshold: number; audit_rate: number; auto_teach_every: number; plateau_runs: number;
    plateau_min_gain: number; canary_floor: number; l2_max_failures: number };
  plateau: Plateau;
  labels_until_teach: number | null;
  release: { mode: string; repo: string | null;
    pending_pipeline: { version: string; number: number; url: string; gen: number; parent: string } | null };
  layer1_pipeline: { version: string; batch: number; labelers: number; backend: string; labeler_model: string };
  counts: Counts;
  labelled_by_split: {
    train: number; val: number; test: number; vault: number; classes_in_train: number;
    by_source: Record<string, number>;
  };
  labels_since_layer1: number;
  layer1_runs_since_layer2: number;
  live_model: Model | null;
  researcher: Spec;
  readiness: { bootstrap: boolean; layer1: boolean; reason: string | null };
  has_truth: boolean;
  jobs_active: Job[];
  agents: Agents;
  ollama: { ok: boolean; models: string[] };
  claude_code: boolean;
  sandbox: { docker: boolean; engine: boolean; image: boolean };
  pending_spec: PendingSpec | null;
};

export type Agents = {
  layer1_backend: "claude_code" | "ollama_code" | "ollama" | "offline";
  ollama_model: string;
  director: "claude_code" | "offline";
  director_requires_approval: boolean;
  director_max_evals: number;
  director_repeats: number;
  code_max_sandbox_runs: number;
  code_timeout_min: number;
  code_parallel: number;
  teacher_backend: "claude_code" | "ollama";
  teacher_batch: number;
  teacher_parallel: number;
  teacher_min_conf: number;
};

export type SandboxStat = { name: string; cpu: string | null; mem: string | null };

export type PendingSpec = {
  spec: Spec & { derived_from?: string };
  wave: number;
  reason: string;
  mean_reward: number;
  baseline_reward: number;
};

export type LiveEvent = {
  id: number;
  job_id: number | null;
  layer: "layer1" | "layer2" | "teacher";
  ts: string;
  kind: string;
  text: string;
  data: Record<string, unknown>;
  job_kind?: string | null;
};

export type Row = {
  id: number;
  text: string;
  pred: string | null;
  confidence: number | null;
  label: string | null;
  source: string | null;
  status: string;
  audit: number;
  split: string;
  model_version: string | null;
  teacher_label?: string | null;
  teacher_conf?: number | null;
  teacher_reason?: string | null;
};

export type Layer1Run = {
  id: number;
  created_at: string;
  researcher_version: string;
  champion_version: string;
  new_version: string | null;
  labels: number;
  experiments: number;
  tried: string[];
  test_macro_f1_before: number;
  test_macro_f1_after: number;
  vault_macro_f1_before: number;
  vault_macro_f1_after: number;
  coverage_before: number;
  coverage_after: number;
  bootstrap_win_rate: number;
  promoted: boolean;
  promoted_for: "f1" | "coverage" | null;
  reward: number;
  cost_usd: number;
  backend?: string;
  kind?: string;               // "teacher" for teacher-lane runs
  canary_accuracy?: number | null;
  teacher_rows?: number;
  run_id?: string;             // code researchers only
  hypothesis?: string;
  checks?: string[];
  val_macro_f1?: number;
  champion_val_macro_f1?: number;
  code_diff_lines?: number;
  runtime_seconds?: number;
};

export type Layer2Wave = {
  id: number;
  created_at: string;
  wave: number;
  incumbent: string;
  incumbent_reward: number;
  promoted: boolean;
  new_default_version: string;
  candidates: { version: string; mean_reward: number; mean_test_f1: number; hypothesis?: string }[];
  director?: "claude_code" | "offline";
  verdict?: string;
  pending_approval?: boolean;
  decision?: { winner: string | null; reason: string };
  minutes?: number;
};

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, { cache: "no-store", ...init });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {}
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

export const post = <T,>(path: string, body?: unknown) =>
  api<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const pct = (v: number | null | undefined, digits = 1) =>
  v === null || v === undefined ? "—" : `${(v * 100).toFixed(digits)}%`;

export const timeAgo = (iso: string | null) => {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
};

// ------------------------------------------------------------------ Layer 2 (improver)
export type Levers = {
  batch: number; labelers: number; backend: "claude_code" | "ollama" | "jev"; labeler_model: string; selection: string;
  evidence_k: number; examples_per_class: number; min_conf: number; canaries: number;
};
export type PipelineInfo = {
  live: { version: string; levers: Levers; prompt: string; meta: Record<string, unknown>; fingerprint: string };
  versions: { version: string; levers: Levers; meta: { parent?: string | null; generation?: number; summary?: string; created_at?: string } }[];
};
export type BenchResult = {
  name: string; f1: number; seed_only_f1: number; teacher_effect: number; spend: number; tokens: number; sent: number;
  answered: number; abstained: number; labeler_accuracy: number | null; trained_on: number; trained_wrong: number;
  wasted: number; labeler_errors: Record<string, number>; labelers: number; seconds: number;
};
export type Decision = {
  keep: boolean; reason: string; reward: number; mean_delta: number; worst_delta: number; deltas: number[];
  spend_current: number; spend_candidate: number; spend_cut: number;
};
export type Hypothesis = { summary?: string; weakness?: string; change?: string; expected?: string; not_a_repeat?: string };
export type ResearchEntry = {
  gen: number; run_id: string; created_at: string; parent_version: string; new_version: string | null;
  summary: string; hypothesis: Hypothesis | null; diff: string | null;
  bench: { current: BenchResult[]; candidate: BenchResult[] } | null; reward: number | null;
  verdict: "kept" | "reverted" | "duplicate" | "invalid" | "rejected"; reason: string; verdict_detail: Decision | null; cost_usd: number;
  pr_url?: string | null; merge_state?: "waiting" | "merged" | "closed" | null;
};
