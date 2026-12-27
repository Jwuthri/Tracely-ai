"use client";

import { useEffect, useRef, useState } from "react";
import { IconCopy } from "@/app/components/icons";
import type { TrendLibrary, VersionHistory } from "@/app/lib/trends";

type Action = { label: string; href: string } | { label: string; date: string } | { remove: string };

// Both the chart and saved views menu are keyed by project on the server.
export function useLibrary(history: VersionHistory | null) {
  const [library, setLibrary] = useState(history?.library);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function update(action: Action) {
    if (!history?.project_id || !library || busy) return false;
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/trends/library", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Expected-Project": history.project_id },
        body: JSON.stringify(action),
      });
      if (!response.ok) {
        setError(response.status === 409 ? "Workspace or library changed. Reload to check the latest entries."
          : response.status === 403 ? "You don’t have permission to change this entry."
          : response.status === 422 ? "Check the entry and the workspace limit."
          : "Couldn’t update the workspace. Try again.");
        return false;
      }
      const data: TrendLibrary = await response.json();
      setLibrary(data);
      return true;
    } catch {
      setError("Couldn’t update the workspace. Check your connection and try again.");
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { library, busy, error, update };
}

export function CopyTrendLink({ href }: { href: string }) {
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(() => setMessage(""), 3000);
    return () => clearTimeout(timer);
  }, [message]);
  return (
    <button type="button" className="flex items-center gap-1.5 py-1.5 hover:text-fg" aria-live="polite"
      title="Copy this time window and selection for a workspace member"
      onClick={async () => {
        const url = new URL(href, location.origin).href;
        try {
          await navigator.clipboard.writeText(url);
          setMessage("Copied");
        } catch {
          window.prompt("Copy this workspace link", url);
        }
      }}>
      <IconCopy aria-hidden className="h-3.5 w-3.5" />
      {message || "Copy link"}
    </button>
  );
}

type Props = { history: VersionHistory | null; href?: string; rolling?: boolean };

export function SavedViews({ history, href, rolling }: Props) {
  const { library, busy, error, update } = useLibrary(history);
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState("");
  const [saved, setSaved] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    function outside(event: MouseEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [open]);
  if (!library || (!href && !library.views.length)) return null;

  return (
    <div ref={root} className="relative text-xs font-medium text-fg-muted" onKeyDown={e => {
      if (open && e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        button.current?.focus();
      }
    }}>
      <button type="button" ref={button} aria-expanded={open} className="py-1.5 hover:text-fg"
        onClick={() => { setOpen(!open); setSaved(""); }}>
        Saved views <span aria-hidden>{open ? "▴" : "▾"}</span>
      </button>
      {open && (
        <section aria-label="Saved views" className={`absolute top-full z-20 mt-1 w-[min(20rem,76vw)] rounded-xl border border-line-bright bg-ink-800 p-4 shadow-xl ${href ? "right-0" : "left-0"}`}>
          <h3 className="text-sm font-semibold text-fg">Workspace views</h3>
          {href && <form className="mt-2" onSubmit={async e => {
            e.preventDefault();
            if (!label.trim()) return;
            setSaved("");
            if (await update({ label: label.trim(), href })) {
              setSaved("Saved to this workspace.");
              setLabel("");
            }
          }}>
            <p className="mb-2 font-normal leading-5">{rolling
              ? "Save this metric and rolling range for your team."
              : "Save this selection and exact UTC window for your team."}</p>
            <div className="flex gap-2">
              <input className="input min-w-0 flex-1" aria-label="View name" placeholder="Name this view"
                maxLength={100} required value={label} disabled={busy} onChange={e => setLabel(e.target.value)} />
              <button type="submit" disabled={busy || !label.trim()} className="btn-primary">Save</button>
            </div>
          </form>}
          {error ? <p role="alert" className="mt-2 text-warn">{error}</p>
            : saved && <p role="status" className="mt-2 text-signal">{saved}</p>}
          {library.views.length > 0 && <ul className="mt-3 max-h-52 overflow-y-auto">
            {library.views.map(v => (
              <li key={v.id} className="flex items-center gap-3 border-t border-line">
                <a href={v.href} className="min-w-0 flex-1 break-words py-3 text-fg hover:text-signal">{v.label}</a>
                {v.can_delete && <button type="button" aria-label={"Remove " + v.label}
                  disabled={busy} className="py-3 hover:text-fg"
                  onClick={() => { setSaved(""); void update({ remove: v.id }); }}>Remove</button>}
              </li>
            ))}
          </ul>}
        </section>
      )}
    </div>
  );
}
