"use client";

import { Markdown } from "@/components/Markdown";
import { useEffect, useRef, useState } from "react";
import { Badge, Card } from "@/components/ui";
import type { LiveEvent } from "@/lib/api";

const KIND: Record<string, { label: string; tone: "neutral" | "accent" | "good" | "warn" | "bad" }> = {
  start: { label: "start", tone: "accent" },
  thinking: { label: "asking LLM", tone: "neutral" },
  plan: { label: "plan", tone: "accent" },
  plateau: { label: "plateau", tone: "warn" },
  stuck: { label: "needs you", tone: "bad" },
  merged: { label: "merged", tone: "good" },
  rejected_pr: { label: "PR closed", tone: "bad" },
  experiment: { label: "experiment", tone: "neutral" },
  done: { label: "best", tone: "neutral" },
  gate: { label: "locked gate", tone: "warn" },
  baseline: { label: "baseline", tone: "neutral" },
  claude: { label: "claude code", tone: "accent" },
  say: { label: "says", tone: "accent" },
  tool: { label: "tool", tone: "neutral" },
  tool_result: { label: "result", tone: "neutral" },
  evaluate: { label: "evaluating", tone: "warn" },
  result: { label: "score", tone: "good" },
  claude_done: { label: "claude code", tone: "accent" },
  finish: { label: "decision", tone: "good" },
  approved: { label: "approved", tone: "good" },
  rejected: { label: "rejected", tone: "bad" },
  sandbox: { label: "sandbox", tone: "warn" },
  error: { label: "error", tone: "bad" },
  label: { label: "label", tone: "neutral" },
  progress: { label: "progress", tone: "neutral" },
  canary: { label: "canaries", tone: "good" },
  train: { label: "train", tone: "accent" },
};

const FILTERS = [
  { key: "all", label: "All" },
  { key: "l1", label: "Layer 1 · Qwen labels → train → gate" },
  { key: "l2", label: "Layer 2 · Claude optimizer" },
  { key: "old", label: "Old tools" },
] as const;

type Group = "l1" | "l2" | "old";
/** Which part of today's loop an event belongs to. "teacher" events are the real Layer 1 (Qwen labels, code
 *  trains and gates); "layer1" events and the old director's job are the old tools, kept for history. */
function group(e: LiveEvent): Group {
  if (e.layer === "teacher") return "l1";
  if (e.layer === "layer1" || e.job_kind === "layer2") return "old";
  return "l2";
}
const BADGE: Record<Group, { text: string; cls: string }> = {
  l1: { text: "L1", cls: "bg-yellow" },
  l2: { text: "L2", cls: "bg-violet" },
  old: { text: "old", cls: "bg-bg !text-muted" },
};

export function LiveFeed({ active, events }: { active: boolean; events: LiveEvent[] }) {
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["key"]>("all");
  const [showTools, setShowTools] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  useEffect(() => {
    if (stick.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [events, filter, showTools]);

  const shown = events.filter((e) =>
    (filter === "all" || group(e) === filter) && (showTools || !["tool_result"].includes(e.kind)));

  return (
    <Card ink="pink" className="min-w-0" bodyClassName="flex flex-col" title={<span className="flex items-center gap-2">Live
      {active && <span className="inline-block h-2 w-2 rounded-full bg-good animate-pulse" aria-label="running" />}</span>}
      right={
        <div className="flex flex-wrap items-center gap-1 text-xs">
          {FILTERS.map((f) => (
            <button key={f.key} onClick={() => setFilter(f.key)}
              className={`rounded-full border-2 px-2.5 py-0.5 font-semibold ${filter === f.key ? "bg-yellow border-ink text-[#1f1a3d]" : "border-transparent text-muted hover:text-ink"}`}>
              {f.label}
            </button>
          ))}
          <label className="ml-1 flex cursor-pointer items-center gap-1.5 font-semibold text-muted hover:text-ink">
            <input type="checkbox" className="check" checked={showTools} onChange={(e) => setShowTools(e.target.checked)} /> tool output
          </label>
        </div>
      }>
      <div className="relative min-h-[34rem] lg:flex-1">
      <div ref={box} onScroll={(e) => {
        const el = e.currentTarget;
        stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
      }} className="absolute inset-0 overflow-y-auto overflow-x-hidden rounded-xl border-2 border-dashed border-line bg-bg/70 p-2 font-mono text-xs space-y-1">
        {shown.length === 0 && (
          <div className="grid h-full place-items-center p-6 text-center font-sans text-sm text-muted">
            <div>
              <div className="mx-auto mb-2 grid h-10 w-10 place-items-center rounded-full border-2 border-dashed border-line font-display text-lg" aria-hidden>…</div>
              Nothing yet. Label rows in Review (Layer 1 starts by itself), or use the loop controls.
            </div>
          </div>
        )}
        {shown.map((e) => {
          const k = KIND[e.kind] ?? { label: e.kind, tone: "neutral" as const };
          const delta = e.kind === "experiment" && typeof e.data.delta === "number" ? e.data.delta : null;
          if (e.kind === "say") return (
            <div key={e.id} className="flex gap-2 items-start fade-in py-1">
              <span className="text-muted shrink-0 tabular-nums">{new Date(e.ts).toLocaleTimeString()}</span>
              <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full border-[1.5px] border-ink bg-violet text-[#1f1a3d] text-[10px]" aria-hidden>✦</span>
              <Markdown text={e.text} className="rounded-xl rounded-tl-none border-[1.5px] border-ink bg-panel shadow-[2px_2px_0_var(--ink-violet)] px-2.5 py-1.5 font-sans text-sm leading-relaxed text-ink" />
            </div>
          );
          return (
            <div key={e.id} className="flex gap-2 items-start fade-in">
              <span className="text-muted shrink-0 tabular-nums">{new Date(e.ts).toLocaleTimeString()}</span>
              {(() => { const b = BADGE[group(e)]; return (
                <span className={`shrink-0 grid h-[18px] min-w-6 place-items-center rounded border-[1.5px] border-ink px-0.5 text-[10px] font-semibold text-[#1f1a3d] ${b.cls}`}>{b.text}</span>); })()}
              <span className="shrink-0"><Badge tone={k.tone}>{k.label}</Badge></span>
              <span className="min-w-0 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{e.text}</span>
              {delta !== null && (
                <span className={`ml-auto shrink-0 tabular-nums font-semibold ${delta > 0 ? "text-good" : "text-muted"}`}>
                  {delta > 0 ? "▲" : "▼"} {Math.abs(delta).toFixed(3)}
                </span>
              )}
            </div>
          );
        })}
      </div>
      </div>
    </Card>
  );
}
