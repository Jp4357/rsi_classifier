"use client";

import { useEffect, useState, type ReactNode } from "react";

export type Series = { name: string; values: (number | null)[]; color: string; dashed?: boolean; dotsOnly?: boolean };

const PL = 42, PR = 12, PT = 14, PB = 24;
const FONT = 11;

/** Track the rendered width so the SVG draws in real pixels and its text stays the same size in wide and narrow cards. */
function useWidth(fallback = 560) {
  const [el, ref] = useState<HTMLDivElement | null>(null);
  const [w, setW] = useState(fallback);
  useEffect(() => {
    if (!el) return;
    const ro = new ResizeObserver(([e]) => { const cw = Math.round(e.contentRect.width); if (cw > 0) setW(cw); });
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  return [ref, Math.max(240, w)] as const;
}

function scale(vals: number[], pad = 0.02, refs: number[] = []) {
  const all = [...vals, ...refs];
  let lo = Math.min(...all), hi = Math.max(...all);
  if (lo === hi) { lo -= 0.05; hi += 0.05; }
  const p = (hi - lo) * 0.12 + pad;
  return { lo: lo - p, hi: hi + p };
}

function ticks(lo: number, hi: number, n = 3) {
  return Array.from({ length: n }, (_, i) => lo + ((hi - lo) * (i + 0.5)) / n);
}

function Legend({ series }: { series: { name: string; color: string; dashed?: boolean; dotsOnly?: boolean }[] }) {
  return (
    <div className="flex flex-wrap gap-3 text-xs text-muted mb-1">
      {series.map((s) => (
        <span key={s.name} className="inline-flex items-center gap-1.5">
          <svg width="18" height="10" aria-hidden>{s.dotsOnly
            ? <circle cx="9" cy="5" r="4" fill={s.color} />
            : <line x1="1" y1="5" x2="17" y2="5" stroke={s.color} strokeWidth={2} strokeDasharray={s.dashed ? "4 3" : undefined} strokeLinecap="round" />}</svg>
          {s.name}
        </span>
      ))}
    </div>
  );
}

function Tip({ x, W, children }: { x: number; W: number; children: ReactNode }) {
  const left = `${Math.min(85, Math.max(15, (x / W) * 100))}%`;
  return (
    <div className="pointer-events-none absolute -top-2 z-10 -translate-x-1/2 -translate-y-full sheet-sm bg-panel px-2.5 py-1.5 text-xs whitespace-nowrap"
      style={{ left }}>
      {children}
    </div>
  );
}

/** Lines over an ordered x axis, with a crosshair + tooltip. One y axis only. */
export function LineChart({ labels, series, format, height = 150, label, refLine }: {
  labels: string[]; series: Series[]; format: (v: number) => string; height?: number; label: string;
  refLine?: { value: number; name: string };
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [box, W] = useWidth();
  const H = height;
  const vals = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  if (labels.length < 2 || (vals.length === 0 && !refLine)) return <Empty>Needs at least two points.</Empty>;
  const { lo, hi } = scale(vals, 0, refLine ? [refLine.value] : []);
  const x = (i: number) => PL + (i * (W - PL - PR)) / (labels.length - 1);
  const y = (v: number) => PT + (1 - (v - lo) / (hi - lo)) * (H - PT - PB);
  const path = (vs: (number | null)[]) => {
    let d = "", pen = false;
    vs.forEach((v, i) => { if (v === null) { pen = false; return; } d += `${pen ? "L" : "M"}${x(i)},${y(v)}`; pen = true; });
    return d;
  };
  const step = Math.ceil(labels.length / 8);
  return (
    <div>
      <Legend series={[...series, ...(refLine ? [{ name: refLine.name, color: "var(--muted)", dashed: true }] : [])]} />
      <div ref={box} className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} className="block w-full h-auto" role="img" aria-label={label}
          onMouseLeave={() => setHover(null)}
          onMouseMove={(e) => {
            const r = e.currentTarget.getBoundingClientRect();
            const px = ((e.clientX - r.left) / r.width) * W;
            setHover(Math.max(0, Math.min(labels.length - 1, Math.round(((px - PL) / (W - PL - PR)) * (labels.length - 1)))));
          }}>
          {ticks(lo, hi).map((t) => (
            <g key={t}>
              <line x1={PL} x2={W - PR} y1={y(t)} y2={y(t)} stroke="var(--border)" strokeWidth={1} strokeDasharray="2 4" />
              <text x={PL - 6} y={y(t) + 3} fontSize={FONT} textAnchor="end" fill="var(--muted)">{format(t)}</text>
            </g>
          ))}
          {refLine && <line x1={PL} x2={W - PR} y1={y(refLine.value)} y2={y(refLine.value)} stroke="var(--muted)" strokeDasharray="4 3" strokeWidth={1.5} />}
          {labels.map((l, i) => i % step === 0 || i === labels.length - 1
            ? <text key={i} x={x(i)} y={H - 6} fontSize={FONT} textAnchor="middle" fill="var(--muted)">{l}</text> : null)}
          <line x1={PL} x2={W - PR} y1={H - PB} y2={H - PB} stroke="var(--text)" strokeWidth={1.5} />
          {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={PT} y2={H - PB} stroke="var(--text)" strokeWidth={1} strokeDasharray="3 3" />}
          {series.map((s) => (
            <g key={s.name}>
              {!s.dotsOnly && <path d={path(s.values)} fill="none" stroke={s.color} strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round"
                strokeDasharray={s.dashed ? "5 4" : undefined} />}
              {s.values.map((v, i) => v === null ? null : (
                <circle key={i} cx={x(i)} cy={y(v)} r={hover === i ? 5.5 : 4} fill={s.color} stroke="var(--text)" strokeWidth={1.5} />
              ))}
            </g>
          ))}
        </svg>
        {hover !== null && (
          <Tip x={x(hover)} W={W}>
            <div className="font-display font-bold">{labels[hover]}</div>
            {series.map((s) => s.values[hover] !== null && (
              <div key={s.name} className="tabular-nums"><span className="text-muted">{s.name}</span> {format(s.values[hover] as number)}</div>
            ))}
          </Tip>
        )}
      </div>
    </div>
  );
}

/** Bars from a zero (or reference) baseline, with per-bar hover. */
export function BarChart({ items, format, height = 150, label, color = "var(--series-1)", refLine, maxBars = 24 }: {
  items: { label: string; value: number | null; detail?: string; highlight?: boolean }[];
  format: (v: number) => string; height?: number; label: string; color?: string;
  refLine?: { value: number; name: string }; maxBars?: number;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [box, W] = useWidth();
  const H = height;
  const shown = items.slice(-maxBars);
  if (shown.length === 0) return <Empty>Nothing yet.</Empty>;
  const base = 0;
  const vals = shown.map((d) => d.value ?? base);
  const { lo, hi } = scale([...vals, base], 0, refLine ? [refLine.value] : []);
  const y = (v: number) => PT + (1 - (v - lo) / (hi - lo)) * (H - PT - PB);
  const slot = (W - PL - PR) / Math.max(shown.length, 4);
  const bw = Math.max(6, Math.min(40, slot * 0.62));
  const x = (i: number) => PL + slot * i + (slot - bw) / 2;
  return (
    <div>
      {refLine && <Legend series={[{ name: refLine.name, color: "var(--muted)", dashed: true }]} />}
      <div ref={box} className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} className="block w-full h-auto" role="img" aria-label={label} onMouseLeave={() => setHover(null)}>
          {ticks(lo, hi).map((t) => (
            <g key={t}>
              <line x1={PL} x2={W - PR} y1={y(t)} y2={y(t)} stroke="var(--border)" strokeDasharray="2 4" />
              <text x={PL - 6} y={y(t) + 3} fontSize={FONT} textAnchor="end" fill="var(--muted)">{format(t)}</text>
            </g>
          ))}
          <line x1={PL} x2={W - PR} y1={y(base)} y2={y(base)} stroke="var(--text)" strokeWidth={1.5} />
          {refLine && <line x1={PL} x2={W - PR} y1={y(refLine.value)} y2={y(refLine.value)} stroke="var(--muted)" strokeDasharray="4 3" strokeWidth={1.5} />}
          {shown.map((d, i) => {
            const v = d.value;
            const top = v === null ? y(base) : Math.min(y(v), y(base));
            const h = v === null ? 0 : Math.max(2, Math.abs(y(v) - y(base)));
            return (
              <g key={i} onMouseEnter={() => setHover(i)}>
                <rect x={PL + slot * i} y={PT} width={slot} height={H - PT - PB} fill="transparent" />
                {v === null
                  ? <rect x={x(i)} y={y(base) - 12} width={bw} height={12} rx={3} fill="none" stroke="var(--text)" strokeWidth={1.5} strokeDasharray="3 3" className="animate-pulse" />
                  : <>
                      <rect x={x(i) + 3} y={top + 3} width={bw} height={h} rx={3} fill="var(--shadow)" opacity={hover === null || hover === i ? 0.9 : 0.35} />
                      <rect x={x(i)} y={top} width={bw} height={h} rx={3} fill={d.highlight ? "var(--ink-mint)" : color} stroke="var(--text)" strokeWidth={1.5}
                        opacity={hover === null || hover === i ? 1 : 0.55} className="bar-grow" style={{ transformOrigin: `0 ${y(base)}px` }} />
                    </>}
                {d.highlight && v !== null && <text x={x(i) + bw / 2} y={top - 5} fontSize={FONT + 2} textAnchor="middle" fill="var(--text)">★</text>}
                {(shown.length <= 12 || i % Math.ceil(shown.length / 12) === 0) &&
                  <text x={x(i) + bw / 2} y={H - 6} fontSize={FONT} textAnchor="middle" fill="var(--muted)">{d.label}</text>}
              </g>
            );
          })}
        </svg>
        {hover !== null && (
          <Tip x={x(hover) + bw / 2} W={W}>
            <div className="font-display font-bold">{shown[hover].label}</div>
            <div className="tabular-nums">{shown[hover].value === null ? "running…" : format(shown[hover].value as number)}</div>
            {shown[hover].detail && <div className="text-muted max-w-64 whitespace-normal">{shown[hover].detail}</div>}
          </Tip>
        )}
      </div>
    </div>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="grid place-items-center rounded-xl border-2 border-dashed border-line bg-bg/60 py-8 text-center text-xs text-muted">
      {children}
    </div>
  );
}
