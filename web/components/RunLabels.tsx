"use client";

import { useEffect, useState } from "react";
import { TeacherView } from "@/components/TeacherView";
import { api, type LiveEvent } from "@/lib/api";
import { teacherRun } from "@/lib/useEvents";

/** The label cards of one Layer 1 run, on that run's page. Polls while the run is still going. */
export function RunLabels({ runId }: { runId: string }) {
  const [events, setEvents] = useState<LiveEvent[] | null>(null);
  const [minConf, setMinConf] = useState(0.8);

  useEffect(() => {
    api<{ meta?: { levers?: { min_conf?: number } } }>(`/runs/${runId}/trace`)
      .then((t) => t.meta?.levers?.min_conf != null && setMinConf(t.meta.levers.min_conf)).catch(() => {});
  }, [runId]);

  const t = events ? teacherRun(events, runId) : null;
  const running = t?.running ?? true;
  useEffect(() => {
    let alive = true;
    const tick = () => api<{ events: LiveEvent[] }>(`/runs/${runId}/labels`).then((r) => alive && setEvents(r.events)).catch(() => {});
    tick();
    if (!running) return () => { alive = false; };
    const i = setInterval(tick, 2000);
    return () => { alive = false; clearInterval(i); };
  }, [runId, running]);

  if (!t) return null;
  return <TeacherView t={t} minConf={minConf} onRunPage />;
}
