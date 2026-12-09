"use client";

import { Markdown } from "@/components/Markdown";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { AnimatedNumber, Badge, Button, Card, ErrorNote, Stat } from "@/components/ui";
import { AgentsCard } from "@/components/AgentsCard";
import { BarChart, LineChart } from "@/components/charts";
import { LiveFeed } from "@/components/LiveFeed";
import { Pipeline } from "@/components/Pipeline";
import { Toasts } from "@/components/Toasts";
import { teacherRun, useEvents } from "@/lib/useEvents";
import { TeacherSummary } from "@/components/TeacherView";
import { api, post, pct, timeAgo, type Job, type Layer1Run, type Model, type Spec, type State } from "@/lib/api";

export default function Dashboard() {
  const [state, setState] = useState<State | null>(null);
  const [models, setModels] = useState<Model[]>([]);
  const [runs, setRuns] = useState<Layer1Run[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const { events, fresh } = useEvents();

  const load = useCallback(async () => {
    try {
      const [s, m, r, j] = await Promise.all([
        api<State>("/state"), api<Model[]>("/models"), api<Layer1Run[]>("/layer1/runs"), api<Job[]>("/jobs?limit=8"),
      ]);
      setState(s); setModels(m); setRuns(r); setJobs(j); setOffline(false);
    } catch {
      setOffline(true);
    }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [load]);

  useEffect(() => { if (fresh.length) load(); }, [fresh, load]);

  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try { await fn(); await load(); } catch (e) { setError((e as Error).message); }
  };

  if (offline && !state) {
    return <Card ink="pink" title="Backend not reachable">
      <p className="text-sm text-muted">Start the FastAPI server on port 8000 (see the README), then this page refreshes on its own.</p>
    </Card>;
  }
  if (!state) return <p className="text-sm text-muted">Loading…</p>;

  const live = state.live_model;
  const busy = state.jobs_active.length > 0;
  const teach = teacherRun(events);
  const empty = state.counts.labeled + state.counts.review + state.counts.auto + state.counts.unscored === 0;

  return (
    <div className="space-y-5">
      <ErrorNote error={error} />
      {empty && (
        <Card ink="yellow" title="Start here">
          <p className="text-sm text-muted">
            No data yet. <Link href="/upload" className="text-accent underline">Upload a CSV</Link>. To try it quickly,
            upload <code>samples/tickets_seed.csv</code> (labelled) and then <code>samples/tickets_new.csv</code>.
          </p>
        </Card>
      )}

      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 [&>*:first-child]:col-span-2 lg:[&>*:first-child]:col-span-1">
        <Stat ink="yellow" label="Live model" value={live?.version ?? "none"} flashKey={live?.version ?? "none"}
          sub={live ? `${live.source}, ${live.n_labels} labels` : state.readiness.reason ?? ""} />
        <Stat ink="mint" label="Test / vault macro-F1" value={live?.test_f1 != null ? <AnimatedNumber value={live.test_f1 * 100} format={(v) => `${v.toFixed(1)}%`} /> : "—"}
          sub={`vault ${pct(live?.vault_f1)} · on ${live?.scored_on ?? 0} random test rows`} />
        <Stat ink="pink" label="Auto-accept coverage" value={live?.coverage != null ? <AnimatedNumber value={live.coverage * 100} format={(v) => `${Math.round(v)}%`} /> : "—"}
          sub={live?.auto_threshold != null ? `at 95% precision, if threshold ${live.auto_threshold.toFixed(2)}` : "of test rows at 95% precision"} />
        <Stat ink="blue" label="Needs review" value={<AnimatedNumber value={state.counts.review} />}
          sub={`${state.counts.audit} random checks · ${state.counts.auto} auto-accepted`} />
        <Stat ink="violet" label="Human labels" value={<AnimatedNumber value={state.counts.labeled} />}
          sub={`train ${state.labelled_by_split.train} · val ${state.labelled_by_split.val} · test ${state.labelled_by_split.test} · vault ${state.labelled_by_split.vault}`} />
      </div>

      <Pipeline state={state} />

      {teach && <TeacherSummary t={teach} minConf={state.agents.teacher_min_conf} />}

      {state.pending_spec && (
        <Card ink="violet" title={<>New researcher awaiting your approval <Badge tone="warn">{state.pending_spec.spec.version}</Badge></>}>
          <p className="text-sm">
            Claude Code&apos;s wave {state.pending_spec.wave} candidate <b>{state.pending_spec.spec.derived_from}</b> scored a mean
            reward of <b>{state.pending_spec.mean_reward.toFixed(1)}</b> vs the current researcher&apos;s{" "}
            <b>{state.pending_spec.baseline_reward.toFixed(1)}</b>.
          </p>
          {state.pending_spec.reason && <p className="mt-1 text-sm text-muted">&ldquo;{state.pending_spec.reason}&rdquo;</p>}
          <SpecDiff from={state.researcher} to={state.pending_spec.spec} />
          <div className="mt-3 flex gap-2">
            <Button onClick={() => act(() => post("/director/approve"))}>Approve, make it the default</Button>
            <Button variant="secondary" onClick={() => act(() => post("/director/reject"))}>Reject</Button>
          </div>
        </Card>
      )}


      <LiveFeed active={busy} events={events} />

      <div className="grid lg:grid-cols-3 gap-5">
        <div className="flex min-w-0 flex-col gap-5 lg:col-span-2">
        <Card ink="yellow" title="Loop controls"
          right={busy ? <Badge tone="accent">{state.jobs_active.map((j) => `${j.kind} ${j.status}`).join(", ")}</Badge> : <Badge>idle</Badge>}>
          <div className="flex flex-wrap gap-2">
            {!live && (
              <Button onClick={() => act(() => post("/jobs/bootstrap"))} disabled={!state.readiness.bootstrap}
                title={state.readiness.reason ?? ""}>Train first model</Button>
            )}
            <Button variant="secondary" onClick={() => act(() => post("/jobs/improve"))} disabled={!state.readiness.layer1}
              title="Layer 2 wakes by itself when Layer 1 is stuck. This runs it by hand: Claude reads the scorecard and research log, edits the Layer 1 pipeline (one hypothesis), replays it on the frozen bench, and keeps it only if the locked reward says it helped">
              Run Layer 2 now (Claude)
            </Button>
            <Button variant="secondary" onClick={() => act(() => post("/jobs/teacher"))} disabled={!state.readiness.layer1}
              title="Layer 1: Qwen labels the rows the model is least sure about, then plain code trains a challenger and the locked gate decides. Starts by itself after new human labels.">
              Run Layer 1 now (Qwen auto-label)
            </Button>
            <Link href="/review"><Button variant="secondary">Review {state.counts.review} rows</Button></Link>
            {state.has_truth && (
              <Button variant="ghost" onClick={() => act(() => post("/dev/simulate-review", { n: 60 }))}
                title="Demo only: label 60 review rows using the CSV's hidden _true_label column">
                Simulate reviewers (+60 labels)
              </Button>
            )}
          </div>
          {state.readiness.reason && <p className="mt-2 text-xs text-warn">{state.readiness.reason}</p>}
          <dl className="mt-4 grid sm:grid-cols-2 gap-x-6 gap-y-1 text-sm">
            <Row k="Labels to next auto-label run" v={state.labels_until_teach != null ? `${state.labels_until_teach} more` : "manual"} />
            <Row k="Layer 2" v={state.plateau.needs_human ? "stopped, needs you" : state.plateau.stuck ? "Layer 1 stuck" : "asleep, Layer 1 improving"} />
          </dl>
          <p className="mt-3 text-xs text-muted">
            Labels by source:{" "}
            {Object.entries(state.labelled_by_split.by_source ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ") || "none"}.
            Only <b>upload</b> and <b>random</b> labels can be in test/vault. Labels on rows the model was unsure about
            train the model but never grade it.
          </p>
          <Settings key={JSON.stringify(state.settings)} state={state} onSave={(b) => act(() => post("/settings", b))} />
        </Card>

          <Card ink="mint" title="Model versions" className="lg:flex-1">
            <Table head={["Version", "Source", "Labels", "Test F1", "Vault F1", "Coverage", "Model", ""]}>
              {models.map((m) => (
                <tr key={m.version}>
                  <td className="font-display font-bold">{m.version}</td>
                  <td>{m.source}</td>
                  <td className="tabular-nums">{m.n_labels}</td>
                  <td className="tabular-nums">{pct(m.test_f1)}</td>
                  <td className="tabular-nums">{pct(m.vault_f1)}</td>
                  <td className="tabular-nums">{pct(m.coverage, 0)}</td>
                  <td className="max-w-[22rem] font-mono text-[11px] text-muted"><span className="line-clamp-2 break-all" title={`${String(m.config.features)} · ${String(m.config.clf)}`}>{String(m.config.features)} · {String(m.config.clf)}</span></td>
                  <td className="whitespace-nowrap">{m.live ? <Badge tone="good">live</Badge> : null}
                    {m.pr_url && <a href={m.pr_url} target="_blank" rel="noreferrer" className="ml-1 font-mono text-[11px] underline">PR #{m.pr_url.split("/").pop()}</a>}</td>
                </tr>
              ))}
            </Table>
          </Card>
        </div>

        <div className="space-y-5 min-w-0">
          <AgentsCard key={JSON.stringify(state.agents)} state={state} onSave={(b) => act(() => post("/settings", b))} />
        </div>
      </div>


      <div className="grid lg:grid-cols-3 gap-5">
        <Card ink="mint" title="Learning curve: is the model getting better?" className="lg:col-span-2">
          <LineChart label="Test and vault macro-F1 of each model version" height={200}
            labels={[...models].reverse().map((m) => m.version)} format={(v) => `${(v * 100).toFixed(0)}%`}
            series={[
              { name: "test macro-F1", values: [...models].reverse().map((m) => m.test_f1), color: "var(--series-1)" },
              { name: "vault macro-F1", values: [...models].reverse().map((m) => m.vault_f1), color: "var(--series-2)", dashed: true },
            ]} />
          <p className="mt-1 text-[11px] text-muted">Every version is re-scored on today&apos;s random test rows, so points compare like for like.</p>
        </Card>
        <Card ink="pink" title="Reward per Layer 1 run">
          <BarChart label="Reward earned by each Layer 1 run"
            items={[...runs].reverse().map((r, i) => ({ label: `${i + 1}`, value: r.reward, highlight: r.promoted,
              detail: `${r.researcher_version}: F1 ${pct(r.test_macro_f1_before)} → ${pct(r.test_macro_f1_after)}${r.promoted ? `, published ${r.new_version}` : ", kept champion"}` }))}
            format={(v) => v.toFixed(0)} />
          <p className="mt-1 text-[11px] text-muted">★ = a new model was published. This is what Layer 2 tries to raise.</p>
        </Card>
      </div>

      <Card ink="orange" title="Recent jobs">
        <ul className="grid gap-x-6 text-sm sm:grid-cols-2 xl:grid-cols-4 [&>li]:border-b-[1.5px] [&>li]:border-dashed [&>li]:border-line">
          {jobs.length === 0 && <li className="col-span-full !border-0 py-6 text-center text-muted">No jobs yet.</li>}
          {jobs.map((j) => (
            <li key={j.id} className="py-2 flex gap-3 items-start">
              <Badge tone={j.status === "done" ? "good" : j.status === "failed" ? "bad" : "accent"}>{j.status}</Badge>
              <div className="min-w-0">
                <div className="font-display font-bold">{j.kind} <span className="text-xs text-muted font-normal">{timeAgo(j.finished_at ?? j.created_at)}</span></div>
                {j.message && <div className="text-xs text-muted [overflow-wrap:anywhere] line-clamp-3" title={j.message}>{j.message}</div>}
              </div>
            </li>
          ))}
        </ul>
      </Card>

      <Card ink="blue" title="Layer 1 run history">
        <Table head={["When", "Spec", "Labels", "Exps", "Champion → challenger (test F1)", "Coverage", "Win rate", "Reward", "Result"]}>
          {runs.map((r) => (
            <tr key={r.id}>
              <td className="whitespace-nowrap text-xs text-muted">{timeAgo(r.created_at)}</td>
              <td>{r.kind === "teacher" ? <span className="chip bg-yellow" title={r.run_id}>teacher</span> : r.run_id ? <span title={r.run_id}>{r.backend === "claude_code" ? "Claude code" : "Qwen code"}</span> : r.researcher_version}</td>
              <td className="tabular-nums">{r.labels}</td>
              <td className="tabular-nums">{r.experiments}</td>
              <td className="tabular-nums">
                {r.champion_version} {pct(r.test_macro_f1_before)} → {pct(r.test_macro_f1_after)}
                {r.hypothesis && (
                  <details className="mt-1 max-w-xl text-xs group">
                    <summary className="cursor-pointer list-none text-ink [&::-webkit-details-marker]:hidden">
                      <span className="line-clamp-2 group-open:hidden">{r.hypothesis.replace(/[*`#|>]/g, "")}</span>
                      <span className="mt-0.5 inline-block font-mono text-[10px] uppercase tracking-wider text-accent group-open:hidden">read more ▾</span>
                      <span className="hidden font-mono text-[10px] uppercase tracking-wider text-accent group-open:inline-block">show less ▴</span>
                    </summary>
                    <Markdown text={r.hypothesis} className="mt-1 text-ink" />
                  </details>
                )}
                {r.kind === "teacher" && r.run_id && (
                  <div className="mt-1 flex flex-wrap gap-2 text-xs">
                    <Link href={`/runs/${r.run_id}`} className="rounded-full border-[1.5px] border-ink bg-blue px-2 py-0.5 font-mono text-[11px] font-semibold text-[#1f1a3d]">timeline ↗</Link>
                  </div>
                )}
                {r.run_id && r.kind !== "teacher" && (
                  <div className="mt-1 flex flex-wrap gap-2 text-xs">
                    {["train.py", "patch.diff", "notes.md", "console.log"].map((f) => (
                      <a key={f} href={`/api/runs/${r.run_id}/files/${f}`} target="_blank" rel="noreferrer"
                        className="rounded-full border-[1.5px] border-line px-2 py-0.5 font-mono text-[11px] text-muted hover:border-ink hover:text-ink">{f}</a>
                    ))}
                  </div>
                )}
                {r.checks?.some((c) => c.startsWith("FAIL")) && (
                  <div className="mt-1 text-xs text-bad">{r.checks.filter((c) => c.startsWith("FAIL")).join("; ")}</div>
                )}
                {!r.run_id && (
                  <details className="text-xs text-muted">
                    <summary className="cursor-pointer">what it tried</summary>
                    <ul className="mt-1 space-y-0.5 font-mono">{r.tried.map((t, i) => <li key={i}>{t}</li>)}</ul>
                  </details>
                )}
              </td>
              <td className="tabular-nums whitespace-nowrap">
                {r.coverage_before !== undefined ? `${pct(r.coverage_before, 0)} → ${pct(r.coverage_after, 0)}` : "—"}
              </td>
              <td className="tabular-nums">{pct(r.bootstrap_win_rate, 0)}</td>
              <td className={`tabular-nums font-bold ${r.reward >= 0 ? "text-good" : "text-bad"}`}>{r.reward >= 0 ? "+" : ""}{r.reward.toFixed(1)}</td>
              <td>{r.promoted
                ? <Badge tone="good">published {r.new_version}{r.promoted_for ? ` (${r.promoted_for})` : ""}</Badge>
                : <Badge>kept champion</Badge>}</td>
            </tr>
          ))}
          {runs.length === 0 && <tr><td colSpan={9} className="py-6 text-center text-sm text-muted">No Layer 1 runs yet. Run Layer 1 from the loop controls.</td></tr>}
        </Table>
      </Card>

      <Toasts fresh={fresh} />

    </div>
  );
}

function SpecDiff({ from, to }: { from: Spec; to: Spec }) {
  const lines: [string, string, string][] = [];
  for (const k of ["n_experiments", "explore_prob", "mutate_k"] as const)
    if (from[k] !== to[k]) lines.push([k, String(from[k]), String(to[k])]);
  const keys = new Set([...Object.keys(from.param_weights ?? {}), ...Object.keys(to.param_weights ?? {})]);
  for (const k of keys) {
    const a = from.param_weights?.[k] ?? 1, b = to.param_weights?.[k] ?? 1;
    if (a !== b) lines.push([`weight ${k}`, String(a), String(b)]);
  }
  return (
    <div className="space-y-2 text-sm">
      {lines.length === 0 && from.prompt === to.prompt && <p className="text-muted">No field changes.</p>}
      {lines.length > 0 && (
        <ul className="font-mono text-xs space-y-0.5">
          {lines.map(([k, a, b]) => <li key={k}>{k}: <span className="text-bad">{a}</span> → <span className="text-good">{b}</span></li>)}
        </ul>
      )}
      {from.prompt !== to.prompt && (
        <details open>
          <summary className="cursor-pointer text-xs text-muted">new researcher prompt</summary>
          <pre className="mt-1 max-h-60 overflow-y-auto whitespace-pre-wrap rounded-lg border-[1.5px] border-dashed border-line bg-bg p-2 font-mono text-[11px] leading-relaxed">{to.prompt}</pre>
        </details>
      )}
    </div>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return <div className="flex justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="tabular-nums">{v}</dd></div>;
}

function Table({ head, children }: { head: string[]; children: React.ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="tbl">
        <thead><tr>{head.map((h, i) => <th key={h || i}>{h}</th>)}</tr></thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

function Settings({ state, onSave }: { state: State; onSave: (b: Record<string, number>) => void }) {
  const [s, setS] = useState(state.settings);
  const dirty = JSON.stringify(s) !== JSON.stringify(state.settings);
  const suggested = state.live_model?.auto_threshold ?? null;
  const field = (key: keyof typeof s, label: string, step: number, min: number, max: number) => (
    <label className="field-label">
      {label}
      <input type="number" step={step} min={min} max={max} value={s[key]}
        onChange={(e) => setS({ ...s, [key]: Number(e.target.value) })}
        className={`field tabular-nums ${s[key] !== state.settings[key] ? "is-dirty" : ""}`} />
    </label>
  );
  return (
    <div className="mt-4 border-t-2 border-dashed border-line pt-3">
      <div className="mb-2 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Settings</div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {field("threshold", "Review if confidence below", 0.05, 0, 1)}
        {field("audit_rate", "Random-check share (builds test set)", 0.01, 0, 1)}
        {field("auto_teach_every", "Auto-label after N new labels", 5, 0, 10000)}
        {field("plateau_runs", "Stuck after N runs, no promotion", 1, 1, 20)}
        {field("plateau_min_gain", "…or F1 gain below (over N runs)", 0.001, 0, 0.1)}
        {field("l2_max_failures", "Layer 2 failed tries before asking you", 1, 1, 10)}
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button variant="secondary" disabled={!dirty} onClick={() => onSave(s)}>Save settings</Button>
        {dirty && <Button variant="ghost" onClick={() => setS(state.settings)}>Reset</Button>}
        {suggested != null && Math.abs(suggested - state.settings.threshold) > 0.005 && (
          <Button variant="ghost" onClick={() => onSave({ threshold: suggested })}
            title="Lowest confidence cut-off that kept auto-accepted test rows at least 95% correct">
            Use suggested threshold {suggested.toFixed(2)}
          </Button>
        )}
      </div>
    </div>
  );
}

