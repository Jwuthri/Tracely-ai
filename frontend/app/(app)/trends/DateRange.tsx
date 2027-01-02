"use client";

import { useRef, useState } from "react";
import { range } from "./range";

export function DateRange({ view, board, start, end, today, fixed }: {
  view: string; board?: string; start: string; end: string; today: string; fixed: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [error, setError] = useState(false);
  return <>
    <button type="button" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}
      className={`rounded-md px-2.5 py-1.5 transition-colors ${fixed ? "bg-ink-600 text-fg" : "text-fg-muted hover:text-fg"}`}>
      Custom
    </button>
    <dialog ref={dialog} aria-labelledby="range-title" onClose={() => setError(false)}
      className="m-auto w-[min(92vw,24rem)] rounded-2xl border border-line-bright bg-ink-800 p-6 text-fg shadow-xl backdrop:bg-black/60">
      <form method="get" action="/trends" className="space-y-4" onSubmit={e => {
        const form = new FormData(e.currentTarget);
        if (!range({ start: String(form.get("start")), end: String(form.get("end")) }, Date.now())) {
          e.preventDefault();
          setError(true);
        }
      }}>
        <input type="hidden" name="view" value={view.toLowerCase()} />
        {board && <input type="hidden" name="board" value={board} />}
        <h2 id="range-title" className="text-lg font-semibold">Custom date range</h2>
        <p className="text-fg-muted">Choose up to 90 days, including both dates in UTC.</p>
        <label className="block">From<input type="date" required name="start" min="1970-01-01" max={today}
          defaultValue={start} className="input mt-1 block w-full" /></label>
        <label className="block">Through<input type="date" required name="end" min="1970-01-01" max={today}
          defaultValue={end} className="input mt-1 block w-full" /></label>
        {error && <p role="alert" className="text-warn">Check the date order and the 90-day limit.</p>}
        <div className="flex justify-end gap-4">
          <button type="button" className="text-fg-muted hover:text-fg" onClick={() => dialog.current?.close()}>Cancel</button>
          <button className="btn-primary" type="submit">Apply range</button>
        </div>
      </form>
    </dialog>
  </>;
}
