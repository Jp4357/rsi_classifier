"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { TraceSummary } from "@/components/RunTrace";

export function useTraces() {
  const [list, setList] = useState<TraceSummary[] | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => api<TraceSummary[]>("/traces").then((l) => alive && setList(l)).catch(() => alive && setList([]));
    tick();
    const i = setInterval(tick, 5000);
    return () => { alive = false; clearInterval(i); };
  }, []);
  return list;
}

export function RunPicker({ current }: { current: string }) {
  const list = useTraces();
  const router = useRouter();
  if (!list || list.length < 2) return null;
  return (
    <select className="field ml-auto !w-auto max-w-xs py-1 text-xs" value={current} onChange={(e) => router.push(`/runs/${e.target.value}`)}>
      {list.map((r) => <option key={r.run_id} value={r.run_id}>{r.run_id} · {r.status}</option>)}
    </select>
  );
}

