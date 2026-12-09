"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

export type Ink = "yellow" | "pink" | "blue" | "mint" | "orange" | "violet";
export const INK_BG: Record<Ink, string> = {
  yellow: "bg-yellow", pink: "bg-pink", blue: "bg-blue", mint: "bg-mint", orange: "bg-orange", violet: "bg-violet",
};
export const INK_VAR: Record<Ink, string> = {
  yellow: "var(--ink-yellow)", pink: "var(--ink-pink)", blue: "var(--ink-blue)", mint: "var(--ink-mint)",
  orange: "var(--ink-orange)", violet: "var(--ink-violet)",
};

export function Card({ title, right, children, className = "", bodyClassName = "", ink }:
  { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string; bodyClassName?: string; ink?: Ink }) {
  return (
    <section className={`sheet flex flex-col ${className}`}>
      {(title || right) && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 pt-3.5 pb-2.5 border-b-2 border-dashed border-line">
          <h2 className="flex items-center gap-2 text-[15px] font-bold">
            {ink && <span className={`h-3.5 w-3.5 shrink-0 rotate-45 rounded-[3px] border-[1.5px] border-ink ${INK_BG[ink]}`} aria-hidden />}
            {title}
          </h2>
          {right}
        </div>
      )}
      <div className={`flex-1 px-4 pb-4 pt-3 ${bodyClassName}`}>{children}</div>
    </section>
  );
}

const TONES = {
  neutral: "bg-bg",
  accent: "bg-blue",
  good: "bg-mint",
  warn: "bg-orange",
  bad: "bg-pink",
};

export function Badge({ tone = "neutral", children }: { tone?: keyof typeof TONES; children: ReactNode }) {
  return <span className={`chip ${TONES[tone]} ${tone === "neutral" ? "!text-ink" : ""}`}>{children}</span>;
}

export function Button({ children, onClick, disabled, variant = "primary", type = "button", title }: {
  children: ReactNode; onClick?: () => void; disabled?: boolean;
  variant?: "primary" | "secondary" | "ghost"; type?: "button" | "submit"; title?: string;
}) {
  const styles = {
    primary: "bg-ink text-panel border-2 border-ink shadow-[3px_3px_0_var(--ink-pink)] hover:shadow-[5px_5px_0_var(--ink-pink)] hover:-translate-x-0.5 hover:-translate-y-0.5 active:translate-x-0.5 active:translate-y-0.5 active:shadow-none",
    secondary: "bg-panel border-2 border-ink shadow-[3px_3px_0_var(--shadow)] hover:bg-yellow hover:text-[#1f1a3d] active:translate-x-0.5 active:translate-y-0.5 active:shadow-none",
    ghost: "text-muted hover:text-ink hover:bg-bg",
  }[variant];
  return (
    <button type={type} onClick={onClick} disabled={disabled} title={title}
      className={`inline-flex items-center justify-center gap-1.5 rounded-full px-4 py-1.5 text-sm font-bold
        disabled:opacity-40 disabled:cursor-not-allowed disabled:shadow-none disabled:translate-x-0 disabled:translate-y-0 transition-all ${styles}`}>
      {children}
    </button>
  );
}

/** Counts smoothly from the previous value to the new one. */
export function AnimatedNumber({ value, format = (v) => Math.round(v).toLocaleString() }:
  { value: number; format?: (v: number) => string }) {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    const start = from.current, t0 = performance.now(), dur = 700;
    if (start === value) return;
    let raf = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      setShown(start + (value - start) * e);
      if (k < 1) raf = requestAnimationFrame(step); else from.current = value;
    };
    raf = requestAnimationFrame(step);
    return () => { cancelAnimationFrame(raf); from.current = value; };
  }, [value]);
  return <>{format(shown)}</>;
}

/** A headline number on a riso-ink tab. The card flashes when `flashKey` changes (for example a new model version). */
export function Stat({ label, value, sub, flashKey, ink = "yellow" }:
  { label: string; value: ReactNode; sub?: ReactNode; flashKey?: string | number; ink?: Ink }) {
  // Only flash when the key changes after mount, not on first paint.
  const [initialKey] = useState(flashKey);
  return (
    <div className="sheet overflow-hidden">
      <div className={`flex items-center justify-between border-b-2 border-ink px-3 py-1 ${INK_BG[ink]}`}>
        <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-[#1f1a3d]">{label}</span>
        <span className="h-2 w-2 rounded-full border border-[#1f1a3d] bg-panel" aria-hidden />
      </div>
      <div key={flashKey} className={`px-3 py-2.5 ${flashKey !== undefined && flashKey !== initialKey ? "flash" : ""}`}>
        <div className="font-display text-[28px] font-extrabold leading-none tabular-nums">{value}</div>
        {sub && <div className="mt-1.5 text-xs text-muted">{sub}</div>}
      </div>
    </div>
  );
}

export function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="sheet-sm bg-pink text-[#1f1a3d] font-semibold text-sm px-3 py-2">{error}</div>;
}
