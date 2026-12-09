"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { DiffBlock } from "@/components/DiffBlock";
import { OldTools } from "@/components/OldTools";
import { useTraces } from "@/components/RunPicker";
import { dur, type TraceSummary } from "@/components/RunTrace";
import { api, post, type PipelineInfo, type ResearchEntry } from "@/lib/api";

const VERDICT: Record<string, string> = { rejected: "bg-pink", kept: "bg-mint", reverted: "bg-bg", duplicate: "bg-orange", invalid: "bg-pink" };
const LANE_DOT: Record<string, string> = { human: "bg-yellow", code: "bg-blue", agent: "bg-pink" };

function usePoll<T>(path: string, ms: number) {
  const [v, setV] = useState<T | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => api<T>(path).then((x) => alive && setV(x)).catch(() => {});
    tick();
    const i = setInterval(tick, ms);
    return () => { alive = false; clearInterval(i); };
  }, [path, ms]);
  return v;
}

export default function RunsPage() {
  const runs = useTraces();
  const log = usePoll<ResearchEntry[]>("/research_log", 5000);
  const pipe = usePoll<PipelineInfo>("/pipeline", 8000);
  const [busy, setBusy] = useState(false);
  const improving = runs?.some((r) => r.kind === "improve" && r.status === "running");

  return (
    <div className="space-y-6">
      {/* the loop in one line */}
      <section className="sheet p-4">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="riso-title font-display text-2xl font-extrabold" data-text="Improve · Teach · Serve">Improve · Teach · Serve</h1>
          <span className="text-sm text-muted">Layer 2 (Claude) improves the Layer 1 pipeline when it gets stuck → Layer 1 (Qwen) labels for the small model → the small model serves you</span>
          <button disabled={busy || improving} onClick={async () => { setBusy(true); try { await post("/jobs/improve"); } finally { setBusy(false); } }}
            className="ml-auto rounded-full border-2 border-[#1f1a3d] bg-violet px-4 py-1.5 text-sm font-bold text-[#1f1a3d] shadow-[3px_3px_0_#1f1a3d] transition-transform hover:-translate-y-0.5 disabled:opacity-50">
            {improving ? "Layer 2 running…" : "Run Layer 2 now"}
          </button>
        </div>
        {pipe && (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
            <span className="font-mono uppercase tracking-[0.14em] text-muted">pipeline history</span>
            {pipe.versions.map((v, i) => (
              <span key={v.version} className="flex items-center gap-2">
                {i > 0 && <span className="text-muted">→</span>}
                <span className={`chip ${v.version === pipe.live.version ? "bg-yellow" : "bg-bg"}`} title={v.meta.summary ?? ""}>
                  {v.version}{v.meta.generation ? ` · gen ${v.meta.generation}` : ""}
                </span>
              </span>
            ))}
            <span className="text-muted">live: {pipe.live.levers.labelers} × {pipe.live.levers.backend === "claude_code" ? `Claude${pipe.live.levers.labeler_model !== "default" ? " " + pipe.live.levers.labeler_model : ""}` : "Qwen"}, {pipe.live.levers.batch} rows, {pipe.live.levers.selection.replace("_", " ")}, train ≥ {pipe.live.levers.min_conf}</span>
          </div>
        )}
      </section>

      {/* research log */}
      <section className="sheet">
        <div className="flex items-center gap-2 border-b-2 border-dashed border-line px-4 py-2.5">
          <span className="h-3.5 w-3.5 rotate-45 rounded-[3px] border-[1.5px] border-ink bg-violet" aria-hidden />
          <h2 className="font-display text-[15px] font-bold">Research log</h2>
          <span className="text-xs text-muted">every Layer 2 generation, kept or reverted; Claude reads it next time, and repeats are refused</span>
        </div>
        <div className="divide-y-2 divide-dashed divide-line">
          {!log ? <div className="p-4 text-sm text-muted">loading…</div>
            : log.length === 0 ? <div className="p-4 text-sm text-muted">No generations yet. Layer 2 wakes by itself when Layer 1 is stuck, or click <b>Run Layer 2 now</b>: Claude reads the scorecard, edits the Layer 1 pipeline (one hypothesis), and the bench decides.</div>
            : log.map((r) => <LogRow key={r.gen} r={r} />)}
        </div>
      </section>

      {/* all runs board */}
      <section>
        <div className="mb-2 flex items-baseline gap-2">
          <h2 className="font-display text-lg font-extrabold">All runs</h2>
          <span className="text-xs text-muted">{runs?.length ?? 0} traced runs · Layer 1 and Layer 2</span>
        </div>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {runs?.map((r) => <RunCard key={r.run_id} r={r} />)}
        </div>
      </section>

      <OldTools />
    </div>
  );
}

