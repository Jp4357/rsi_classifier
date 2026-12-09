"use client";

import { useEffect, useState } from "react";
import { Badge, Card, INK_BG, INK_VAR, type Ink } from "@/components/ui";
import { api, type SandboxStat } from "@/lib/api";
import type { FanoutWave, Lane, LaneStage } from "@/lib/useEvents";

const STAGES: LaneStage[] = ["reading", "writing code", "in sandbox", "scored", "finished"];
const LANE_INK: Ink[] = ["pink", "blue", "mint", "orange"];

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

function useSandboxStats(active: boolean) {
  const [stats, setStats] = useState<SandboxStat[]>([]);
  useEffect(() => {
    if (!active) { setStats([]); return; }
    let stop = false;
    const tick = async () => { try { const s = await api<SandboxStat[]>("/sandbox/stats"); if (!stop) setStats(s); } catch {} };
    tick();
    const t = setInterval(tick, 3000);
    return () => { stop = true; clearInterval(t); };
  }, [active]);
  return stats;
}

function secs(from: string | null, to: string | null, now: number) {
  if (!from) return "";
  const s = Math.max(0, Math.round(((to ? new Date(to).getTime() : now) - new Date(from).getTime()) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

/** Tiny val-F1 sparkline per sandbox run, with the champion as a dashed line. */
function Spark({ vals, champion, budget, color }: { vals: number[]; champion: number | null; budget: number; color: string }) {
  const W = 220, H = 46, P = 4;
  const all = [...vals, ...(champion != null ? [champion] : [])];
  if (!all.length) return <div className="h-[46px] grid place-items-center text-[10px] text-muted">no scored run yet</div>;
  const lo = Math.min(...all) - 0.01, hi = Math.max(...all) + 0.01;
  const n = Math.max(budget, vals.length, 2);
  const x = (i: number) => P + (i * (W - 2 * P)) / (n - 1);
  const y = (v: number) => P + (1 - (v - lo) / (hi - lo)) * (H - 2 * P);
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-[46px]" role="img"
      aria-label={`validation macro-F1 per sandbox run: ${vals.map((v) => v.toFixed(3)).join(", ") || "none"}`}>
      {champion != null && <line x1={P} x2={W - P} y1={y(champion)} y2={y(champion)} stroke="var(--muted)" strokeDasharray="3 3" strokeWidth={1} />}
      {vals.length > 1 && <polyline fill="none" stroke="var(--text)" strokeWidth={1.5}
        points={vals.map((v, i) => `${x(i)},${y(v)}`).join(" ")} />}
      {vals.map((v, i) => (
        <circle key={i} cx={x(i)} cy={y(v)} r={4} fill={color} stroke="var(--text)" strokeWidth={1.5}>
          <title>{`run ${i + 1}: ${v.toFixed(3)}`}</title>
        </circle>
      ))}
    </svg>
  );
}

function LaneCard({ L, w, stat, now }: { L: Lane; w: FanoutWave; stat?: SandboxStat; now: number }) {
  const best = L.vals.length ? Math.max(...L.vals) : null;
  const active = w.running && L.stage !== "finished";
  const stageIdx = STAGES.indexOf(L.stage === "fixing an error" ? "in sandbox" : L.stage);
  const ink = LANE_INK[L.lane % 4];
  return (
    <div style={{ ["--glow" as string]: INK_VAR[ink] }}
      className={`relative min-w-0 sheet-sm bg-panel flex flex-col overflow-hidden transition-all duration-500
        ${active ? "node-active" : L.winner ? "shadow-[5px_5px_0_var(--ink-mint)]" : ""}`}>
      <div className={`flex items-center gap-2 border-b-2 border-ink px-3 py-2 ${INK_BG[ink]} text-[#1f1a3d]`}>
        <span className={`grid h-8 w-8 shrink-0 place-items-center rounded-full border-2 border-[#1f1a3d] bg-[#fffaf0] font-display text-sm font-extrabold ${active ? "wiggle" : ""}`}>R{L.lane + 1}</span>
        <div className="min-w-0 flex-1">
          <div className="font-display text-sm font-bold">{L.stage}{active && <span className="ml-1.5 inline-block h-1.5 w-1.5 rounded-full bg-[#1f1a3d] animate-ping align-middle" />}</div>
          <div className="font-mono text-[10px] tabular-nums opacity-80">{secs(L.startedAt, L.finishedAt, now)} · {L.tools} tool calls</div>
        </div>
        {L.winner && <span className="chip bg-[#fffaf0] -rotate-3">★ val winner</span>}
      </div>
      <div className="flex flex-col gap-2 p-3">
      <p className="text-xs leading-snug line-clamp-3" title={L.direction ?? ""}>
        <span className="text-muted">Direction: </span>{L.direction ?? "free choice"}
      </p>

      <div className="flex gap-1" aria-label={`stage ${L.stage}`}>
        {STAGES.map((s, i) => (
          <div key={s} title={s} className={`h-2 flex-1 rounded-full border border-ink transition-colors duration-500
            ${i <= stageIdx ? (L.stage === "fixing an error" && i === stageIdx ? "bg-orange" : INK_BG[ink]) : "bg-line"}`} />
        ))}
      </div>

      <div className="grid grid-cols-3 gap-1 text-center">
        <div className="rounded-lg border-[1.5px] border-line bg-bg py-1"><div className="text-[10px] text-muted">sandbox</div>
          <div className="text-sm font-semibold tabular-nums">{L.runs}/{w.budget}</div></div>
        <div className="rounded-lg border-[1.5px] border-line bg-bg py-1"><div className="text-[10px] text-muted">fixes</div>
          <div className={`text-sm font-semibold tabular-nums ${L.fixes ? "text-warn" : ""}`}>{L.fixes}</div></div>
        <div className="rounded-lg border-[1.5px] border-line bg-bg py-1"><div className="text-[10px] text-muted">best val</div>
          <div className={`text-sm font-semibold tabular-nums ${best != null && w.championVal != null && best > w.championVal ? "text-good" : ""}`}>
            {best != null ? best.toFixed(3) : "—"}</div></div>
      </div>

      <Spark vals={L.vals} champion={w.championVal} budget={w.budget} color={INK_VAR[ink]} />

      <div className="text-[10px] text-muted tabular-nums h-3">
        {stat ? <>container <b className="text-ink">{stat.cpu}</b> CPU · {stat.mem?.split("/")[0]?.trim()}</> :
          L.stage === "in sandbox" ? "starting container…" : "no container running"}
      </div>

      {L.lastSay && <p key={L.lastSay} className="fade-in rounded-xl rounded-tl-none border-[1.5px] border-ink bg-panel px-2.5 py-1 text-xs line-clamp-3" style={{ boxShadow: `2px 2px 0 ${INK_VAR[ink]}` }}>“{L.lastSay.replace(/[*`#|>]/g, "")}”</p>}
      {L.lastTool && active && <p className="font-mono text-[10px] text-muted truncate" title={L.lastTool}>▸ {L.lastTool}</p>}
      {L.logTail && (
        <pre className="max-h-24 overflow-auto rounded-lg bg-[#1f1a3d] text-[#cfe9df] p-2 font-mono text-[10px] leading-tight whitespace-pre-wrap break-all">
          {L.logTail.trim().split("\n").slice(-6).join("\n")}
        </pre>
      )}

      {(L.valHost != null || L.stage === "finished") && (
        <div className="text-xs tabular-nums border-t border-line pt-1.5">
          host-measured val <b className="text-ink">{L.valHost != null ? L.valHost.toFixed(3) : "pending"}</b>
          {L.claimedVal != null && <span className="text-muted"> (claimed {L.claimedVal.toFixed(3)})</span>}
        </div>
      )}
      {L.hypothesis && !active && <p className="text-[11px] text-muted line-clamp-2" title={L.hypothesis}>{L.hypothesis}</p>}
      <div className="flex flex-wrap gap-2 text-[11px]">
        {["hypothesis.txt", "train.py", "patch.diff", "console.log"].map((f) => (
          <a key={f} className="rounded-full border-[1.5px] border-line px-2 py-0.5 font-mono text-muted hover:border-ink hover:text-ink" href={`/api/runs/${L.runId}/files/${f}`} target="_blank" rel="noreferrer">{f}</a>
        ))}
      </div>
      </div>
    </div>
  );
}

function Funnel({ w }: { w: FanoutWave }) {
  const done = w.lanes.filter((l) => l.stage === "finished").length;
  const checked = w.lanes.filter((l) => l.valHost != null).length;
  const winner = w.lanes.find((l) => l.winner);
  const steps = [
    { k: "researching", t: `${w.lanes.length} researchers`, s: `${done}/${w.lanes.length} finished` },
    { k: "host check", t: "host checks val", s: checked ? `${checked} scored by the host` : "sandbox predictions, labels kept here" },
    { k: "test gate", t: "val winner", s: winner ? `R${winner.lane + 1} · ${winner.valHost?.toFixed(3)}` : "—" },
    { k: "finished", t: "locked test gate", s: w.gate ? `test ${w.gate.before?.toFixed(3) ?? "—"} → ${w.gate.after?.toFixed(3) ?? "—"}` : "hidden test + vault" },
  ];
  const order = ["researching", "host check", "test gate", "finished"];
  const at = order.indexOf(w.phase);
  return (
    <div className="mt-4 grid gap-2 sm:grid-cols-5 items-stretch">
      {steps.map((st, i) => (
        <div key={st.k} style={{ ["--glow" as string]: "var(--ink-yellow)" }} className={`relative sheet-sm p-2 text-xs transition-all duration-500
          ${i === at && w.running ? "node-active bg-panel" : i <= at ? "bg-yellow text-[#1f1a3d]" : "bg-panel opacity-70"}`}>
          <div className="font-mono text-[9px] uppercase tracking-[0.16em] opacity-70">0{i + 1}</div>
          <div className="font-display font-bold">{st.t}</div><div className="tabular-nums opacity-80">{st.s}</div>
        </div>
      ))}
      <div className={`sheet-sm p-2 text-xs ${w.gate ? (w.gate.promoted ? "bg-mint text-[#1f1a3d]" : "bg-panel") : "bg-panel border-dashed"}`}>
        <div className="font-mono text-[9px] uppercase tracking-[0.16em] opacity-70">05</div>
        <div className="font-display font-bold">{w.gate ? (w.gate.promoted ? "published ✓" : "champion kept") : "result"}</div>
        <div className="opacity-80">{w.gate ? (w.gate.checks[0] ?? (w.gate.promoted ? "new live model" : "didn't beat it on test")) : "waiting"}</div>
      </div>
    </div>
  );
}

export function WaveView({ w }: { w: FanoutWave }) {
  const now = useNow(w.running);
  const stats = useSandboxStats(w.running);
  const cols = { 1: "lg:grid-cols-1", 2: "lg:grid-cols-2", 3: "lg:grid-cols-3", 4: "lg:grid-cols-4" }[w.lanes.length] ?? "lg:grid-cols-3";
  return (
    <Card ink="blue" title={<span className="flex flex-wrap items-center gap-2">Layer 1 · fan-out wave <span className="font-mono text-xs text-muted">{w.waveId}</span>
      {w.running ? <Badge tone="accent">{w.phase} · {secs(w.startedAt, null, now)}</Badge> : <Badge>finished</Badge>}</span>}
      right={<span className="text-xs text-muted">directions by {w.planner} · champion val {w.championVal?.toFixed(3) ?? "—"}</span>}>
      <div className={`grid gap-3 sm:grid-cols-2 ${cols}`}>
        {w.lanes.map((L) => <LaneCard key={L.runId} L={L} w={w} now={now} stat={stats.find((s) => s.name.includes(L.runId))} />)}
      </div>
      <Funnel w={w} />
      <p className="mt-2 text-[11px] text-muted">
        Each researcher has its own folder and its own Docker sandbox (no network, 2 CPUs, 4 GB). Only the researcher with the best
        host-measured validation score goes to the test gate, so the test set isn&apos;t spent on every idea.
      </p>
    </Card>
  );
}
