"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Badge, Card } from "@/components/ui";
import type { TeacherRun } from "@/lib/useEvents";

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

function secs(from: string, to: string | null, now: number) {
  const s = Math.max(0, Math.round(((to ? new Date(to).getTime() : now) - new Date(from).getTime()) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

const pct = (v: number | null | undefined, d = 0) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);

function Tally({ label, value, ink }: { label: string; value: React.ReactNode; ink: string }) {
  return (
    <div className="sheet-sm overflow-hidden bg-panel">
      <div className={`border-b-2 border-ink px-2 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-[0.14em] text-[#1f1a3d] ${ink}`}>{label}</div>
      <div className="px-2 py-1 font-display text-xl font-extrabold tabular-nums">{value}</div>
    </div>
  );
}

export function TeacherView({ t, minConf, onRunPage = false }: { t: TeacherRun; minConf: number; onRunPage?: boolean }) {
  const now = useNow(t.running);
  const answered = Object.values(t.labels).filter((l) => l.rowId != null);
  const confident = answered.filter((l) => l.category && l.confidence >= minConf).length;
  const abstained = answered.filter((l) => !l.category).length;
  const overruled = answered.filter((l) => {
    const r = t.rows.find((x) => x.id === l.id);
    return l.category && r && l.category !== r.guess;
  }).length;
  const steps = ["labelling", "canary check", "training", "locked gate", "finished"] as const;
  const at = steps.indexOf(t.phase);

  return (
    <Card ink="yellow" title={<span className="flex flex-wrap items-center gap-2">{onRunPage ? "Labels from this run" : "Teacher lane"}
      {!onRunPage && <span className="font-mono text-xs text-muted">{t.runId}</span>}
      {t.running ? <Badge tone="accent">{t.phase} · {secs(t.startedAt, null, now)}</Badge>
        : <Badge>finished · {secs(t.startedAt, t.finishedAt, now)}</Badge>}</span>}
      right={<span className="flex items-center gap-2 text-xs text-muted">{t.teacher} labels what the model is unsure about
        {!onRunPage && <Link href={`/runs/${t.runId}`} className="rounded-full border-[1.5px] border-ink bg-blue px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[#1f1a3d] hover:-translate-y-0.5">timeline ↗</Link>}</span>}>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        <Tally label="rows sent" value={t.rows.length} ink="bg-yellow" />
        <Tally label="answered" value={`${answered.length}`} ink="bg-blue" />
        <Tally label={`confident ≥ ${minConf}`} value={confident} ink="bg-mint" />
        <Tally label="abstained" value={abstained} ink="bg-orange" />
        <Tally label="overruled model" value={overruled} ink="bg-pink" />
        <Tally label="canaries agree" value={t.canary ? `${t.canary.right}/${t.canary.answered}` : `?/${t.nCanaries}`} ink="bg-violet" />
      </div>

      {t.lastSay && t.running && (
        <p key={t.lastSay} className="fade-in mt-3 rounded-xl rounded-tl-none border-[1.5px] border-ink bg-panel px-3 py-1.5 text-xs shadow-[2px_2px_0_var(--ink-yellow)] line-clamp-2">
          “{t.lastSay.replace(/[*`#|>]/g, "")}”
        </p>
      )}

      <div className="mt-3 grid max-h-[26rem] gap-2 overflow-y-auto pr-1 sm:grid-cols-2 xl:grid-cols-4" role="list" aria-label="Rows the teacher labels">
        {t.rows.map((r) => {
          const l = t.labels[r.id];
          const state = !l ? "pending" : !l.category ? "abstain" : l.confidence >= minConf ? "confident" : "low";
          const flip = l?.category && l.category !== r.guess;
          return (
            <div key={r.id} role="listitem" title={l?.reason || r.text}
              className={`rounded-lg border-[1.5px] p-2 text-xs transition-colors duration-500
                ${state === "pending" ? "border-dashed border-line" : state === "confident" ? "border-ink bg-panel shadow-[2px_2px_0_var(--ink-yellow)]" : "border-line bg-panel"}`}>
              <p className="line-clamp-2 text-ink">{r.text}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-1">
                <span className="font-mono text-[10px] text-muted">model</span>
                <span className="rounded border border-line px-1 font-mono text-[10px] text-muted">{r.guess ?? "—"} {pct(r.guessConf)}</span>
                <span aria-hidden className="text-muted">→</span>
                {state === "pending" ? (
                  <span className={`font-mono text-[10px] text-muted ${t.running ? "animate-pulse" : ""}`}>{t.running ? "thinking…" : "no answer"}</span>
                ) : state === "abstain" ? (
                  <span className="chip bg-bg !text-muted">abstained</span>
                ) : (
                  <span className={`chip fade-in ${state === "confident" ? "bg-yellow" : "bg-bg !text-ink"}`}>
                    {l!.category} {pct(l!.confidence)}
                  </span>
                )}
                {flip && <span className="chip bg-pink" title="The teacher disagrees with the model">≠ model</span>}
              </div>
              {l?.reason && <p className="mt-1 text-[11px] leading-snug text-muted line-clamp-2">{l.reason}</p>}
            </div>
          );
        })}
      </div>

      <div className="mt-4 grid gap-2 sm:grid-cols-5">
        {[
          { t: "teacher labels", s: `${answered.length}/${t.rows.length} answered` },
          { t: "hidden canaries", s: t.canary ? `${t.canary.right}/${t.canary.answered} agree · ${pct(t.canary.accuracy)}` : `${t.nCanaries} human-labelled val rows` },
          { t: "train challenger", s: t.train ? `+${t.train.extra} teacher rows (train only)` : "human labels + confident teacher labels" },
          { t: "locked test gate", s: t.gate ? `test ${t.gate.before?.toFixed(3) ?? "—"} → ${t.gate.after?.toFixed(3) ?? "—"}` : "human test + vault only" },
        ].map((st, i) => (
          <div key={st.t} style={{ ["--glow" as string]: "var(--ink-yellow)" }}
            className={`sheet-sm p-2 text-xs transition-all duration-500
              ${i === Math.min(at, 3) && t.running ? "node-active bg-panel" : i < at || !t.running ? "bg-yellow text-[#1f1a3d]" : "bg-panel opacity-70"}`}>
            <div className="font-mono text-[9px] uppercase tracking-[0.16em] opacity-70">0{i + 1}</div>
            <div className="font-display font-bold">{st.t}</div><div className="tabular-nums opacity-80">{st.s}</div>
          </div>
        ))}
        <div className={`sheet-sm p-2 text-xs ${t.gate ? (t.gate.promoted ? "bg-mint text-[#1f1a3d]" : "bg-panel") : "bg-panel border-dashed"}`}>
          <div className="font-mono text-[9px] uppercase tracking-[0.16em] opacity-70">05</div>
          <div className="font-display font-bold">{t.gate ? (t.gate.promoted ? `published ${t.newVersion ?? ""} ✓` : "champion kept") : "result"}</div>
          <div className="opacity-80">{t.gate ? (t.gate.checks[0] ?? `coverage ${pct(t.gate.covBefore)} → ${pct(t.gate.covAfter)}`) : "waiting"}</div>
        </div>
      </div>

      {t.gate?.effect != null && (
        <p className="mt-3 text-xs">
          <span className={`chip mr-2 ${t.gate.effect > 0 ? "bg-mint" : t.gate.effect < 0 ? "bg-pink" : "bg-bg !text-ink"}`}>
            teacher effect {t.gate.effect > 0 ? "+" : ""}{t.gate.effect.toFixed(3)}
          </span>
          the same model config scores {t.gate.withoutTeacher?.toFixed(3)} on test without the teacher&apos;s labels and{" "}
          {t.gate.after?.toFixed(3)} with them. The gate compares against the live model ({t.gate.before?.toFixed(3)}).
        </p>
      )}
      {t.canary && t.canary.misses.length > 0 && (
        <p className="mt-2 text-[11px] text-muted">
          Canary misses: {t.canary.misses.map((m, i) => <span key={i} className="mr-2">teacher <b className="text-ink">{m.teacher}</b> vs human <b className="text-ink">{m.human}</b></span>)}
        </p>
      )}
      <p className="mt-2 text-[11px] text-muted">
        Teacher labels only ever join <b>training</b>. The gate scores on human-labelled test and vault rows, and the canaries are
        human-labelled rows the teacher didn&apos;t know were checks. On the Review page its labels show as suggestions; a human label always wins.
      </p>
    </Card>
  );
}


/** One line on the dashboard: the latest Layer 1 run, with a link to its page (timeline + label cards). */
export function TeacherSummary({ t, minConf }: { t: TeacherRun; minConf: number }) {
  const now = useNow(t.running);
  const answered = Object.values(t.labels).filter((l) => l.rowId != null);
  const confident = answered.filter((l) => l.category && l.confidence >= minConf).length;
  return (
    <div className="sheet flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 text-sm">
      <span className="flex items-center gap-2 font-display font-bold">
        <span className="h-2.5 w-2.5 rounded-full border border-ink bg-yellow" aria-hidden />Latest Layer 1 run
      </span>
      <span className="font-mono text-xs text-muted">{t.runId}</span>
      {t.running ? <Badge tone="accent">{t.phase} · {secs(t.startedAt, null, now)}</Badge>
        : <Badge>finished · {secs(t.startedAt, t.finishedAt, now)}</Badge>}
      <span className="tabular-nums text-muted">
        {t.teacher} · {answered.length}/{t.rows.length} labelled · {confident} confident
        {t.canary && ` · canaries ${t.canary.right}/${t.canary.answered}`}
        {t.gate && ` · F1 ${t.gate.before?.toFixed(3) ?? "—"} → ${t.gate.after?.toFixed(3) ?? "—"}`}
      </span>
      {t.gate && (t.gate.promoted
        ? <span className="chip bg-mint">published {t.newVersion ?? ""}</span>
        : <span className="chip bg-bg !text-ink">champion kept</span>)}
      <Link href={`/runs/${t.runId}`} className="ml-auto rounded-full border-[1.5px] border-ink bg-blue px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[#1f1a3d] hover:-translate-y-0.5">
        labels & timeline ↗
      </Link>
    </div>
  );
}
