"use client";

import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";

// ------------------------------------------------------------------ types (server/trace.py)
export type Phase = {
  id: string; lane: string; sub: string | null; title: string; desc: string; code: string | null;
  start: number; end: number | null; status: "running" | "ok" | "rejected" | "skipped" | "failed";
  in: string | null; out: string | null; detail: string | null; stats: Record<string, unknown>;
};
export type Trace = {
  run_id: string; kind: string; title: string; status: "running" | "succeeded" | "failed";
  started_at: number; finished_at: number | null;
  lanes: { key: string; label: string; kind: "human" | "code" | "agent"; note?: string }[];
  phases: Phase[]; meta: Record<string, unknown>;
  totals: { cost_usd: number; tokens: number; tool_calls: number; agents: number; seconds: number };
};
export type TraceSummary = Pick<Trace, "run_id" | "kind" | "title" | "status" | "started_at" | "finished_at" | "totals" | "lanes"> & {
  meta: { verdict?: string; new_version?: string | null; promoted?: boolean; pipeline?: string; generation?: number };
  phases: Pick<Phase, "lane" | "sub" | "title" | "start" | "end" | "status">[];
};

// ------------------------------------------------------------------ helpers
export const dur = (s: number) =>
  s < 1 ? `${Math.max(1, Math.round(s * 1000))}ms` : s < 60 ? `${s.toFixed(1)}s` : `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, "0")}s`;
const kfmt = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : `${n}`);

const LANE_STYLE: Record<string, { ink: string; glyph: string; text: string }> = {
  human: { ink: "bg-yellow", glyph: "☺", text: "text-[#1f1a3d]" },
  code: { ink: "bg-blue", glyph: "</>", text: "text-[#1f1a3d]" },
  agent: { ink: "bg-pink", glyph: "✦", text: "text-[#1f1a3d]" },
};
const laneStyle = (l: { key: string; kind: string }) =>
  l.key === "researcher" ? { ink: "bg-violet", glyph: "◆", text: "text-[#1f1a3d]" } : LANE_STYLE[l.kind] ?? LANE_STYLE.code;
const SUB_INK = ["bg-pink", "bg-violet", "bg-orange", "bg-mint", "bg-blue", "bg-yellow"];
const STATUS_MARK: Record<Phase["status"], { mark: string; cls: string; label: string }> = {
  running: { mark: "●", cls: "bg-yellow", label: "running" },
  ok: { mark: "✓", cls: "bg-mint", label: "done" },
  rejected: { mark: "✕", cls: "bg-pink", label: "rejected" },
  skipped: { mark: "–", cls: "bg-bg", label: "skipped" },
  failed: { mark: "!", cls: "bg-pink", label: "failed" },
};

function useTrace(runId: string | null) {
  const [t, setT] = useState<Trace | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!runId) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const got = await api<Trace>(`/runs/${runId}/trace`);
        if (!alive) return;
        setT(got); setErr(null);
        if (got.status === "running") timer = setTimeout(tick, 1200);
      } catch (e) {
        if (!alive) return;
        setErr(String(e)); timer = setTimeout(tick, 2500);
      }
    };
    setT(null);
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, [runId]);
  return { t, err };
}

function useClock(active: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!active) return;
    const i = setInterval(() => setNow(Date.now() / 1000), 250);
    return () => clearInterval(i);
  }, [active]);
  return now;
}

