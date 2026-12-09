"use client";

import { useEffect, useRef, useState } from "react";
import { api, type LiveEvent } from "@/lib/api";

/** Polls /api/events. `fresh` holds only events that arrived after the first load (for toasts). */
export function useEvents(intervalMs = 1500, keep = 2000) {
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const [fresh, setFresh] = useState<LiveEvent[]>([]);
  const last = useRef(0);
  const loaded = useRef(false);

  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const got = await api<LiveEvent[]>(`/events?after=${last.current}&limit=${loaded.current ? 300 : 1500}`);
        if (stop) return;
        const novel = got.filter((e) => e.id > last.current);  // overlapping polls must not add an event twice
        if (novel.length) {
          last.current = novel[novel.length - 1].id;
          setEvents((prev) => [...prev, ...novel.filter((e) => !prev.length || e.id > prev[prev.length - 1].id)].slice(-keep));
          if (loaded.current) setFresh(novel);
        }
        loaded.current = true;
      } catch {}
    };
    tick();
    const t = setInterval(tick, intervalMs);
    return () => { stop = true; clearInterval(t); };
  }, [intervalMs, keep]);

  return { events, fresh };
}

export type Layer1Progress = {
  running: boolean; done: number; budget: number; championVal: number | null;
  points: { i: number; val: number; best: number; text: string }[]; plan: string | null;
};

/** The latest Layer 1 run, rebuilt from its events (works during a Layer 2 evaluation too). */
export function layer1Progress(events: LiveEvent[]): Layer1Progress | null {
  let s = -1;
  for (let i = events.length - 1; i >= 0; i--) if (events[i].layer === "layer1" && events[i].kind === "start") { s = i; break; }
  if (s < 0) return null;
  const start = events[s];
  const championVal = typeof start.data.val === "number" ? start.data.val : null;
  let best = championVal ?? 0, running = true, plan: string | null = null;
  const points: Layer1Progress["points"] = [];
  for (const e of events.slice(s + 1)) {
    if (e.layer !== "layer1") continue;
    if (e.kind === "start") break;
    if (e.kind === "experiment" && typeof e.data.val === "number") {
      best = Math.max(best, e.data.val);
      points.push({ i: points.length + 1, val: e.data.val, best, text: e.text });
    }
    if (e.kind === "plan") plan = e.text;
    if (e.kind === "done" || e.kind === "gate") running = false;
  }
  const budget = typeof start.data.budget === "number" ? start.data.budget : Math.max(points.length, 6);
  return { running, done: points.length, budget, championVal, points, plan };
}

export type WaveProgress = {
  running: boolean; wave: string; phase: string; baseline: number | null; maxEvals: number | null;
  candidates: { version: string; hypothesis: string; reward: number | null }[]; lastSay: string | null;
};

/** The latest Layer 2 wave, rebuilt from its events. */
export function waveProgress(events: LiveEvent[], maxEvals: number): WaveProgress | null {
  let s = -1;
  for (let i = events.length - 1; i >= 0; i--) if (events[i].layer === "layer2" && events[i].kind === "start") { s = i; break; }
  if (s < 0) return null;
  const w: WaveProgress = { running: true, wave: events[s].text.split(":")[0], phase: "scoring the current researcher (baseline)",
    baseline: null, maxEvals, candidates: [], lastSay: null };
  for (const e of events.slice(s + 1)) {
    if (e.layer !== "layer2") continue;
    switch (e.kind) {
      case "baseline": w.baseline = Number(e.text.match(/mean reward (-?[\d.]+)/)?.[1] ?? NaN); w.phase = "Claude Code is starting"; break;
      case "say": w.lastSay = e.text; if (w.running) w.phase = "Claude Code is thinking"; break;
      case "tool": if (w.running && !w.phase.startsWith("evaluating")) w.phase = "Claude Code is working"; break;
      case "evaluate": {
        const version = e.text.match(/evaluating (\S+?):/)?.[1] ?? "?";
        w.candidates.push({ version, hypothesis: e.text.replace(/^evaluating \S+?:\s*/, ""), reward: null });
        w.phase = `evaluating ${version}: Qwen runs Layer 1 with this spec`; break;
      }
      case "result": {
        const version = e.text.split(":")[0];
        const c = w.candidates.find((x) => x.version === version);
        if (c) c.reward = Number(e.text.match(/mean reward (-?[\d.]+)/)?.[1] ?? NaN);
        w.phase = "Claude Code is comparing results"; break;
      }
      case "finish": w.phase = e.text; w.running = false; break;
      case "error": w.phase = e.text; break;
      case "claude_done": if (w.running) w.phase = e.text; w.running = false; break;
    }
  }
  return w;
}

