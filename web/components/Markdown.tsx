"use client";

import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

/** Agent messages (Claude / Qwen) as markdown, in the riso style. Raw HTML is not rendered. */
const C: Components = {
  p: ({ children }) => <p className="my-1 first:mt-0 last:mb-0">{children}</p>,
  strong: ({ children }) => <strong className="font-bold text-ink">{children}</strong>,
  em: ({ children }) => <em className="italic">{children}</em>,
  a: ({ children, href }) => <a href={href} target="_blank" rel="noreferrer" className="text-accent underline">{children}</a>,
  ul: ({ children }) => <ul className="my-1 ml-4 list-disc space-y-0.5 marker:text-pink">{children}</ul>,
  ol: ({ children }) => <ol className="my-1 ml-4 list-decimal space-y-0.5 marker:font-mono marker:text-muted">{children}</ol>,
  h1: ({ children }) => <h3 className="mt-2 mb-1 font-display text-sm font-extrabold">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-2 mb-1 font-display text-sm font-extrabold">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-2 mb-1 font-display text-[13px] font-bold">{children}</h4>,
  h4: ({ children }) => <h4 className="mt-2 mb-1 font-display text-[13px] font-bold">{children}</h4>,
  blockquote: ({ children }) => <blockquote className="my-1 border-l-4 border-yellow pl-2 text-muted">{children}</blockquote>,
  hr: () => <hr className="my-2 border-t-2 border-dashed border-line" />,
  code: ({ children, className }) => className
    ? <code className="block">{children}</code>
    : <code className="rounded border border-line bg-bg px-1 py-px font-mono text-[0.9em]">{children}</code>,
  pre: ({ children }) => (
    <pre className="my-1.5 overflow-x-auto rounded-lg bg-[#1f1a3d] p-2 font-mono text-[11px] leading-snug text-[#cfe9df]">{children}</pre>
  ),
  table: ({ children }) => (
    <div className="my-1.5 overflow-x-auto rounded-lg border-[1.5px] border-ink">
      <table className="w-full border-collapse text-[12px]">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-yellow text-[#1f1a3d]">{children}</thead>,
  th: ({ children, style }) => (
    <th style={style} className="whitespace-nowrap border-b-[1.5px] border-ink px-2 py-1 text-left font-mono text-[10px] font-semibold uppercase tracking-wider">{children}</th>
  ),
  td: ({ children, style }) => <td style={style} className="border-t border-dashed border-line px-2 py-1 align-top tabular-nums">{children}</td>,
};

export function Markdown({ text, className = "" }: { text: string; className?: string }) {
  return (
    <div className={`min-w-0 break-words [overflow-wrap:anywhere] ${className}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={C}>{text}</ReactMarkdown>
    </div>
  );
}
