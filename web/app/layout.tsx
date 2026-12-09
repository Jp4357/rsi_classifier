import type { Metadata } from "next";
import { Atkinson_Hyperlegible, Bricolage_Grotesque, IBM_Plex_Mono } from "next/font/google";
import { Nav } from "@/components/Nav";
import { THEME_BOOT, ThemeToggle } from "@/components/ThemeToggle";
import "./globals.css";

const head = Bricolage_Grotesque({ subsets: ["latin"], weight: ["500", "700", "800"], variable: "--font-head" });
const body = Atkinson_Hyperlegible({ subsets: ["latin"], weight: ["400", "700"], variable: "--font-body" });
const code = IBM_Plex_Mono({ subsets: ["latin"], weight: ["400", "600"], variable: "--font-code" });

export const metadata: Metadata = {
  title: "Self-improving classifier",
  description: "Upload a CSV, review predictions, and let the model improve itself.",
};

/** Three overlapping riso circles: data, researcher, director. */
function Mark() {
  return (
    <svg width="34" height="28" viewBox="0 0 34 28" aria-hidden className="shrink-0">
      <circle cx="10" cy="14" r="9" fill="var(--ink-yellow)" className="logo-dot" />
      <circle cx="17" cy="14" r="9" fill="var(--ink-pink)" className="logo-dot" />
      <circle cx="24" cy="14" r="9" fill="var(--ink-blue)" className="logo-dot" />
    </svg>
  );
}

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning className={`${head.variable} ${body.variable} ${code.variable}`}>
      <head><script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} /></head>
      <body className="antialiased min-h-screen">
        <header className="sticky top-0 z-40 border-b-2 border-ink bg-panel/90 backdrop-blur">
          <div className="mx-auto max-w-[1400px] px-4 h-16 flex items-center gap-4 sm:gap-6">
            <div className="flex items-center gap-2.5">
              <Mark />
              <div className="leading-none">
                <div className="font-display text-lg font-extrabold tracking-tight">rsi<span className="text-pink">/</span>classifier</div>
                <div className="hidden sm:block whitespace-nowrap font-mono text-[10px] uppercase tracking-[0.18em] text-muted">a model that improves itself</div>
              </div>
            </div>
            <Nav />
            <div className="ml-auto hidden xl:flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-widest text-muted">
              <span className="h-2.5 w-2.5 rounded-full bg-yellow border border-ink" />data
              <span className="ml-2 h-2.5 w-2.5 rounded-full bg-blue border border-ink" />researchers
              <span className="ml-2 h-2.5 w-2.5 rounded-full bg-violet border border-ink" />director
            </div>
            <div className="ml-auto xl:ml-4"><ThemeToggle /></div>
          </div>
        </header>
        <main className="mx-auto max-w-[1400px] px-4 py-7">{children}</main>
      </body>
    </html>
  );
}