// ---------------------------------------------------------------- fan-out researcher wave (Layer 1)
export type LaneStage = "starting" | "reading" | "writing code" | "in sandbox" | "fixing an error" | "scored" | "finished";

export type Lane = {
  lane: number; runId: string; direction: string | null; stage: LaneStage; startedAt: string | null;
  finishedAt: string | null; runs: number; fixes: number; vals: number[]; lastSay: string | null;
  lastTool: string | null; logTail: string | null; hypothesis: string | null; claimedVal: number | null;
  valHost: number | null; winner: boolean; tools: number;
};

export type FanoutWave = {
  waveId: string; planner: string; running: boolean; championVal: number | null; budget: number;
  lanes: Lane[]; phase: "planning" | "researching" | "host check" | "test gate" | "finished";
  gate: { promoted: boolean; before: number | null; after: number | null; checks: string[] } | null;
  startedAt: string;
};

const num = (v: unknown) => (typeof v === "number" ? v : null);

/** The latest Layer 1 fan-out wave, rebuilt from lane-tagged events. */
export function fanoutWave(events: LiveEvent[]): FanoutWave | null {
  let s = -1;
  for (let i = events.length - 1; i >= 0; i--)
    if (events[i].layer === "layer1" && events[i].kind === "wave_start") { s = i; break; }
  if (s < 0) return null;
  // a newer plain "start" without a wave_start means a newer non-wave run: show nothing stale while planning
  let startIdx = s;
  for (let i = s - 1; i >= 0; i--) if (events[i].layer === "layer1" && events[i].kind === "start") { startIdx = i; break; }
  const ws = events[s];
  const lanesIn = (ws.data.lanes as { lane: number; run_id: string; direction: string | null }[]) ?? [];
  const w: FanoutWave = {
    waveId: String(ws.data.wave_id ?? ""), planner: String(ws.data.planner ?? ""), running: true,
    championVal: num(ws.data.champion_val), budget: num(ws.data.budget) ?? 0, phase: "researching", gate: null,
    startedAt: events[startIdx].ts,
    lanes: lanesIn.map((l) => ({ lane: l.lane, runId: l.run_id, direction: l.direction, stage: "starting",
      startedAt: null, finishedAt: null, runs: 0, fixes: 0, vals: [], lastSay: null, lastTool: null, logTail: null,
      hypothesis: null, claimedVal: null, valHost: null, winner: false, tools: 0 })),
  };
  for (const e of events.slice(s + 1)) {
    if (e.layer !== "layer1") continue;
    if (e.kind === "start" || e.kind === "wave_start") break;
    const L = typeof e.data.lane === "number" ? w.lanes[e.data.lane] : undefined;
    if (L) {
      switch (e.kind) {
        case "lane_start": L.startedAt = e.ts; L.stage = "reading"; break;
        case "say": L.lastSay = e.text; break;
        case "tool": {
          L.tools++; L.lastTool = e.text;
          if (/Write|Edit/.test(e.text) && L.stage !== "in sandbox") L.stage = L.runs > 0 && L.stage === "fixing an error" ? "fixing an error" : "writing code";
          break;
        }
        case "thinking": L.stage = L.stage === "fixing an error" ? L.stage : "writing code"; L.lastSay = e.text; break;
        case "plan": L.hypothesis = e.text; break;
        case "sandbox": L.stage = "in sandbox"; L.runs = num(e.data.run) ?? L.runs + 1; break;
        case "experiment": {
          const v = num(e.data.val); if (v != null) L.vals.push(v);
          L.stage = "scored"; L.logTail = (e.data.log_tail as string) ?? L.logTail; break;
        }
        case "error":
          if (e.data.sandbox_failed) { L.fixes++; L.stage = "fixing an error"; L.logTail = (e.data.log_tail as string) ?? L.logTail; }
          else L.lastSay = e.text;
          break;
        case "lane_done":
          L.stage = "finished"; L.finishedAt = e.ts; L.claimedVal = num(e.data.claimed_val);
          L.hypothesis = (e.data.hypothesis as string) || L.hypothesis; break;
        case "lane_val": L.valHost = num(e.data.val_host); w.phase = "host check"; break;
        case "winner": L.winner = true; w.phase = "test gate"; break;
      }
    }
    if (e.kind === "lane_val") w.phase = "host check";
    if (e.kind === "gate") {
      w.gate = { promoted: Boolean(e.data.promoted), before: num(e.data.test_macro_f1_before),
        after: num(e.data.test_macro_f1_after), checks: ((e.data.checks as string[]) ?? []).filter((c) => c.startsWith("FAIL")) };
      w.phase = "finished"; w.running = false;
    }
  }
  return w;
}

