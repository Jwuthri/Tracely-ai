"use client";

import { focusHref, useFocusAgent } from "@/app/lib/focusAgent";
import clsx from "clsx";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { IconPlay, IconSearch, IconTrend, IconX } from "./icons";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { primary, secondary, type Destination } from "./workspaceNavigation";

type Result = { type: string; label: string; sub: string; href: string; Icon?: Destination["Icon"] };

const TYPE_CLR: Record<string, string> = {
  trace: "text-signal",
  issue: "text-fail",
  case: "text-t_tool",
  gate: "text-ok",
};

const pages = [
  { label: "Workspace", items: primary },
  ...secondary.flatMap((area) =>
    area.kinds?.map(({ label, items }) => ({ label: `${area.label} · ${label}`, items })) ?? [area]),
].flatMap(({ label: sub, items }) => items.map((item) => ({ ...item, type: "page", sub })));

// Subviews stay out of the unfiltered menu and appear when searched for directly.
const shortcuts = [
  { type: "page", sub: "Activity", label: "Investigate a failure", href: "/findings?tab=investigate&autopilot=1", Icon: IconSearch, keywords: "incident investigator" },
  { type: "page", sub: "Releases", label: "Verify a release", href: "/reliability?tab=release", Icon: IconTrend, keywords: "preflight deployment" },
  { type: "page", sub: "Petri", label: "Judge benchmark lab", href: "/calibration?view=benchmark", Icon: IconTrend, keywords: "bias accuracy" },
  { type: "page", sub: "Activity", label: "Failure clusters", href: "/clusters", Icon: IconSearch, keywords: "grouped failures" },
  { type: "page", sub: "Assurance", label: "Adaptive testing", href: "/assurance?tab=adaptive", Icon: IconTrend, keywords: "red teaming" },
  { type: "page", sub: "Assurance", label: "Policy studio", href: "/assurance?tab=policy", Icon: IconSearch, keywords: "clauses compliance" },
  { type: "page", sub: "Assurance", label: "World simulator", href: "/assurance?tab=world", Icon: IconPlay, keywords: "tool effects" },
  { type: "page", sub: "Trends", label: "Dashboards", href: "/trends?view=dashboards", Icon: IconTrend, keywords: "custom charts metrics reports" },
  { type: "page", sub: "Trends", label: "Compare versions", href: "/trends?view=compare&mode=versions", Icon: IconTrend, keywords: "releases version comparison" },
  { type: "page", sub: "Setup", label: "Explore demo", href: "/demo", Icon: IconPlay, keywords: "sample workspace" },
  { type: "page", sub: "Home", label: "Refund demo · "+incidentDemo.id, href: incidentDemo.home, Icon: IconPlay, keywords: incidentDemo.agent+" duplicate refund" },
];

// Start with one direct destination per area. Typing searches the full catalog.
const suggestions = pages.filter(page => page.sub === "Workspace" ||
  secondary.some(group => group.items[0].href === page.href));

