"use client";

import { useEffect, useState } from "react";
import type { LiveEvent } from "@/lib/api";

type Toast = { id: number; tone: "good" | "bad" | "accent"; title: string; text: string };

function toToast(e: LiveEvent): Toast | null {
  if (e.kind === "gate") {
    const won = /PUBLISH/.test(e.text);
    return { id: e.id, tone: won ? "good" : "accent", title: won ? "New model published" : "Champion kept",
      text: e.text.replace(/^locked gate:\s*/, "") };
  }
  if (e.kind === "finish") return { id: e.id, tone: "accent", title: "Director wave finished", text: e.text };
  if (e.kind === "approved") return { id: e.id, tone: "good", title: "Researcher approved", text: e.text };
  if (e.kind === "rejected") return { id: e.id, tone: "bad", title: "Researcher rejected", text: e.text };
  if (e.kind === "error") return { id: e.id, tone: "bad", title: "Something went wrong", text: e.text };
  return null;
}

export function Toasts({ fresh }: { fresh: LiveEvent[] }) {
  const [toasts, setToasts] = useState<Toast[]>([]);

  useEffect(() => {
    const add = fresh.map(toToast).filter((t): t is Toast => t !== null);
    if (!add.length) return;
    setToasts((prev) => [...prev, ...add].slice(-4));
    const ids = add.map((t) => t.id);
    const timer = setTimeout(() => setToasts((prev) => prev.filter((t) => !ids.includes(t.id))), 7000);
    return () => clearTimeout(timer);
  }, [fresh]);

  const bar = { good: "bg-mint", bad: "bg-pink", accent: "bg-blue" };
  return (
    <div className="fixed right-4 bottom-4 z-50 flex w-80 flex-col gap-2" role="status" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className="toast-in relative overflow-hidden sheet py-2 pl-5 pr-8">
          <span className={`absolute left-0 top-0 h-full w-2.5 border-r-2 border-ink ${bar[t.tone]}`} aria-hidden />
          <div className="text-sm font-semibold">{t.title}</div>
          <div className="text-xs text-muted break-words">{t.text}</div>
          <button className="absolute right-2 top-1.5 text-muted hover:text-ink" aria-label="Dismiss"
            onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}>×</button>
        </div>
      ))}
    </div>
  );
}
