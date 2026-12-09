"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { RunTrace } from "@/components/RunTrace";
import { RunPicker } from "@/components/RunPicker";
import { RunLabels } from "@/components/RunLabels";

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <Link href="/" className="text-muted hover:text-ink">← Dashboard</Link>
        <span className="text-muted">/</span>
        <Link href="/runs" className="text-muted hover:text-ink">Runs</Link>
        <span className="text-muted">/</span>
        <span className="font-mono text-xs">{id}</span>
        <RunPicker current={id} />
      </div>
      <RunTrace runId={id} />
      {id.startsWith("teach_") && <RunLabels runId={id} />}
    </div>
  );
}
