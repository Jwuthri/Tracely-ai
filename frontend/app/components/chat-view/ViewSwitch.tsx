"use client";

import clsx from "clsx";
import Link from "next/link";
import type { ViewMode } from "../../lib/traceViewMode";

const OPTIONS: { mode: ViewMode; label: string; title: string }[] = [
  { mode: "conversation", label: "Conversation", title: "Read it as a chat: messages, tool calls and the verdict" },
  { mode: "detailed", label: "Detailed", title: "Every step, with timings, tokens and evaluator columns" },
];

/** Conversation | Detailed. `mode` is null when neither is showing (Timeline, Replay, Fleet).
 *  Buttons where the page owns the view, links (`hrefFor`) from the routes that do not. */
export function ViewSwitch({ mode, onChange, hrefFor }: {
  mode: ViewMode | null; onChange?: (mode: ViewMode) => void; hrefFor?: (mode: ViewMode) => string;
}) {
  const cls = (m: ViewMode) => clsx(
    "rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors",
    mode === m ? "bg-signal/15 text-signal" : "text-fg-faint hover:text-fg-muted",
  );
  return (
    <div role="group" aria-label="View" className="inline-flex rounded-lg border border-line bg-ink-900/60 p-0.5">
      {OPTIONS.map((o) => hrefFor ? (
        <Link key={o.mode} href={hrefFor(o.mode)} title={o.title} className={cls(o.mode)}>{o.label}</Link>
      ) : (
        <button
          key={o.mode}
          onClick={() => onChange?.(o.mode)}
          aria-pressed={mode === o.mode}
          title={o.title}
          className={cls(o.mode)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** After switching to the detailed view from one turn: bring that turn's row into view and mark
 *  it for a moment. The table renders its rows with `data-turn` (see `trace-table/rows.tsx`). */
export function revealTurn(traceId: string) {
  const row = Array.from(document.querySelectorAll<HTMLElement>("[data-turn]")).find((r) => r.dataset.turn === traceId);
  if (!row) return;
  row.scrollIntoView({ block: "center", behavior: "smooth" });
  row.dataset.flash = "";
  window.setTimeout(() => delete row.dataset.flash, 1600);
}
