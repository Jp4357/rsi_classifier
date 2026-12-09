"use client";

import { useEffect, useState, type ReactNode } from "react";
import type { State } from "@/lib/api";
import { INK_BG, INK_VAR, type Ink } from "@/components/ui";

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

function elapsed(from: string | null | undefined, now: number) {
  if (!from) return "";
  const s = Math.max(0, Math.round((now - new Date(from).getTime()) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

function Bar({ value, max, tone = "accent" }: { value: number; max: number; tone?: "accent" | "good" | "warn" }) {
  const w = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  const bg = { accent: "bg-blue", good: "bg-mint", warn: "bg-orange" }[tone];
  return (
    <div className="mt-2 h-2.5 w-full rounded-full border-[1.5px] border-ink bg-panel overflow-hidden">
      <div className={`h-full ${bg} border-r-[1.5px] border-ink transition-[width] duration-700 ease-out`} style={{ width: `${w}%` }} />
    </div>
  );
}

type NodeState = "idle" | "active" | "waiting";

const STEP_INK: Ink[] = ["yellow", "yellow", "orange", "blue", "mint", "violet"];

function Node({ step, title, state, children, icon }: {
  step: number; title: string; state: NodeState; children: ReactNode; icon: string;
}) {
  const ink = STEP_INK[step];
  return (
    <div style={{ ["--glow" as string]: INK_VAR[ink] }}
      className={`relative min-w-0 sheet-sm bg-panel p-3 transition-all duration-500
        ${state === "active" ? "node-active" : state === "waiting" ? "shadow-[3px_3px_0_var(--ink-orange)]" : ""}`}>
      <div className="flex items-center gap-2.5">
        <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-full border-2 border-ink text-base text-[#1f1a3d] ${INK_BG[ink]}
          ${state === "active" ? "wiggle" : ""}`} aria-hidden>{icon}</span>
        <div className="min-w-0">
          <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted">step 0{step}</div>
          <div className="font-display text-[15px] font-bold leading-tight">{title}</div>
        </div>
        {state === "active" && <span className="chip ml-auto shrink-0 bg-yellow">live</span>}
        {state === "waiting" && <span className="chip ml-auto shrink-0 bg-orange">you</span>}
      </div>
      <div className="mt-2.5 text-xs text-muted space-y-0.5">{children}</div>
    </div>
  );
}

function Arrow({ active, label }: { active: boolean; label?: string }) {
  return (
    <div className="hidden xl:flex flex-col items-center justify-center px-1 text-[10px] text-muted" aria-hidden>
      <svg width="36" height="14" viewBox="0 0 44 14">
        <line x1="2" y1="7" x2="34" y2="7" stroke={active ? "var(--ink-pink)" : "var(--muted)"} strokeWidth={2.5}
          strokeDasharray="5 4" className={active ? "flow" : ""} />
        <path d="M34 2 L42 7 L34 12 Z" fill={active ? "var(--ink-pink)" : "var(--muted)"} />
      </svg>
      {label && <span className="mt-0.5 max-w-20 text-center leading-tight">{label}</span>}
    </div>
  );
}

export function Pipeline({ state }: { state: State }) {
  const jobs = state.jobs_active;
  const running = (k: string) => jobs.find((j) => j.kind === k && j.status === "running");
  const l2job = running("improve") || running("layer2"), l1job = running("teacher") || running("layer1");
  const scoring = running("rescore") || running("bootstrap");
  const qwenBusy = Boolean(l1job);
  const now = useNow(jobs.length > 0);
  const [firstLive] = useState(state.live_model?.version);
  const c = state.counts, live = state.live_model;
  const total = c.unscored + c.review + c.auto + c.labeled;
  const every = state.settings.auto_teach_every, until = state.labels_until_teach;
  const pipe = state.layer1_pipeline, pl = state.plateau;

  return (
    <section className="sheet p-4" aria-label="The self-improving loop">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-display text-2xl font-extrabold"><span className="riso-title" data-text="The loop">The loop</span></h2>
        <span className={`chip ${jobs.length ? "bg-yellow" : "bg-bg !text-ink"}`}>
          {jobs.length ? `running: ${jobs.map((j) => j.kind).join(", ")}` : "idle, waiting for labels"}
        </span>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5 xl:grid-cols-[1fr_auto_1fr_auto_1fr_auto_1fr_auto_1fr] sm:[&>*:last-child]:col-span-2 lg:[&>*:last-child]:col-span-1">
        <Node step={1} title="Upload & score" icon="⇪" state={scoring ? "active" : "idle"}>
          <div><b className="text-ink tabular-nums">{total.toLocaleString()}</b> rows</div>
          <div className="tabular-nums">{c.auto.toLocaleString()} auto-accepted · {c.review} to review</div>
          {scoring && <div className="text-accent">{scoring.kind === "bootstrap" ? "training first model" : "re-scoring every row"} · {elapsed(scoring.started_at, now)}</div>}
        </Node>
        <Arrow active={Boolean(scoring)} label="low confidence" />
        <Node step={2} title="Human review" icon="✎" state={c.review > 0 && !jobs.length ? "waiting" : "idle"}>
          <div><b className="text-ink tabular-nums">{c.labeled}</b> labels · {c.audit} random checks</div>
          {every > 0 && until != null ? (
            <>
              <div className="tabular-nums">{every - until} / {every} new labels to next auto-label run</div>
              <Bar value={every - until} max={every} tone="warn" />
            </>
          ) : <div>auto-label: manual only</div>}
        </Node>
        <Arrow active={qwenBusy} label="labels" />
        <Node step={3} title={`Layer 1 · ${pipe.backend === "jev" ? "Jev" : "Qwen"} labels → train → gate`} icon="⚗" state={qwenBusy ? "active" : "idle"}>
          {l1job ? (
            <div className="text-accent">{l1job.kind === "teacher" ? `${pipe.backend === "jev" ? "Jev" : "Qwen"} labelling unsure rows` : "old config search"} · {elapsed(l1job.started_at, now)}</div>
          ) : (
            <div>pipeline <b className="text-ink">{pipe.version}</b> · {pipe.backend === "jev" ? "TypeSafe Jev" : pipe.backend === "ollama" ? `${pipe.labelers} × ${pipe.labeler_model}` : "Claude (old)"}</div>
          )}
          <div className="tabular-nums">{pipe.batch} rows per run · then plain code trains and gates</div>
        </Node>
        <Arrow active={qwenBusy} label="challenger → locked gate" />
        <Node step={4} title="Live model" icon="◎" state={running("rescore") ? "active" : "idle"}>
          <div key={live?.version} className={`rounded px-1 -mx-1 ${live?.version !== firstLive ? "flash" : ""}`}>
            <b className="text-ink">{live?.version ?? "none"}</b> · test F1 <b className="text-ink tabular-nums">{live?.test_f1 != null ? (live.test_f1 * 100).toFixed(1) + "%" : "—"}</b>
          </div>
          <div className="tabular-nums">coverage {live?.coverage != null ? Math.round(live.coverage * 100) + "%" : "—"} at 95% precision</div>
          <div>{live ? `${live.source}, trained on ${live.n_labels} labels` : state.readiness.reason}</div>
        </Node>
        <Arrow active={Boolean(l2job)} label="reports" />
        <Node step={5} title="Layer 2 · Claude optimizer" icon="✦" state={l2job ? "active" : pl.needs_human || state.release.pending_pipeline ? "waiting" : "idle"}>
          {l2job ? (
            <div className="text-accent">improving pipeline {pipe.version} · {elapsed(l2job.started_at, now)}</div>
          ) : state.release.pending_pipeline ? (
            <a href={state.release.pending_pipeline.url} target="_blank" rel="noreferrer" className="text-warn underline">
              pipeline {state.release.pending_pipeline.version} waits for your merge: PR #{state.release.pending_pipeline.number} ↗
            </a>
          ) : pl.needs_human ? (
            <div className="text-warn line-clamp-3">{pl.needs_human}</div>
          ) : pl.stuck ? (
            <div className="text-warn">Layer 1 stuck: {pl.reason}</div>
          ) : (
            <>
              <div>asleep while Layer 1 improves</div>
              <div className="tabular-nums">{Math.min(pl.runs_on_pipeline, pl.window)} / {pl.window} runs on {pl.pipeline} checked for a plateau</div>
            </>
          )}
          <div className="tabular-nums">failed tries in a row: {pl.failures} / {pl.max_failures}</div>
        </Node>
      </div>
      <p className="mt-4 text-xs text-muted">
        <span className="mr-1 font-bold text-pink">↺</span> A better challenger replaces the live model (step 4) and every row is re-scored (step 1).
        Layer 2 wakes only when Layer 1 stops improving, and rewrites the Layer 1 pipeline (step 3) if the locked bench reward says it helps.
      </p>
    </section>
  );
}