function Search({ close }: { close: () => void }) {
  const router = useRouter();
  const agent = useFocusAgent();
  const [advanced] = useAdvancedMode();
  const input = useRef<HTMLInputElement>(null);
  const selected = useRef<HTMLDivElement>(null);
  const listId = useId();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const [records, setRecords] = useState<Result[]>([]);
  const [status, setStatus] = useState("");
  const query = q.trim();
  const needle = query.toLowerCase();
  // Prefer visible names to aliases, so "judge" opens Judge calibration before Evaluators.
  const candidates = !needle && !advanced ? suggestions : needle.length > 1 ? [...pages, ...shortcuts] : pages;
  const matches = candidates.filter(({ label }) => label.toLowerCase().includes(needle));
  // Prefer a leading match over words in the middle of a label.
  if (needle) matches.sort((a, b) =>
    Number(b.label.toLowerCase().startsWith(needle)) - Number(a.label.toLowerCase().startsWith(needle)));
  if (needle.length > 1) {
    for (const page of candidates) {
      const terms = `${page.sub} ${page.label} ${page.keywords ?? ""} ${page.href}`;
      if (!matches.includes(page) && terms.toLowerCase().includes(needle)) matches.push(page);
    }
  }
  const results: Result[] = [...matches, ...records];

  useEffect(() => { input.current?.focus(); }, []);
  useEffect(() => {
    selected.current?.scrollIntoView({ block: "nearest" });
  }, [active, query]);

  useEffect(() => {
    if (query.length < 2) return;
    const controller = new AbortController();
    const { signal } = controller;
    const timer = setTimeout(async () => {
      try {
        const response = await fetch(`/api/search?q=${encodeURIComponent(query)}`, { signal });
        if (!response.ok) throw new Error();
        const rows = await response.json();
        if (!Array.isArray(rows)) throw new Error();
        if (!signal.aborted) {
          setRecords(rows);
          setStatus("");
        }
      } catch {
        if (!signal.aborted) setStatus("Couldn’t search records. Try again.");
      }
    }, 150);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  function go(result?: Result) {
    if (!result) return;
    close();
    router.push(result.type === "page" ? focusHref(result.href, agent) : result.href);
  }

  return (
    <div className="flex max-h-[75dvh] flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-line pl-4 pr-1">
        <IconSearch aria-hidden className="h-4 w-4 shrink-0 text-fg-muted" />
        <input
          ref={input}
          role="combobox"
          aria-label="Search workspace"
          aria-autocomplete="list"
          aria-expanded="true"
          aria-controls={listId}
          aria-activedescendant={results[active] ? `${listId}-${active}` : undefined}
          autoComplete="off"
          value={q}
          onChange={(e) => {
            const value = e.target.value;
            setQ(value);
            if (value.trim() === query) return;
            setActive(0);
            setRecords([]);
            setStatus(value.trim().length >= 2 ? "Searching records…" : "");
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              const step = e.key === "ArrowDown" ? 1 : -1;
              if (results.length) setActive((i) => (i + step + results.length) % results.length);
            } else if (e.key === "Enter") {
              e.preventDefault();
              go(results[active]);
            }
          }}
          placeholder="Find a task, page or record"
          className="my-1 min-w-0 flex-1 rounded bg-transparent py-2 text-base text-fg placeholder:text-fg-faint sm:text-sm"
        />
        <button type="button" onClick={close} aria-label="Close search" className="rounded-lg p-3 text-fg-muted hover:bg-ink-700 hover:text-fg">
          <IconX aria-hidden className="h-5 w-5" />
        </button>
      </div>
      <div id={listId} role="listbox" aria-label="Workspace results" className="max-h-[55dvh] overflow-y-auto overscroll-contain p-1.5">
        {results.map((result, i) => (
          <div
            key={result.href}
            id={`${listId}-${i}`}
            role="option"
            aria-selected={active === i}
            ref={active === i ? selected : undefined}
            onMouseMove={() => setActive(i)}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => go(result)}
            className={clsx("flex min-h-11 cursor-pointer items-center gap-3 rounded-lg px-3 sm:min-h-10",
              active === i && "bg-signal/10")}
          >
            {result.Icon ? (
              <result.Icon aria-hidden className={clsx("h-4 w-4 shrink-0", active === i ? "text-signal" : "text-fg-muted")} />
            ) : (
              <span className={clsx("w-12 shrink-0 font-mono text-[10px] uppercase tracking-wider", TYPE_CLR[result.type])}>
                {result.type}
              </span>
            )}
            <span className="min-w-0 flex-1 truncate text-sm text-fg">{result.label}</span>
            <span className="max-w-[35%] truncate text-xs text-fg-muted">{result.sub}</span>
          </div>
        ))}
      </div>
      <div role="status" className="shrink-0 px-4 py-3 text-center text-xs text-fg-muted empty:hidden">
        {status || (!results.length && (query.length < 2 ? "Type at least 2 characters to search records." : "No matches."))}
      </div>
      <div className="hidden shrink-0 border-t border-line px-4 py-2 font-mono text-[11px] text-fg-muted sm:block">
        ↑↓ navigate · ↵ open · esc close
      </div>
    </div>
  );
}

export function CommandPalette() {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const path = usePathname();

  useEffect(() => {
    const modal = dialog.current!;
    const show = () => {
      modal.showModal();
      setOpen(true);
    };
    function onKey(e: KeyboardEvent) {
      if (e.defaultPrevented || e.isComposing || e.altKey || e.shiftKey) return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (e.repeat) return;
        if (modal.open) modal.close();
        else show();
      }
    }
    window.addEventListener("keydown", onKey);
    window.addEventListener("tracely:cmdk", show);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("tracely:cmdk", show);
    };
  }, []);

  useEffect(() => { dialog.current?.close(); }, [path]);

  return (
    <dialog
      ref={dialog}
      aria-label="Search workspace"
      onClose={() => setOpen(false)}
      onClick={(e) => { if (e.target === e.currentTarget) dialog.current?.close(); }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !e.nativeEvent.isComposing) {
          e.stopPropagation();
          e.preventDefault();
          dialog.current?.close();
        }
      }}
      className="mx-auto mt-[6dvh] w-[calc(100%-1.5rem)] max-w-xl overflow-hidden rounded-xl border border-line bg-ink-800 p-0 text-fg shadow-glow backdrop:bg-black/50 backdrop:backdrop-blur-sm sm:mt-[12dvh]"
    >
      {open && <Search close={() => dialog.current?.close()} />}
    </dialog>
  );
}