function LogRow({ r }: { r: ResearchEntry }) {
  const d = r.verdict_detail;
  return (
    <details className="group px-4 py-3">
      <summary className="flex cursor-pointer list-none flex-wrap items-center gap-3 [&::-webkit-details-marker]:hidden">
        <span className="font-mono text-xs text-muted">gen {r.gen}</span>
        <span className={`chip ${VERDICT[r.verdict] ?? "bg-bg"}`}>{r.verdict}{r.new_version ? ` → ${r.new_version}` : ""}</span>
        <span className="min-w-0 flex-1 text-sm"><span className="line-clamp-2 group-open:line-clamp-none">{r.summary}</span></span>
        {r.bench && (
          <span className="flex gap-1.5 font-mono text-[11px]">
            {r.bench.current.map((c, i) => {
              const n = r.bench!.candidate[i];
              const up = n.f1 - c.f1;
              return <span key={c.name} className={`rounded-md border-[1.5px] border-ink px-1.5 ${up > 0.005 ? "bg-mint" : up < -0.005 ? "bg-pink" : "bg-bg"} text-[#1f1a3d]`}>{c.name} {c.f1.toFixed(3)}→{n.f1.toFixed(3)}</span>;
            })}
          </span>
        )}
        {d && <span className="font-mono text-[11px] text-muted">spend {d.spend_cut > 0 ? "−" : "+"}{Math.abs(d.spend_cut * 100).toFixed(0)}% · reward {d.reward >= 0 ? "+" : ""}{d.reward.toFixed(1)}</span>}
        {r.pr_url && (
          <a href={r.pr_url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}
            className={`rounded-full border-[1.5px] border-ink px-2 py-0.5 font-mono text-[11px] font-semibold text-[#1f1a3d] ${r.merge_state === "waiting" ? "bg-yellow" : r.merge_state === "merged" ? "bg-mint" : "bg-pink"}`}>
            PR #{r.pr_url.split("/").pop()} · {r.merge_state === "waiting" ? "waiting for your merge" : r.merge_state} ↗
          </a>
        )}
        <Link href={`/runs/${r.run_id}`} onClick={(e) => e.stopPropagation()} className="rounded-full border-[1.5px] border-ink bg-blue px-2 py-0.5 font-mono text-[11px] font-semibold text-[#1f1a3d]">timeline ↗</Link>
      </summary>
      <div className="mt-3 grid gap-3 text-sm lg:grid-cols-2">
        <div className="space-y-1.5">
          <p className="text-xs text-muted">{r.reason}</p>
          {r.hypothesis?.weakness && <p><b>Weakness:</b> {r.hypothesis.weakness}</p>}
          {r.hypothesis?.change && <p><b>Change:</b> {r.hypothesis.change}</p>}
          {r.hypothesis?.expected && <p><b>Expected:</b> {r.hypothesis.expected}</p>}
          {r.hypothesis?.not_a_repeat && <p className="text-xs text-muted"><b>Not a repeat:</b> {r.hypothesis.not_a_repeat}</p>}
        </div>
        {r.diff ? <DiffBlock diff={r.diff} /> : <div className="text-xs text-muted">no diff</div>}
      </div>
    </details>
  );
}

function RunCard({ r }: { r: TraceSummary }) {
  const end = Math.max(1, r.totals.seconds, ...r.phases.map((p) => p.end ?? p.start));
  const verdict = r.meta.verdict;
  return (
    <Link href={`/runs/${r.run_id}`} className="sheet block p-3.5 transition-transform hover:-translate-y-0.5">
      <div className="flex items-baseline gap-2">
        <span className="font-display text-[15px] font-bold leading-tight">{r.title}</span>
      </div>
      <div className="mt-0.5 flex items-center gap-2">
        <span className={`chip text-[10px] ${r.kind === "improve" ? "bg-violet" : "bg-yellow"}`}>{r.kind === "improve" ? "layer 2" : "teacher"}</span>
        <span className="font-mono text-[11px] text-muted">{r.run_id}</span>
      </div>
      <div className="mt-3 space-y-1">
        {r.lanes.map((l) => {
          const ps = r.phases.filter((p) => p.lane === l.key);
          return (
            <div key={l.key} className="grid items-center gap-2" style={{ gridTemplateColumns: "74px 1fr" }}>
              <span className="truncate font-mono text-[10px] text-muted">{l.label}</span>
              <span className="relative h-3">
                <span className="absolute inset-x-0 top-1/2 h-px bg-line" />
                {ps.map((p, i) => (
                  <span key={i} title={`${p.sub ? p.sub + " " : ""}${p.title}`}
                    className={`absolute top-0 h-3 rounded-full border border-ink ${p.status === "rejected" || p.status === "failed" ? "bg-pink" : p.status === "skipped" ? "bg-bg" : LANE_DOT[l.kind] ?? "bg-blue"} ${p.status === "running" ? "animate-pulse" : ""}`}
                    style={{ left: `${(p.start / end) * 92}%`, width: `max(12px, ${(((p.end ?? end) - p.start) / end) * 92}%)` }} />
                ))}
              </span>
            </div>
          );
        })}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
        <span className={`chip ${r.status === "running" ? "bg-yellow" : r.status === "succeeded" ? "bg-mint" : "bg-pink"}`}>{r.status}</span>
        {verdict && <span className={`chip ${VERDICT[verdict] ?? "bg-bg"}`}>{verdict}{r.meta.new_version ? ` → ${r.meta.new_version}` : ""}</span>}
        {r.kind === "teacher" && r.meta.promoted !== undefined && r.meta.promoted !== null && (
          <span className={`chip ${r.meta.promoted ? "bg-mint" : "bg-bg"}`}>{r.meta.promoted ? `model ${r.meta.new_version}` : "model kept"}</span>
        )}
        <span className="ml-auto font-mono text-muted">${r.totals.cost_usd.toFixed(2)} · {dur(r.totals.seconds)}</span>
      </div>
    </Link>
  );
}
