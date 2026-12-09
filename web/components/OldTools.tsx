"use client";

import { useEffect, useState } from "react";
import { Markdown } from "@/components/Markdown";
import { DirectorRun, ResearcherRun } from "@/components/RunPanels";
import { WaveView } from "@/components/WaveView";
import { Badge, Card } from "@/components/ui";
import { api, pct, timeAgo, type Layer2Wave, type State } from "@/lib/api";
import { fanoutWave, layer1Progress, useEvents, waveProgress } from "@/lib/useEvents";

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return <div className="flex justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="tabular-nums">{v}</dd></div>;
}

/** Tools from before the current loop: the Qwen settings-picker (old Layer 1) and the director (old Layer 2).
 *  They only run by hand now, so they live here, collapsed, instead of on the dashboard. */
export function OldTools() {
  const [open, setOpen] = useState(false);
  return (
    <details className="sheet p-4" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="flex cursor-pointer list-none flex-wrap items-baseline gap-2 [&::-webkit-details-marker]:hidden">
        <h2 className="font-display text-lg font-extrabold">{open ? "▾" : "▸"} Old tools</h2>
        <span className="text-xs text-muted">the old settings-picker and director, from before the current loop · manual only, kept for history</span>
      </summary>
      {open && <OldToolsBody />}
    </details>
  );
}

function OldToolsBody() {
  const [state, setState] = useState<State | null>(null);
  const [waves, setWaves] = useState<Layer2Wave[]>([]);
  const { events } = useEvents(3000);
  useEffect(() => {
    let alive = true;
    const tick = () => Promise.all([api<State>("/state"), api<Layer2Wave[]>("/layer2/waves")])
      .then(([s, w]) => { if (alive) { setState(s); setWaves(w); } }).catch(() => {});
    tick();
    const i = setInterval(tick, 5000);
    return () => { alive = false; clearInterval(i); };
  }, []);
  if (!state) return <p className="mt-3 text-sm text-muted">Loading…</p>;
  const l1 = layer1Progress(events);
  const fan = fanoutWave(events);
  const wave = waveProgress(events, state.agents.director_max_evals);
  return (
    <div className="mt-4 space-y-5">
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="min-w-0 space-y-5">
          <ResearcherRun l1={l1} />
          <DirectorRun wave={wave} />
        </div>
        <div className="min-w-0 space-y-5">
          <Card ink="blue" title={<>Researcher spec <Badge tone="accent">{state.researcher.version}</Badge></>}>
            <p className="text-xs text-muted mb-2">How the old settings-picker searches. The old director rewrote this.</p>
            <dl className="space-y-1 text-sm">
              <Row k="Experiments per run" v={state.researcher.n_experiments} />
              <Row k="Explore probability" v={state.researcher.explore_prob} />
              <Row k="Knobs changed per step" v={state.researcher.mutate_k} />
            </dl>
            <div className="mt-2 text-xs text-muted">Researcher prompt (read by the local LLM)</div>
            <p className="mt-1 max-h-32 overflow-y-auto whitespace-pre-wrap rounded-lg border-[1.5px] border-dashed border-line bg-bg p-2 font-mono text-[11px] leading-relaxed">{state.researcher.prompt}</p>
            <div className="mt-2 text-xs text-muted">Knob priorities (offline search)</div>
            <div className="mt-1 flex flex-wrap gap-1">
              {Object.entries(state.researcher.param_weights).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
                <Badge key={k} tone={v > 1 ? "accent" : "neutral"}>{k} {v}</Badge>
              ))}
            </div>
          </Card>
        </div>
      </div>
      {fan && <WaveView w={fan} />}
      <Card ink="violet" title="Old director waves (manual only)">
        <div className="space-y-3">
          {waves.length === 0 && <p className="py-6 text-center text-sm text-muted">No old director waves.</p>}
          {waves.map((w) => (
            <div key={w.id} className="sheet-sm bg-panel p-3">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-display font-bold">Wave {w.wave}</span>
                <Badge tone="accent">{w.director === "claude_code" ? "Claude Code" : "offline"}</Badge>
                <span className="text-xs text-muted">{timeAgo(w.created_at)}{w.minutes ? ` · ${w.minutes.toFixed(1)} min` : ""}</span>
                {w.pending_approval ? <Badge tone="warn">awaiting your approval</Badge>
                  : w.promoted ? <Badge tone="good">new default {w.new_default_version}</Badge>
                  : <Badge>kept {w.incumbent}</Badge>}
              </div>
              {w.decision?.reason && <Markdown text={w.decision.reason} className="mt-2 max-w-4xl text-sm" />}
              {w.verdict && <p className="mt-1 text-xs text-muted">{w.verdict}</p>}
              <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {w.candidates.map((c) => {
                  const base = c.version === w.incumbent;
                  return (
                    <div key={c.version} className={`min-w-0 rounded-xl border-[1.5px] px-2.5 py-2 text-xs ${base ? "border-dashed border-muted bg-bg" : "border-ink bg-panel"}`}>
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-semibold">{c.version}</span>
                        {base && <span className="font-mono text-[10px] uppercase tracking-wider text-muted">baseline</span>}
                      </div>
                      <div className="mt-0.5 tabular-nums"><b>{c.mean_reward.toFixed(1)}</b> <span className="text-muted">reward · F1 {pct(c.mean_test_f1)}</span></div>
                      {c.hypothesis && <p className="mt-1 text-muted line-clamp-4" title={c.hypothesis}>{c.hypothesis}</p>}
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}
