"use client";

import { Markdown } from "@/components/Markdown";
import { Badge, Card } from "@/components/ui";
import { BarChart, LineChart } from "@/components/charts";
import type { Layer1Progress, WaveProgress } from "@/lib/useEvents";

export function ResearcherRun({ l1 }: { l1: Layer1Progress | null }) {
  if (!l1) return (
    <Card ink="blue" title="Layer 1 · researcher run">
      <p className="rounded-xl border-2 border-dashed border-line bg-bg/60 py-8 text-center text-sm text-muted">Run Layer 1 to watch Qwen try model configs here.</p>
    </Card>
  );
  const n = Math.max(l1.budget, l1.points.length);
  const labels = Array.from({ length: n }, (_, i) => `#${i + 1}`);
  const val = labels.map((_, i) => l1.points[i]?.val ?? null);
  const best = labels.map((_, i) => l1.points[i]?.best ?? null);
  const last = l1.points[l1.points.length - 1];
  return (
    <Card ink="blue" title={<span className="flex items-center gap-2">Layer 1 · researcher run
      {l1.running ? <Badge tone="accent">running {l1.done}/{l1.budget}</Badge> : <Badge>last run</Badge>}</span>}>
      <LineChart label="Validation macro-F1 of each experiment, with the best so far and the champion"
        labels={labels} format={(v) => v.toFixed(3)} height={170}
        series={[
          { name: "experiment (val F1)", values: val, color: "var(--series-1)", dotsOnly: true },
          { name: "best so far", values: best, color: "var(--series-2)" },
        ]}
        refLine={l1.championVal != null ? { value: l1.championVal, name: "live model" } : undefined} />
      {l1.running && l1.done === 0 && <p className="mt-2 text-xs text-accent animate-pulse">Qwen is reading the run history and proposing configs…</p>}
      {l1.plan && <p className="mt-2 text-xs"><span className="text-muted">Qwen&apos;s plan:</span> {l1.plan}</p>}
      {last && <p key={last.i} className="mt-1 font-mono text-xs text-muted fade-in break-words">#{last.i}: {last.text}</p>}
    </Card>
  );
}

export function DirectorRun({ wave }: { wave: WaveProgress | null }) {
  if (!wave) return (
    <Card ink="violet" title="Layer 2 · director wave">
      <p className="rounded-xl border-2 border-dashed border-line bg-bg/60 py-8 text-center text-sm text-muted">Run Layer 2 to watch Claude Code test researcher ideas here.</p>
    </Card>
  );
  const items = wave.candidates.map((c) => ({
    label: c.version.split(".").slice(-1)[0], value: c.reward, detail: c.hypothesis,
    highlight: c.reward !== null && wave.baseline !== null && c.reward >= wave.baseline + 2,
  }));
  return (
    <Card ink="violet" title={<span className="flex items-center gap-2">Layer 2 · director {wave.wave}
      {wave.running ? <Badge tone="accent">running</Badge> : <Badge>last wave</Badge>}</span>}>
      <p className="mb-2 text-xs"><span className="mr-1 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">now</span>{wave.phase}</p>
      <BarChart label="Mean reward of each candidate researcher spec, against the baseline"
        items={items} format={(v) => v.toFixed(1)} height={150}
        refLine={wave.baseline !== null && !Number.isNaN(wave.baseline) ? { value: wave.baseline, name: `baseline (current spec) ${wave.baseline.toFixed(1)}` } : undefined} />
      <p className="mt-1 text-[11px] text-muted">A candidate must beat the baseline by 2.0 (★) to be proposed. Hover a bar for its hypothesis.</p>
      {wave.lastSay && (
        <div key={wave.lastSay} className="mt-2 flex gap-2 fade-in">
          <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full border-[1.5px] border-ink bg-violet text-[#1f1a3d] text-xs" aria-hidden>✦</span>
          <div tabIndex={0} role="region" aria-label="Director's latest message" className="min-w-0 flex-1 max-h-72 overflow-y-auto rounded-xl rounded-tl-none border-[1.5px] border-ink bg-panel shadow-[3px_3px_0_var(--ink-violet)] px-3 py-2 text-sm leading-relaxed">
            <Markdown text={wave.lastSay} />
          </div>
        </div>
      )}
    </Card>
  );
}
