"use client";

import { useEffect, useState } from "react";

type Mode = "light" | "system" | "dark";

/** Runs before first paint (inlined in <head>) so the page never flashes the wrong theme. */
export const THEME_BOOT = `(function(){try{var m=localStorage.getItem('theme')||'system';var d=m==='dark'||(m==='system'&&matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.classList.toggle('dark',d);document.documentElement.style.colorScheme=d?'dark':'light';}catch(e){}})();`;

function apply(mode: Mode) {
  const dark = mode === "dark" || (mode === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
  document.documentElement.style.colorScheme = dark ? "dark" : "light";
}

const OPTIONS: { mode: Mode; label: string; icon: React.ReactNode }[] = [
  { mode: "light", label: "Light", icon: (
    <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden><circle cx="8" cy="8" r="3.2" fill="currentColor" />
      {[0, 45, 90, 135, 180, 225, 270, 315].map((a) => (
        <line key={a} x1="8" y1="1.2" x2="8" y2="3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" transform={`rotate(${a} 8 8)`} />))}
    </svg>) },
  { mode: "system", label: "Match system", icon: (
    <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden><circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M8 2.5 A5.5 5.5 0 0 1 8 13.5 Z" fill="currentColor" /></svg>) },
  { mode: "dark", label: "Dark", icon: (
    <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden><path d="M10.8 2.2a6 6 0 1 0 3 9.9A5 5 0 0 1 10.8 2.2Z" fill="currentColor" /></svg>) },
];

export function ThemeToggle() {
  const [mode, setMode] = useState<Mode>("system");

  useEffect(() => {
    setMode((localStorage.getItem("theme") as Mode) || "system");
  }, []);

  useEffect(() => {
    apply(mode);
    if (mode !== "system") return;
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const on = () => apply("system");
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [mode]);

  const choose = (m: Mode) => { localStorage.setItem("theme", m); setMode(m); };

  return (
    <div role="radiogroup" aria-label="Colour theme"
      className="flex items-center gap-0.5 rounded-full border-2 border-ink bg-panel p-0.5 shadow-[2px_2px_0_var(--shadow)]">
      {OPTIONS.map((o) => {
        const on = mode === o.mode;
        return (
          <button key={o.mode} type="button" role="radio" aria-checked={on} aria-label={o.label} title={o.label}
            onClick={() => choose(o.mode)}
            className={`grid h-7 w-7 place-items-center rounded-full transition-colors
              ${on ? (o.mode === "dark" ? "bg-violet text-[#1f1a3d]" : o.mode === "light" ? "bg-yellow text-[#1f1a3d]" : "bg-mint text-[#1f1a3d]")
                : "text-muted hover:text-ink"}`}>
            {o.icon}
          </button>
        );
      })}
    </div>
  );
}
