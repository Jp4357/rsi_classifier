"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Card, ErrorNote } from "@/components/ui";
import { api, type State } from "@/lib/api";

type Preview = { columns: string[]; sample: Record<string, string>[] };
type Result = { rows: number; labelled: number; categories: string[] };

const guessText = (cols: string[]) =>
  cols.find((c) => /^(text|description|message|body|content|comment)s?$/i.test(c)) ?? cols[0] ?? "";
const guessLabel = (cols: string[]) => cols.find((c) => /^(label|category|class|target)$/i.test(c)) ?? "";

export default function UploadPage() {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [textCol, setTextCol] = useState("");
  const [labelCol, setLabelCol] = useState("");
  const [categories, setCategories] = useState("");
  const [existing, setExisting] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Result | null>(null);

  useEffect(() => {
    api<State>("/state").then((s) => setExisting(s.categories)).catch(() => {});
  }, [result]);

  const pick = async (f: File | null) => {
    setFile(f); setPreview(null); setResult(null); setError(null);
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    try {
      const p = await api<Preview>("/upload/preview", { method: "POST", body: fd });
      setPreview(p);
      setTextCol(guessText(p.columns));
      setLabelCol(guessLabel(p.columns));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const submit = async () => {
    if (!file) return;
    setBusy(true); setError(null);
    const fd = new FormData();
    fd.append("file", file);
    fd.append("text_column", textCol);
    fd.append("label_column", labelCol);
    fd.append("categories", categories);
    try {
      setResult(await api<Result>("/upload", { method: "POST", body: fd }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const needsCategories = existing.length === 0 && !labelCol;

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_18rem]">
    <div className="space-y-5 min-w-0">
      <div>
        <h1 className="font-display text-2xl font-extrabold"><span className="riso-title" data-text="Add data">Add data</span></h1>
        <p className="mt-1 text-sm text-muted">Step 1 of the loop: new rows get scored, unsure ones go to review.</p>
      </div>
      <Card ink="mint" title="Upload a CSV">
        <p className="text-sm text-muted mb-3">
          Every row is classified by the live model. Low-confidence rows go to the review queue, confident rows are
          auto-accepted. If the file has a label column, those rows count as human labels.
        </p>
        <label className={`group flex cursor-pointer flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed px-4 py-8 text-center transition-colors
          ${file ? "border-ink bg-mint/15" : "border-line bg-bg/60 hover:border-ink hover:bg-yellow/10"}`}>
          <span className="grid h-12 w-12 place-items-center rounded-full border-2 border-ink bg-mint text-xl text-[#1f1a3d] shadow-[3px_3px_0_var(--shadow)] transition-transform group-hover:-translate-y-0.5" aria-hidden>⇪</span>
          <span className="font-display text-base font-bold">{file ? file.name : "Choose a CSV file"}</span>
          <span className="text-xs text-muted">{file ? `${(file.size / 1024).toFixed(1)} KB · click to pick another` : "one row per item, with a text column"}</span>
          <input type="file" accept=".csv,text/csv" onChange={(e) => pick(e.target.files?.[0] ?? null)}
            className="sr-only" aria-label="CSV file to upload" />
        </label>
      </Card>

      <ErrorNote error={error} />

      {preview && (
        <Card ink="yellow" title="Columns">
          <div className="grid sm:grid-cols-2 gap-3">
            <label className="field-label">
              Text to classify
              <select value={textCol} onChange={(e) => setTextCol(e.target.value)}
                className="field">
                {preview.columns.map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
            <label className="field-label">
              Existing labels (optional)
              <select value={labelCol} onChange={(e) => setLabelCol(e.target.value)}
                className="field">
                <option value="">none, all rows are new</option>
                {preview.columns.map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
          </div>
          <label className="field-label mt-3">
            Categories {existing.length > 0 ? "to add (optional)" : needsCategories ? "(required, comma separated)" : "(optional)"}
            <input value={categories} onChange={(e) => setCategories(e.target.value)}
              placeholder="billing, technical, shipping"
              className="field" />
          </label>
          {existing.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center gap-1 text-xs text-muted">Current categories:
              {existing.map((c) => <span key={c} className="chip bg-bg !text-ink">{c}</span>)}
            </div>
          )}

          <div className="mt-5 font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">Preview · first {preview.sample.length} rows</div>
          <div className="mt-1 overflow-x-auto rounded-xl border-[1.5px] border-dashed border-line p-2">
            <table className="tbl text-xs">
              <thead><tr>{preview.columns.map((c) => (
                <th key={c}>{c === textCol ? <span className="chip bg-yellow">{c} · text</span>
                  : c === labelCol ? <span className="chip bg-pink">{c} · label</span> : c}</th>))}</tr></thead>
              <tbody>{preview.sample.map((r, i) => (
                <tr key={i}>{preview.columns.map((c) => (
                  <td key={c} className={`max-w-xs truncate ${c === textCol ? "text-ink" : "text-muted"}`} title={r[c]}>{r[c]}</td>))}</tr>))}</tbody>
            </table>
          </div>

          <div className="mt-4">
            <Button onClick={submit} disabled={busy || !textCol || (needsCategories && !categories.trim())}>
              {busy ? "Uploading…" : "Upload and classify"}
            </Button>
          </div>
        </Card>
      )}

      {result && (
        <Card ink="pink" title="Uploaded">
          <p className="text-sm">
            {result.rows} rows added{result.labelled ? `, ${result.labelled} with labels` : ""}. Scoring runs in the
            background. Categories: {result.categories.join(", ")}.
          </p>
          <div className="mt-3 flex gap-2">
            <Link href="/review"><Button>Go to review</Button></Link>
            <Link href="/"><Button variant="secondary">Dashboard</Button></Link>
          </div>
        </Card>
      )}
    </div>
    <aside className="sheet p-4 lg:sticky lg:top-24" aria-label="What happens after upload">
      <div className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">what happens next</div>
      <ol className="mt-3 space-y-3 text-sm">
        {STEPS.map((st, i) => (
          <li key={st.t} className="flex gap-3">
            <span className={`grid h-7 w-7 shrink-0 place-items-center rounded-full border-2 border-ink font-display text-xs font-extrabold text-[#1f1a3d] ${st.ink}`}>{i + 1}</span>
            <div>
              <div className="font-display font-bold leading-tight">{st.t}</div>
              <div className="mt-0.5 text-xs text-muted">{st.s}</div>
            </div>
          </li>
        ))}
      </ol>
      <p className="mt-4 border-t-2 border-dashed border-line pt-3 text-xs text-muted">
        Try it with <code className="font-mono text-ink">samples/tickets_seed.csv</code> (labelled) first, then <code className="font-mono text-ink">samples/tickets_new.csv</code>.
      </p>
    </aside>
    </div>
  );
}

const STEPS = [
  { t: "Score", s: "The live model labels every row and records its confidence.", ink: "bg-yellow" },
  { t: "Review", s: "Unsure rows and a few random checks wait for you on the Review page.", ink: "bg-orange" },
  { t: "Improve", s: "Your labels trigger a Layer 1 researcher run that may publish a better model.", ink: "bg-blue" },
];
