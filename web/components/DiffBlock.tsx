"use client";

export function DiffBlock({ diff }: { diff: string }) {
  return (
    <pre className="max-h-[320px] overflow-auto rounded-xl border-2 border-ink bg-[#1f1a3d] p-3 font-mono text-[11px] leading-relaxed text-[#f4ecda]">
      {diff.split("\n").map((l, i) => (
        <div key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "bg-[#2fd3a8]/20 text-[#7ff0cc]" : l.startsWith("-") && !l.startsWith("---") ? "bg-[#ff5fa8]/20 text-[#ffb0d4]" : l.startsWith("@@") ? "text-[#9b7bff]" : ""}>{l || " "}</div>
      ))}
    </pre>
  );
}
