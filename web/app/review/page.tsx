"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge, Button, Card, ErrorNote } from "@/components/ui";
import { api, post, type Row, type State } from "@/lib/api";

const TABS = [
  { key: "review", label: "Needs review", ink: "bg-orange" },
  { key: "auto", label: "Auto-accepted", ink: "bg-mint" },
  { key: "labeled", label: "Labelled", ink: "bg-violet" },
] as const;
type Tab = (typeof TABS)[number]["key"];
const PAGE = 50;

export default function ReviewPage() {
  const [tab, setTab] = useState<Tab>("review");
  const [rows, setRows] = useState<Row[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [choice, setChoice] = useState<Record<number, string>>({});
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const qs = new URLSearchParams({ status: tab, limit: String(PAGE), offset: String(offset), search });
      const [r, s] = await Promise.all([api<{ total: number; items: Row[] }>(`/rows?${qs}`), api<State>("/state")]);
      setRows(r.items); setTotal(r.total); setState(s); setChoice({});
    } catch (e) {
      setError((e as Error).message);
    }
  }, [tab, offset, search]);

  useEffect(() => { load(); }, [load]);

  const value = (r: Row) => choice[r.id] ?? r.label ?? r.pred ?? "";

  const save = async (items: { id: number; label: string }[]) => {
    if (!items.length) return;
    setSaving(true); setError(null);
    try {
      await post("/rows/label-bulk", { items });
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const changed = rows.filter((r) => choice[r.id] && choice[r.id] !== (r.label ?? r.pred));
  const counts = state?.counts;
  const cats = state?.categories ?? [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-extrabold"><span className="riso-title" data-text="Review queue">Review queue</span></h1>
          <p className="mt-1 text-sm text-muted">Confirm or correct the model. Every label you save trains the next version.</p>
        </div>
        <label className="relative w-full sm:w-64">
          <span className="sr-only">Search row text</span>
          <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" aria-hidden>⌕</span>
          <input type="search" value={search} onChange={(e) => { setSearch(e.target.value); setOffset(0); }} placeholder="Search text…"
            className="field pl-7" />
        </label>
      </div>
      <div className="flex flex-wrap items-center gap-2" role="tablist" aria-label="Row status">
        {TABS.map((t) => {
          const on = tab === t.key;
          return (
            <button key={t.key} role="tab" aria-selected={on} onClick={() => { setTab(t.key); setOffset(0); }}
              className={`inline-flex items-center gap-2 rounded-full border-2 px-3.5 py-1 text-sm font-semibold transition-transform hover:-translate-y-0.5
                ${on ? `${t.ink} border-[#1f1a3d] text-[#1f1a3d] shadow-[2px_2px_0_#1f1a3d]` : "border-line bg-panel text-muted hover:text-ink hover:border-ink"}`}>
              {t.label}
              {counts && <span className={`rounded-full px-1.5 font-mono text-[11px] tabular-nums ${on ? "bg-[#fffaf0]" : "bg-bg"}`}>{counts[t.key]}</span>}
            </button>
          );
        })}
      </div>

      <ErrorNote error={error} />

      <Card ink={tab === "review" ? "orange" : tab === "auto" ? "mint" : "violet"}
        title={tab === "review" ? "Random checks first (they build the unbiased test set), then least confident."
          : tab === "auto" ? "Accepted without review. Correct any that are wrong; corrections become labels."
            : "Human labels. These train and evaluate the model."}
        right={tab !== "labeled" && (
          <div className="flex gap-2">
            {changed.length > 0 && (
              <Button variant="secondary" disabled={saving}
                onClick={() => save(changed.map((r) => ({ id: r.id, label: choice[r.id] })))}>
                Save {changed.length} corrections
              </Button>
            )}
            <Button disabled={saving || rows.length === 0}
              onClick={() => save(rows.map((r) => ({ id: r.id, label: value(r) })).filter((x) => x.label))}>
              Confirm all {rows.length} on page
            </Button>
          </div>
        )}>
        <div className="overflow-x-auto">
          <table className="tbl">
            <thead>
              <tr>
                <th>Text</th>
                <th className="w-40">Prediction</th>
                <th className="w-52">Label</th>
                <th className="w-20"><span className="sr-only">Action</span></th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr><td colSpan={4} className="!py-10 text-center text-muted">
                  <div className="mx-auto mb-2 grid h-10 w-10 place-items-center rounded-full border-2 border-dashed border-line font-display text-lg" aria-hidden>✓</div>
                  {search ? <>No rows match &ldquo;{search}&rdquo;.</> : tab === "review" ? "Queue is clear. Nothing needs review right now." : "Nothing here yet."}
                </td></tr>
              )}
              {rows.map((r) => {
                const dirty = choice[r.id] && choice[r.id] !== (r.label ?? r.pred);
                return (
                  <tr key={r.id} className={dirty ? "[&>td]:!bg-warn-soft" : ""}>
                    <td>
                      <div className="break-words leading-snug">{r.text}</div>
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {r.audit ? <Badge tone="warn">random check</Badge> : null}
                        {r.source ? <Badge tone="accent">{r.source}</Badge> : null}
                        <Badge>{r.split}</Badge>
                      </div>
                    </td>
                    <td>
                      {r.pred ? (
                        <>
                          <div className="font-semibold">{r.pred}</div>
                          <Confidence v={r.confidence ?? 0} threshold={state?.settings.threshold ?? 0.8} />
                          {r.teacher_label !== undefined && r.teacher_conf != null && (r.teacher_label ? (
                            <button type="button" onClick={() => setChoice({ ...choice, [r.id]: r.teacher_label! })}
                              title={`Teacher's reason: ${r.teacher_reason ?? ""} (click to use this label)`}
                              className={`chip mt-1.5 cursor-pointer ${r.teacher_label === r.pred ? "bg-yellow" : "bg-pink"}`}>
                              ✦ teacher: {r.teacher_label} {Math.round(r.teacher_conf * 100)}%
                            </button>
                          ) : (
                            <span className="chip mt-1.5 bg-bg !text-muted" title={r.teacher_reason ?? ""}>✦ teacher abstained</span>
                          ))}
                        </>
                      ) : <span className="text-muted text-xs">not scored</span>}
                    </td>
                    <td>
                      <select value={value(r)} aria-label={`Label for row ${r.id}`} onChange={(e) => setChoice({ ...choice, [r.id]: e.target.value })}
                        className={`field ${dirty ? "is-dirty" : ""}`}>
                        {!value(r) && <option value="">choose…</option>}
                        {cats.map((c) => <option key={c}>{c}</option>)}
                      </select>
                    </td>
                    <td>
                      <Button variant={dirty ? "primary" : "secondary"} disabled={saving || !value(r) || (tab === "labeled" && !dirty)}
                        onClick={() => save([{ id: r.id, label: value(r) }])}>
                        {tab === "labeled" ? "Save" : dirty ? "Fix" : "OK"}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="mt-3 flex items-center justify-between border-t-2 border-dashed border-line pt-3 text-sm text-muted">
          <span className="font-mono text-xs tabular-nums">{total ? `${offset + 1}–${Math.min(offset + PAGE, total)} of ${total}` : "0 rows"}</span>
          <div className="flex gap-2">
            <Button variant="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
            <Button variant="secondary" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
          </div>
        </div>
      </Card>
    </div>
  );
}

function Confidence({ v, threshold }: { v: number; threshold: number }) {
  const tone = v >= threshold ? "var(--good)" : v >= threshold - 0.2 ? "var(--warn)" : "var(--bad)";
  return (
    <div className="mt-1 flex items-center gap-2" title={`confidence ${(v * 100).toFixed(0)}%`}>
      <div className="h-2 w-20 overflow-hidden rounded-full border border-ink bg-bg">
        <div className="h-full" style={{ width: `${Math.round(v * 100)}%`, background: tone }} />
      </div>
      <span className="text-xs text-muted tabular-nums">{(v * 100).toFixed(0)}%</span>
    </div>
  );
}