// ------------------------------------------------------------------ page body
export function RunTrace({ runId }: { runId: string }) {
  const { t, err } = useTrace(runId);
  const [view, setView] = useState<"timeline" | "handoff">("timeline");
  const [sel, setSel] = useState<string | null>(null);
  const now = useClock(t?.status === "running");
  if (!t) return <div className="sheet p-6 text-sm text-muted">{err ? `Couldn't load this run: ${err}` : "Loading run…"}</div>;

  const elapsed = t.status === "running" ? now - t.started_at : (t.finished_at ?? now) - t.started_at;
  const ends = (p: Phase) => p.end ?? elapsed;
  const selected = t.phases.find((p) => p.id === sel) ?? null;
  const promoted = t.meta.promoted as boolean | undefined;

  return (
    <div className="space-y-5">
      {/* header */}
      <section className="sheet p-4">
        <div className="flex flex-wrap items-center gap-3">
          <span className={`chip ${t.status === "running" ? "bg-yellow" : t.status === "succeeded" ? "bg-mint" : "bg-pink"}`}>
            {t.status === "running" ? <span className="mr-1 inline-block h-2 w-2 animate-pulse rounded-full bg-[#1f1a3d]" /> : t.status === "succeeded" ? "✓ " : "! "}
            {t.status}
          </span>
          <h1 className="font-display text-xl font-extrabold">{t.title}</h1>
          <span className="font-mono text-xs text-muted">{t.run_id}</span>
          <span className="font-mono text-xs text-muted">started {new Date(t.started_at * 1000).toLocaleTimeString()}</span>
          {t.kind === "improve" && typeof t.meta.verdict === "string" ? (
            <span className={`chip ml-auto ${t.meta.verdict === "kept" ? "bg-mint" : t.meta.verdict === "reverted" ? "bg-bg" : "bg-orange"}`}>
              {t.meta.verdict}{t.meta.new_version ? ` → pipeline ${t.meta.new_version}` : ""}</span>
          ) : promoted !== undefined && (
            <span className={`chip ml-auto ${promoted ? "bg-mint" : "bg-pink"}`}>{promoted ? `promoted ${t.meta.new_version}` : "promotion rejected"}</span>
          )}
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {[
            ["cost", t.totals.cost_usd ? `$${t.totals.cost_usd.toFixed(4)}` : "$0 (local)", "bg-yellow"],
            ["time", dur(elapsed), "bg-orange"],
            ["tokens", t.totals.tokens ? kfmt(t.totals.tokens) : "—", "bg-blue"],
            ["tool calls", `${t.totals.tool_calls}`, "bg-mint"],
            ["agents", `${(t.meta.labelers as number) ?? t.totals.agents}`, "bg-pink"],
            ["steps", `${t.phases.filter((p) => p.end != null).length}/${t.phases.length}`, "bg-violet"],
          ].map(([k, v, ink]) => (
            <div key={k} className="sheet-sm flex items-stretch overflow-hidden bg-panel">
              <span className={`grid place-items-center border-r-2 border-ink px-2 font-mono text-[9px] font-semibold uppercase tracking-[0.14em] text-[#1f1a3d] ${ink}`}>{k}</span>
              <span className="px-2.5 py-1 font-mono text-sm font-semibold tabular-nums">{v}</span>
            </div>
          ))}
        </div>
      </section>

      {/* view toggle */}
      <div className="flex items-center gap-2">
        {(["timeline", "handoff"] as const).map((v) => (
          <button key={v} onClick={() => setView(v)} aria-pressed={view === v}
            className={`rounded-full border-2 px-3.5 py-1 text-sm font-semibold capitalize transition-transform hover:-translate-y-0.5 ${view === v ? "border-[#1f1a3d] bg-yellow text-[#1f1a3d] shadow-[2px_2px_0_#1f1a3d]" : "border-transparent text-muted hover:border-line hover:text-ink"}`}>
            {v}
          </button>
        ))}
        <span className="ml-2 text-xs text-muted">
          {view === "timeline" ? "each step drawn where it happened; the agent lane is the only place a model decides" : "who hands what to whom, in order"}
        </span>
      </div>

      {view === "timeline"
        ? <Timeline t={t} elapsed={elapsed} ends={ends} sel={sel} onSel={setSel} />
        : <Handoff t={t} elapsed={elapsed} ends={ends} sel={sel} onSel={setSel} />}

      {t.kind === "improve" && <Generation t={t} />}

      {selected && <PhaseDetail runId={t.run_id} p={selected} ends={ends} onClose={() => setSel(null)} />}
    </div>
  );
}

