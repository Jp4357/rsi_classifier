"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type PipelineInfo } from "@/lib/api";

export function PipelineLevers() {
  const [p, setP] = useState<PipelineInfo | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => api<PipelineInfo>("/pipeline").then((x) => alive && setP(x)).catch(() => {});
    tick();
    const i = setInterval(tick, 8000);
    return () => { alive = false; clearInterval(i); };
  }, []);
  if (!p) return <div className="mt-2 text-xs text-muted">loading pipeline…</div>;
  const lv = p.live.levers;
  const rows: [string, string][] = [
    ["who", lv.backend === "claude_code" ? `Claude${lv.labeler_model !== "default" ? ` · ${lv.labeler_model}` : ""}` : lv.backend === "jev" ? `TypeSafe Jev (backup: ${lv.labeler_model})` : `Qwen · ${lv.labeler_model}`],
    ["rows / run", `${lv.batch}`], ["labelers", `${lv.labelers}`], ["selection", lv.selection.replace("_", " ")],
    ["evidence", `${lv.evidence_k} similar`], ["examples", `${lv.examples_per_class}/class`],
    ["train if ≥", `${lv.min_conf}`], ["canaries", `${lv.canaries}`],
  ];
  return (
    <div className="mt-2 space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="chip bg-yellow">pipeline {p.live.version}</span>
        {p.live.meta?.summary ? <span className="line-clamp-1 text-muted" title={String(p.live.meta.summary)}>{String(p.live.meta.summary)}</span> : null}
        <Link href="/runs" className="ml-auto font-mono text-[11px] text-accent hover:underline">research log ↗</Link>
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[11px]">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-2 border-b border-dashed border-line py-0.5">
            <dt className="text-muted">{k}</dt><dd className="font-semibold">{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
