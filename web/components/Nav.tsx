"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const NAV = [
  { href: "/", label: "Dashboard", ink: "bg-yellow" },
  { href: "/upload", label: "Upload", ink: "bg-mint" },
  { href: "/review", label: "Review", ink: "bg-pink" },
  { href: "/runs", label: "Runs", ink: "bg-blue" },
];

export function Nav() {
  const path = usePathname();
  return (
    <nav className="flex gap-2 text-sm">
      {NAV.map((n) => {
        const on = n.href === "/" ? path === "/" : path.startsWith(n.href);
        return (
          <Link key={n.href} href={n.href} aria-current={on ? "page" : undefined}
            className={`rounded-full border-2 px-3.5 py-1 font-semibold transition-transform hover:-translate-y-0.5
              ${on ? `${n.ink} border-[#1f1a3d] text-[#1f1a3d] shadow-[2px_2px_0_#1f1a3d]` : "border-transparent text-muted hover:text-ink hover:border-line"}`}>
            {n.label}
          </Link>
        );
      })}
    </nav>
  );
}