// ---------------------------------------------------------------- teacher lane
export type TeacherLabel = { id: string; rowId: number | null; category: string | null; confidence: number; reason: string };
export type TeacherRow = { id: string; rowId: number; text: string; guess: string | null; guessConf: number };

export type TeacherRun = {
  runId: string; teacher: string; running: boolean; startedAt: string; finishedAt: string | null;
  phase: "labelling" | "canary check" | "training" | "locked gate" | "finished";
  rows: TeacherRow[]; labels: Record<string, TeacherLabel>; nCanaries: number;
  progress: { done: number; total: number } | null; lastSay: string | null;
  canary: { right: number; answered: number; total: number; accuracy: number | null;
            misses: { teacher: string; human: string }[] } | null;
  train: { extra: number; confident: number; abstained: number; answered: number } | null;
  gate: { promoted: boolean; before: number | null; after: number | null; covBefore: number | null;
          covAfter: number | null; checks: string[]; withoutTeacher: number | null; effect: number | null } | null;
  newVersion: string | null;
};

/** The latest teacher run, rebuilt from its events. */
export function teacherRun(events: LiveEvent[], runId?: string): TeacherRun | null {
  let s = -1;
  for (let i = events.length - 1; i >= 0; i--)
    if (events[i].layer === "teacher" && events[i].kind === "start" && (!runId || events[i].data.run_id === runId)) { s = i; break; }
  if (s < 0) return null;
  const st = events[s];
  const rows = ((st.data.rows as { id: string; row_id: number; text: string; guess: string | null; guess_conf: number }[]) ?? [])
    .map((r) => ({ id: r.id, rowId: r.row_id, text: r.text, guess: r.guess, guessConf: r.guess_conf }));
  const t: TeacherRun = {
    runId: String(st.data.run_id ?? ""), teacher: String(st.data.teacher ?? ""), running: true, startedAt: st.ts,
    finishedAt: null, phase: "labelling", rows, labels: {}, nCanaries: num(st.data.n_canaries) ?? 0, progress: null,
    lastSay: null, canary: null, train: null, gate: null, newVersion: null,
  };
  for (const e of events.slice(s + 1)) {
    if (e.layer !== "teacher") continue;
    if (e.kind === "start") break;
    const d = e.data;
    switch (e.kind) {
      case "say": t.lastSay = e.text; break;
      case "label": {
        const id = String(d.id);
        t.labels[id] = { id, rowId: num(d.row_id), category: (d.category as string) ?? null,
          confidence: num(d.confidence) ?? 0, reason: String(d.reason ?? "") };
        break;
      }
      case "progress": t.progress = { done: num(d.done) ?? 0, total: num(d.total) ?? 0 }; break;
      case "canary":
        t.phase = "canary check";
        t.canary = { right: num(d.right) ?? 0, answered: num(d.answered) ?? 0, total: num(d.total) ?? 0,
          accuracy: num(d.accuracy), misses: (d.misses as { teacher: string; human: string }[]) ?? [] };
        break;
      case "train":
        t.phase = "training";
        t.train = { extra: num(d.extra) ?? 0, confident: num(d.confident) ?? 0, abstained: num(d.abstained) ?? 0,
          answered: num(d.answered) ?? 0 };
        break;
      case "gate":
        t.phase = "locked gate";
        t.gate = { promoted: Boolean(d.promoted), before: num(d.test_macro_f1_before), after: num(d.test_macro_f1_after),
          covBefore: num(d.coverage_before), covAfter: num(d.coverage_after),
          checks: ((d.checks as string[]) ?? []).filter((c) => c.startsWith("FAIL")),
          withoutTeacher: num(d.same_config_without_teacher), effect: num(d.teacher_effect) };
        break;
      case "done": t.phase = "finished"; t.running = false; t.finishedAt = e.ts; t.newVersion = (d.new_version as string) ?? null; break;
      case "error": if (/no unsure rows/.test(e.text)) { t.running = false; t.phase = "finished"; } t.lastSay = e.text; break;
    }
  }
  return t;
}