// ------------------------------------------------------------------ timeline
function Timeline({ t, elapsed, ends, sel, onSel }:
  { t: Trace; elapsed: number; ends: (p: Phase) => number; sel: string | null; onSel: (id: string) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(800);
  useLayoutEffect(() => {
    if (!box.current) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(box.current);
    return () => ro.disconnect();
  }, []);
  const total = Math.max(elapsed, 5) * 1.04;
  const x = (s: number) => (s / total) * w;
  const step = [1, 2, 5, 10, 15, 30, 60, 120, 300].find((s) => total / s <= 8) ?? 600;
  const ticks = Array.from({ length: Math.floor(total / step) + 1 }, (_, i) => i * step);

  return (
    <section className="sheet overflow-hidden">
      <div className="grid grid-cols-[150px_1fr]">
        {/* axis */}
        <div className="border-b-2 border-dashed border-line px-3 py-2 font-mono text-[10px] uppercase tracking-[0.14em] text-muted">lane</div>
        <div className="relative h-8 border-b-2 border-dashed border-line" ref={box}>
          {ticks.map((s) => (
            <span key={s} className="absolute top-2 -translate-x-1/2 font-mono text-[10px] text-muted" style={{ left: x(s) }}>
              {s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${s % 60 ? String(s % 60).padStart(2, "0") : ""}`}
            </span>
          ))}
          {t.status === "running" && <span className="absolute bottom-0 top-0 w-0.5 bg-pink" style={{ left: x(elapsed) }} />}
        </div>

        {t.lanes.map((lane) => {
          const phases = t.phases.filter((p) => p.lane === lane.key);
          const st = laneStyle(lane);
          return (
            <LaneRow key={lane.key} lane={lane} st={st} phases={phases} x={x} ends={ends} ticks={ticks}
              running={t.status === "running"} elapsed={elapsed} sel={sel} onSel={onSel} />
          );
        })}
      </div>
    </section>
  );
}

function LaneRow({ lane, st, phases, x, ends, ticks, running, elapsed, sel, onSel }: {
  lane: Trace["lanes"][number]; st: { ink: string; glyph: string; text: string }; phases: Phase[];
  x: (s: number) => number; ends: (p: Phase) => number; ticks: number[]; running: boolean; elapsed: number;
  sel: string | null; onSel: (id: string) => void;
}) {
  const agent = lane.kind === "agent";
  // agents: one row per labeler (L1..Ln). Others: one row, quick steps packed left to right so they never overlap.
  const subs = agent ? Array.from(new Set(phases.map((p) => p.sub ?? ""))) : [""];
  const ROW = agent ? (subs.length > 6 ? 46 : 64) : 46;
  const placed = useMemo(() => {
    if (agent) return phases.map((p) => ({ p, left: x(p.start), width: Math.max(x(ends(p)) - x(p.start), 56), row: subs.indexOf(p.sub ?? "") }));
    let right = -Infinity;
    const out = phases.map((p) => {
      const width = Math.max(x(ends(p)) - x(p.start), 26);
      const left = Math.max(x(p.start), right + 3);
      right = left + width;
      return { p, left, width, row: 0 };
    });
    // then pull the tail back inside the lane (quick steps at the very end would spill past the edge)
    let bound = x(Math.max(0, ...phases.map(ends))) + 30;
    for (let i = out.length - 1; i >= 0; i--) {
      out[i].left = Math.max(0, Math.min(out[i].left, bound - out[i].width));
      bound = out[i].left - 3;
    }
    return out;
  }, [phases, x, ends, agent, subs]);
  const height = Math.max(1, subs.length) * ROW + 12;

  return (
    <>
      <div className="flex flex-col justify-center gap-1 border-b-2 border-dashed border-line px-3 py-2" style={{ minHeight: height }}>
        <span className="flex items-center gap-2">
          <span className={`grid h-6 min-w-6 place-items-center rounded-md border-[1.5px] border-ink px-1 font-mono text-[10px] font-bold ${st.ink} ${st.text}`}>{st.glyph}</span>
          <span className="font-display text-sm font-bold">{lane.label}</span>
        </span>
        {lane.note && <span className="text-[11px] leading-tight text-muted">{lane.note}</span>}
        {agent && subs.length > 1 && <span className="font-mono text-[10px] text-muted">{subs.length} side by side</span>}
      </div>
      <div className="relative border-b-2 border-dashed border-line" style={{ height }}>
        {ticks.map((s) => <span key={s} className="absolute bottom-0 top-0 w-px bg-line opacity-60" style={{ left: x(s) }} />)}
        {placed.map(({ p, left, width, row }) => {
          const m = STATUS_MARK[p.status];
          const on = sel === p.id;
          const live = p.status === "running";
          if (!agent) {
            return (
              <button key={p.id} onClick={() => onSel(p.id)}
                title={`${p.title} · ${dur(ends(p) - p.start)}${p.in ? ` · in: ${p.in}` : ""}${p.out ? ` · out: ${p.out}` : ""}`}
                className={`absolute top-2 grid h-[34px] place-items-center rounded-lg border-2 border-ink font-mono text-xs font-bold text-[#1f1a3d] transition-transform hover:-translate-y-0.5 ${m.cls} ${on ? "shadow-[3px_3px_0_var(--ink-violet)] ring-2 ring-violet" : "shadow-[2px_2px_0_var(--shadow)]"} ${live ? "animate-pulse" : ""}`}
                style={{ left, width }}>
                {width > 90 ? <span className="truncate px-1.5 text-[10px]">{m.mark} {p.title}</span> : m.mark}
              </button>
            );
          }
          const k = Math.max(0, row) % SUB_INK.length;
          const said = (p.stats.said as string | undefined)?.replace(/[*`#>|]/g, "");
          return (
            <button key={p.id} onClick={() => onSel(p.id)}
              className={`sheet-sm absolute flex flex-col overflow-hidden bg-panel text-left transition-transform hover:-translate-y-0.5 ${on ? "ring-2 ring-violet" : ""}`}
              style={{ left, width, top: 6 + row * ROW, height: ROW - 8 }}>
              <span className={`flex items-center gap-1.5 border-b-2 border-ink px-2 py-0.5 text-[11px] font-bold text-[#1f1a3d] ${SUB_INK[k]} ${live ? "riso-stripes" : ""}`}>
                <span>{m.mark}</span><span>{p.sub}</span><span>{p.title}</span>
                <span className="ml-auto font-mono font-semibold tabular-nums">⏱ {dur(ends(p) - p.start)}</span>
              </span>
              <span className="truncate px-2 pt-0.5 text-[11px] text-muted">
                {live ? (said || `${p.in} · working${p.stats.tool_calls ? ` · ${p.stats.tool_calls} tool calls` : ""}${p.stats.done ? ` · ${p.stats.done} done` : ""}`) : `${p.in} → ${p.out ?? "—"}`}
              </span>
              {typeof p.stats.tool_calls === "number" && (
                <span className="flex gap-0.5 px-2 pb-1">
                  {Array.from({ length: Math.min(20, p.stats.tool_calls as number) }, (_, i) => <span key={i} className="h-1.5 w-2 rounded-sm bg-ink opacity-70" />)}
                </span>
              )}
            </button>
          );
        })}
        {running && agent && phases.length === 0 && <span className="absolute left-3 top-4 text-xs text-muted">waiting for the labelers…</span>}
        {running && <span className="absolute bottom-0 top-0 w-0.5 bg-pink opacity-70" style={{ left: x(elapsed) }} />}
      </div>
    </>
  );
}

// ------------------------------------------------------------------ handoff
type Node = { kind: "one"; p: Phase } | { kind: "group"; ps: Phase[] };

function Handoff({ t, ends, sel, onSel }:
  { t: Trace; elapsed: number; ends: (p: Phase) => number; sel: string | null; onSel: (id: string) => void }) {
  const nodes: Node[] = [];
  for (const p of t.phases) {
    const last = nodes[nodes.length - 1];
    if (p.lane === "labeler") {
      if (last?.kind === "group") last.ps.push(p);
      else nodes.push({ kind: "group", ps: [p] });
    } else nodes.push({ kind: "one", p });
  }
  const laneOf = (key: string) => t.lanes.find((l) => l.key === key);
  const outOf = (n: Node) => (n.kind === "one" ? n.p.out : `${n.ps.reduce((a, p) => a + ((p.stats.answered as number) || 0), 0)} answers`);
  const inOf = (n: Node) => (n.kind === "one" ? n.p.in : `${n.ps.length} batches`);

  return (
    <section className="sheet overflow-x-auto p-4">
      <div className="flex min-w-max items-stretch">
        {nodes.map((n, i) => {
          const isGroup = n.kind === "group";
          const lane = laneOf(isGroup ? "labeler" : n.p.lane);
          const st = lane ? laneStyle(lane) : LANE_STYLE.code;
          const ps = isGroup ? n.ps : [n.p];
          const start = Math.min(...ps.map((p) => p.start));
          const end = Math.max(...ps.map(ends));
          const status: Phase["status"] = ps.some((p) => p.status === "running") ? "running"
            : ps.some((p) => p.status === "failed") ? "failed" : isGroup ? "ok" : n.p.status;
          const m = STATUS_MARK[status];
          const on = ps.some((p) => p.id === sel);
          return (
            <div key={ps[0].id} className="flex items-center">
              {i > 0 && (
                <div className="flex w-[92px] shrink-0 flex-col items-center gap-1 px-1">
                  <span className="max-w-full truncate rounded-md border-[1.5px] border-ink bg-orange px-1.5 font-mono text-[10px] font-semibold text-[#1f1a3d]" title={outOf(nodes[i - 1]) ?? ""}>
                    {outOf(nodes[i - 1]) ?? "→"}
                  </span>
                  <span className="relative h-0.5 w-full bg-ink">
                    <span className="absolute -right-0.5 -top-[5px] text-[10px] leading-none">▶</span>
                  </span>
                  <span className="max-w-full truncate font-mono text-[9px] text-muted" title={inOf(n) ?? ""}>in: {inOf(n) ?? "—"}</span>
                </div>
              )}
              <div className={`sheet-sm flex w-[230px] flex-col overflow-hidden bg-panel ${on ? "ring-2 ring-violet" : ""} ${status === "skipped" ? "opacity-60" : ""}`}>
                <div className={`flex items-center gap-1.5 border-b-2 border-ink px-2 py-1 text-[11px] font-bold text-[#1f1a3d] ${st.ink} ${status === "running" ? "riso-stripes" : ""}`}>
                  <span className="font-mono">{st.glyph}</span>
                  <span className="uppercase tracking-wider">{lane?.label}</span>
                  <span className={`ml-auto grid h-5 min-w-5 place-items-center rounded border-[1.5px] border-ink px-1 text-[10px] ${m.cls}`} title={m.label}>{m.mark}</span>
                </div>
                <div className="flex flex-1 flex-col gap-1 p-2.5">
                  <div className="flex items-baseline gap-2">
                    <span className="font-display text-[15px] font-bold leading-tight">{isGroup ? `${ps.length} × Label` : n.p.title}</span>
                    <span className="ml-auto font-mono text-[11px] text-muted tabular-nums">⏱ {dur(end - start)}</span>
                  </div>
                  <p className="text-[12px] leading-snug text-muted">{ps[0].desc}</p>
                  {isGroup && (
                    <div className="mt-1 space-y-1">
                      {ps.map((p, k) => (
                        <button key={p.id} onClick={() => onSel(p.id)}
                          className={`flex w-full items-center gap-1.5 rounded-md border-[1.5px] border-ink px-1.5 py-0.5 text-left font-mono text-[10px] text-[#1f1a3d] ${SUB_INK[k % SUB_INK.length]} ${sel === p.id ? "ring-2 ring-violet" : ""}`}>
                          <span>{STATUS_MARK[p.status].mark}</span><span className="font-bold">{p.sub}</span>
                          <span className="truncate">{p.out ?? `${p.in}…`}</span>
                          <span className="ml-auto tabular-nums">{dur(ends(p) - p.start)}</span>
                        </button>
                      ))}
                    </div>
                  )}
                  {!isGroup && n.p.detail && <p className={`text-[11px] leading-snug ${n.p.status === "rejected" || n.p.status === "failed" ? "text-bad" : "text-ink"}`}>{n.p.detail}</p>}
                  <div className="mt-auto flex items-center gap-2 pt-1">
                    {!isGroup && <button onClick={() => onSel(n.p.id)} className="rounded-full border-[1.5px] border-line px-2 py-0.5 font-mono text-[10px] text-muted hover:border-ink hover:text-ink">details</button>}
                    {ps[0].code && <button onClick={() => onSel(ps[0].id)} className="rounded-full border-[1.5px] border-line px-2 py-0.5 font-mono text-[10px] text-muted hover:border-ink hover:text-ink">open code</button>}
                    {status === "rejected" && <span className="ml-auto chip bg-pink text-[10px]">can be rejected</span>}
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ detail + source
function PhaseDetail({ runId, p, ends, onClose }: { runId: string; p: Phase; ends: (p: Phase) => number; onClose: () => void }) {
  const [src, setSrc] = useState<{ path: string; start: number; code: string } | null>(null);
  const [srcErr, setSrcErr] = useState<string | null>(null);
  useEffect(() => {
    setSrc(null); setSrcErr(null);
    if (!p.code) return;
    api<{ path: string; start: number; code: string }>(`/source?ref=${encodeURIComponent(p.code)}`)
      .then(setSrc).catch((e) => setSrcErr(String(e)));
  }, [p.code]);
  const m = STATUS_MARK[p.status];
  const SKIP = new Set(["said", "events", "files", "config"]);
  const stats = Object.entries(p.stats).filter(([k, v]) => !SKIP.has(k) && (typeof v !== "object" || v === null));
  const cfg = p.stats.config as Record<string, unknown> | undefined;
  const events = (p.stats.events as { t: number; kind: string; text: string }[] | undefined) ?? [];
  const files = (p.stats.files as string[] | undefined) ?? [];

  return (
    <section className="sheet overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b-2 border-dashed border-line px-4 py-2.5">
        <span className={`grid h-6 min-w-6 place-items-center rounded border-[1.5px] border-ink px-1 text-xs font-bold text-[#1f1a3d] ${m.cls}`}>{m.mark}</span>
        <h2 className="font-display text-[15px] font-bold">{p.sub ? `${p.sub} · ` : ""}{p.title}</h2>
        <span className="chip bg-bg">{p.lane}</span>
        <span className="font-mono text-xs text-muted">{dur(ends(p) - p.start)} · at {dur(p.start)}</span>
        <button onClick={onClose} className="ml-auto rounded-full border-[1.5px] border-line px-2.5 py-0.5 text-xs text-muted hover:border-ink hover:text-ink">close ✕</button>
      </div>
      <div className="grid gap-4 p-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">
        <div className="space-y-2 text-sm">
          <p className="text-muted">{p.desc}</p>
          <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
            <span className="chip bg-blue">in: {p.in ?? "—"}</span><span>→</span><span className="chip bg-orange">out: {p.out ?? "—"}</span>
          </div>
          {p.detail && <p className={p.status === "rejected" || p.status === "failed" ? "text-bad" : ""}>{p.detail}</p>}
          {typeof p.stats.said === "string" && <p className="rounded-lg border-2 border-ink bg-bg p-2 text-xs">“{(p.stats.said as string).replace(/[*`#>|]/g, "")}”</p>}
          {stats.length > 0 && (
            <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-xs">
              {stats.map(([k, v]) => <Fragment key={k}><dt className="text-muted">{k.replace(/_/g, " ")}</dt><dd className="tabular-nums">{typeof v === "number" && !Number.isInteger(v) ? v.toFixed(3) : String(v)}</dd></Fragment>)}
            </dl>
          )}
        </div>
        <div className="min-w-0 space-y-3">
          {cfg && (
            <div className="rounded-xl border-2 border-ink p-2.5 text-xs">
              <div className="mb-1 font-mono text-[10px] uppercase tracking-[0.14em] text-muted">agent config</div>
              <dl className="grid grid-cols-[110px_1fr] gap-x-2 gap-y-1">
                {Object.entries(cfg).map(([k, v]) => (
                  <Fragment key={k}>
                    <dt className="text-muted">{k.replace(/_/g, " ")}</dt>
                    <dd className="flex flex-wrap gap-1">{Array.isArray(v) ? v.map((x) => <span key={String(x)} className="rounded-md border-[1.5px] border-line px-1.5 font-mono text-[10px]">{String(x)}</span>) : String(v)}</dd>
                  </Fragment>
                ))}
              </dl>
            </div>
          )}
          {files.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-muted">files</span>
              {files.map((f) => <a key={f} href={`/api/runs/${runId}/tracefile/${f}`} target="_blank" rel="noreferrer" className="rounded-full border-[1.5px] border-ink bg-panel px-2 py-0.5 font-mono text-[11px] hover:bg-yellow hover:text-[#1f1a3d]">{f}</a>)}
            </div>
          )}
          {events.length > 0 && (
            <div className="rounded-xl border-2 border-ink">
              <div className="border-b-2 border-ink px-2.5 py-1 font-mono text-[10px] uppercase tracking-[0.14em] text-muted">events ({events.length})</div>
              <ol className="max-h-[260px] overflow-auto font-mono text-[11px]">
                {[...events].reverse().map((e, i) => (
                  <li key={i} className="flex gap-2 border-b border-dashed border-line px-2.5 py-1">
                    <span className="w-10 shrink-0 text-right tabular-nums text-muted">{dur(e.t)}</span>
                    <span className={`w-20 shrink-0 ${e.kind === "tool" ? "text-blue" : e.kind === "say" ? "text-violet" : e.kind === "error" ? "text-bad" : "text-muted"}`}>{e.kind === "tool" ? "tool_call" : e.kind}</span>
                    <span className="min-w-0 break-words">{e.text.replace(/[*`#>|]/g, "")}</span>
                  </li>
                ))}
              </ol>
            </div>
          )}
          {p.code ? (
            <>
              <div className="mb-1 font-mono text-[11px] text-muted">{p.code}{src ? ` · line ${src.start}` : ""}</div>
              {srcErr ? <div className="text-xs text-bad">couldn&apos;t load source</div> : !src ? <div className="text-xs text-muted">loading…</div> : (
                <pre className="max-h-[360px] overflow-auto rounded-xl border-2 border-ink bg-[#1f1a3d] p-3 font-mono text-[11.5px] leading-relaxed text-[#f4ecda]">
                  {src.code.split("\n").map((l, i) => (
                    <div key={i} className="flex"><span className="mr-3 w-8 shrink-0 select-none text-right text-[#8a83b8]">{src.start + i}</span><span className="whitespace-pre">{l}</span></div>
                  ))}
                </pre>
              )}
            </>
          ) : !cfg && <div className="text-xs text-muted">No code for this step.</div>}
        </div>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ Layer 2 generation: bench / current / candidate
type BR = { name: string; f1: number; seed_only_f1: number; spend: number; labeler_accuracy: number | null; wasted: number; sent: number; labelers: number };

function Generation({ t }: { t: Trace }) {
  const bench = t.meta.bench as { current: BR[]; candidate: BR[] } | null | undefined;
  const dec = t.meta.decision as { keep: boolean; reason: string; reward: number; mean_delta: number; spend_cut: number } | null | undefined;
  const hyp = t.meta.hypothesis as { summary?: string; weakness?: string; change?: string; expected?: string } | null | undefined;
  if (!bench && !hyp) return null;
  const max = Math.max(0.01, ...(bench ? [...bench.current, ...bench.candidate].map((b) => b.f1) : [1]));
  return (
    <section className="sheet overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b-2 border-dashed border-line px-4 py-2.5">
        <span className="h-3.5 w-3.5 rotate-45 rounded-[3px] border-[1.5px] border-ink bg-violet" aria-hidden />
        <h2 className="font-display text-[15px] font-bold">Bench · current · candidate</h2>
        {dec && <span className={`chip ${dec.keep ? "bg-mint" : "bg-bg"}`}>{dec.keep ? "KEEP" : "REVERT"} · reward {dec.reward >= 0 ? "+" : ""}{dec.reward.toFixed(1)}</span>}
        {dec && <span className="text-xs text-muted">{dec.reason}</span>}
      </div>
      <div className="grid gap-4 p-4 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        {bench ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {bench.current.map((c, i) => {
              const n = bench.candidate[i];
              return (
                <div key={c.name} className="sheet-sm bg-panel p-3">
                  <div className="flex items-center gap-2">
                    <span className="grid h-6 w-6 place-items-center rounded-md border-[1.5px] border-ink bg-bg text-xs" title="frozen bench">🔒</span>
                    <span className="font-display font-bold">{c.name}</span>
                    <span className={`ml-auto font-mono text-xs font-semibold ${n.f1 - c.f1 > 0.005 ? "text-good" : n.f1 - c.f1 < -0.005 ? "text-bad" : "text-muted"}`}>{n.f1 - c.f1 >= 0 ? "+" : ""}{((n.f1 - c.f1) * 100).toFixed(1)} pt</span>
                  </div>
                  <div className="mt-3 flex h-28 items-end justify-center gap-6">
                    {[["current", c, "bg-blue"], ["candidate", n, "bg-yellow"]].map(([label, b, ink]) => {
                      const x = b as BR;
                      return (
                        <div key={label as string} className="flex h-full flex-col items-center justify-end gap-1">
                          <span className="font-mono text-[11px] font-semibold tabular-nums">{x.f1.toFixed(3)}</span>
                          <span className={`w-10 rounded-t-md border-2 border-ink ${ink}`} style={{ height: `${(x.f1 / max) * 80}%` }} />
                          <span className="font-mono text-[10px] text-muted">{label as string}</span>
                        </div>
                      );
                    })}
                  </div>
                  <dl className="mt-2 grid grid-cols-3 gap-x-2 font-mono text-[10px]">
                    <dt className="text-muted"></dt><dt className="text-muted">cur</dt><dt className="text-muted">cand</dt>
                    <dt className="text-muted">labeler acc</dt><dd>{c.labeler_accuracy == null ? "—" : `${Math.round(c.labeler_accuracy * 100)}%`}</dd><dd>{n.labeler_accuracy == null ? "—" : `${Math.round(n.labeler_accuracy * 100)}%`}</dd>
                    <dt className="text-muted">wasted</dt><dd>{c.wasted}/{c.sent}</dd><dd>{n.wasted}/{n.sent}</dd>
                    <dt className="text-muted">spend</dt><dd>${c.spend.toFixed(2)}</dd><dd>${n.spend.toFixed(2)}</dd>
                    <dt className="text-muted">seed only</dt><dd>{c.seed_only_f1.toFixed(3)}</dd><dd>{n.seed_only_f1.toFixed(3)}</dd>
                  </dl>
                </div>
              );
            })}
          </div>
        ) : <div className="text-sm text-muted">No bench replay for this generation (refused before replay).</div>}
        <div className="space-y-2 text-sm">
          <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-muted">hypothesis</div>
          {hyp?.summary ? <p className="rounded-xl border-2 border-ink bg-bg p-3">{hyp.summary}</p> : <p className="text-muted">—</p>}
          {hyp?.weakness && <p><b>Weakness:</b> {hyp.weakness}</p>}
          {hyp?.change && <p><b>Change:</b> {hyp.change}</p>}
          {hyp?.expected && <p className="text-muted"><b>Expected:</b> {hyp.expected}</p>}
          <a href={`/api/runs/${t.run_id}/tracefile/candidate.diff`} target="_blank" rel="noreferrer" className="inline-block rounded-full border-[1.5px] border-ink px-2 py-0.5 font-mono text-[11px] hover:bg-yellow hover:text-[#1f1a3d]">candidate.diff ↗</a>
        </div>
      </div>
    </section>
  );
}
