"use client";

import { PipelineLevers } from "@/components/PipelineLevers";
import { useState } from "react";
import { Badge, Button, Card } from "@/components/ui";
import type { Agents, State } from "@/lib/api";

export function AgentsCard({ state, onSave }: { state: State; onSave: (b: Partial<Agents>) => void }) {
  const [a, setA] = useState<Agents>(state.agents);
  const dirty = JSON.stringify(a) !== JSON.stringify(state.agents);
  const models = state.ollama.models.filter((m) => !m.includes("embed"));
  const code = a.layer1_backend === "claude_code" || a.layer1_backend === "ollama_code";
  const sb = state.sandbox ?? { docker: false, engine: false, image: false };
  const select = "field";

  return (
    <Card ink="orange" title="Agents">
      <div className="space-y-3 text-sm">
        <div>
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 font-display font-bold"><span className="h-2.5 w-2.5 rounded-full border border-ink bg-blue" aria-hidden />Old config search · manual only</span>
            {code
              ? (sb.engine && sb.image ? <Badge tone="good">sandbox ready</Badge>
                : <Badge tone="bad">{sb.engine ? "sandbox image missing" : "Docker not running"}</Badge>)
              : a.layer1_backend === "ollama" && (state.ollama.ok ? <Badge tone="good">Ollama running</Badge> : <Badge tone="bad">Ollama not reachable</Badge>)}
          </div>
          <select className={`${select} mt-1`} value={a.layer1_backend}
            onChange={(e) => setA({ ...a, layer1_backend: e.target.value as Agents["layer1_backend"] })}>
            <option value="claude_code">Claude Code writes training code (sandbox)</option>
            <option value="ollama_code">Qwen writes training code (sandbox)</option>
            <option value="ollama">Qwen picks model settings</option>
            <option value="offline">Offline search (no LLM)</option>
          </select>
          {(a.layer1_backend === "ollama" || a.layer1_backend === "ollama_code") && (
            <select className={`${select} mt-2`} value={a.ollama_model}
              onChange={(e) => setA({ ...a, ollama_model: e.target.value })}>
              {[...new Set([a.ollama_model, ...models])].map((m) => <option key={m}>{m}</option>)}
            </select>
          )}
          {code && (
            <div className="mt-2 grid grid-cols-3 gap-2">
              <label className="field-label">Researchers per wave
                <input type="number" min={1} max={4} value={a.code_parallel} className={select}
                  onChange={(e) => setA({ ...a, code_parallel: Number(e.target.value) })} />
              </label>
              <label className="field-label">Sandbox runs each
                <input type="number" min={1} max={20} value={a.code_max_sandbox_runs} className={select}
                  onChange={(e) => setA({ ...a, code_max_sandbox_runs: Number(e.target.value) })} />
              </label>
              <label className="field-label">Time limit (minutes)
                <input type="number" min={2} max={60} value={a.code_timeout_min} className={select}
                  onChange={(e) => setA({ ...a, code_timeout_min: Number(e.target.value) })} />
              </label>
            </div>
          )}
          {code && <p className="mt-1 text-[11px] text-muted">Runs in Docker: no network, 2 CPUs, 4 GB, CPU only. The gate never loads its model outside the sandbox.</p>}
        </div>

        <div className="border-t-2 border-dashed border-line pt-3">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 font-display font-bold"><span className="h-2.5 w-2.5 rounded-full border border-ink bg-yellow" aria-hidden />Layer 1 · Qwen auto-labeler (Layer 2 owns these)</span>
            <span className="text-[11px] text-muted">labels the unsure rows · its levers are tuned by Layer 2</span>
          </div>
          <PipelineLevers />
        </div>

        <div className="border-t-2 border-dashed border-line pt-3">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 font-display font-bold"><span className="h-2.5 w-2.5 rounded-full border border-ink bg-violet" aria-hidden />Researcher tuner (old director)</span>
            {a.director === "claude_code" && (state.claude_code ? <Badge tone="good">Claude Code found</Badge> : <Badge tone="bad">claude not on PATH</Badge>)}
          </div>
          <select className={`${select} mt-1`} value={a.director}
            onChange={(e) => setA({ ...a, director: e.target.value as Agents["director"] })}>
            <option value="claude_code">Your Claude Code (headless, your login)</option>
            <option value="offline">Offline mutation search</option>
          </select>
          <div className="mt-2 grid grid-cols-2 gap-2">
            <label className="field-label">Evaluations per wave
              <input type="number" min={1} max={10} value={a.director_max_evals} className={select}
                onChange={(e) => setA({ ...a, director_max_evals: Number(e.target.value) })} />
            </label>
            <label className="field-label">Layer 1 runs per evaluation
              <input type="number" min={1} max={5} value={a.director_repeats} className={select}
                onChange={(e) => setA({ ...a, director_repeats: Number(e.target.value) })} />
            </label>
          </div>
          <label className="mt-3 flex cursor-pointer items-center gap-2 text-xs font-semibold text-ink">
            <input type="checkbox" className="check" checked={a.director_requires_approval}
              onChange={(e) => setA({ ...a, director_requires_approval: e.target.checked })} />
            I approve a new researcher before it goes live
          </label>
        </div>
        <Button variant="secondary" disabled={!dirty} onClick={() => onSave(a)}>Save agents</Button>
      </div>
    </Card>
  );
}
