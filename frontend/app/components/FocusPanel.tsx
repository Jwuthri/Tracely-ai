"use client";

import { useLayoutEffect, useRef, type ReactNode } from "react";
import { IconX } from "./icons";

// Mount only while open. The native modal keeps keyboard focus inside and
// returns it to the trigger on dismissal.
export function FocusPanel({ title, close, children }: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} aria-label={title}
    onCancel={e => { e.preventDefault(); close(); }}
    onKeyDown={e => { if (e.key === "Escape") e.stopPropagation(); }}
    onClick={e => { if (e.target === e.currentTarget) close(); }}
    className="m-0 ml-auto h-dvh max-h-none w-full max-w-md overscroll-contain border-l border-line bg-ink-900 p-0 text-fg shadow-xl backdrop:bg-black/50">
    <div className="min-h-full p-5 sm:p-6">
      <header className="mb-5 flex items-start justify-between gap-4">
        <h2 className="pt-1.5 font-display text-xl font-bold tracking-tight [overflow-wrap:anywhere]">{title}</h2>
        <button type="button" aria-label="Close panel" className="shrink-0 rounded-lg p-3 text-fg-muted hover:bg-ink-700 hover:text-fg" onClick={close}>
          <IconX aria-hidden className="size-5"/>
        </button>
      </header>
      {children}
    </div>
  </dialog>;
}
