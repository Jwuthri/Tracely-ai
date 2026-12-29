"use client";

import { useRememberAgent } from "@/app/lib/focusAgent";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import clsx from "clsx";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import type { AgentRow, ConvNode, SessionSort } from "../lib/api";
import { AdvancedFilters, FilterChips, SavedSearches } from "./TraceSearchTools";
import { appendFilters, DEFAULT_SORT, DEFAULT_VIEW, PRESETS, paramsFromView, queryFromView, viewFromParams, type SortBy, type View } from "../lib/tracesView";
export { DEFAULT_VIEW, paramsFromView, queryFromParams, queryFromView, viewFromParams, type View } from "../lib/tracesView";
import { IconCheck, IconCopy, IconGrid, IconSearch } from "./icons";
import { AgentPicker } from "./AgentPicker";
import { DateRangePicker } from "./DateRangePicker";
import { TraceTable } from "./TraceTable";
import { PageHeader } from "./PageHeader";
import { InvestigationList } from "./trace-table/InvestigationList";
import { FilterIcon, TextGlyph } from "./trace-table/icons";

const orders: (SortBy & { label: string })[] = [
  { sort: "recent", order: "desc", label: "Last active" },
  { sort: "recent", order: "asc", label: "Least recent" },
  { sort: "started", order: "desc", label: "Newest first" },
  { sort: "started", order: "asc", label: "Oldest first" },
  { sort: "duration", order: "desc", label: "Longest first" },
  { sort: "duration", order: "asc", label: "Shortest first" },
  { sort: "tokens", order: "desc", label: "Most tokens" },
  { sort: "tokens", order: "asc", label: "Fewest tokens" },
];

function viewHref(view: View, table: boolean) {
  const params = new URLSearchParams(paramsFromView(view));
  if (table) params.set("layout", "table");
  return params.size ? `/traces?${params}` : "/traces";
}

function CopyView({ href }: { href: string }) {
  const [state, setState] = useState<"idle" | "copied" | "error">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 2500);
    return () => clearTimeout(timer);
  }, [state]);
  return (
    <button
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(new URL(href, window.location.origin).href);
          setState("copied");
        } catch {
          setState("error");
        }
      }}
      aria-live="polite"
      className="inline-flex min-h-10 items-center gap-1.5 rounded-lg px-2 text-xs font-medium text-fg-muted transition-colors hover:bg-ink-700 hover:text-fg"
    >
      {state === "copied" ? <IconCheck className="h-4 w-4 text-ok" /> : <IconCopy className="h-4 w-4" />}
      {state === "copied" ? "Copied" : state === "error" ? "Copy the address bar URL" : "Copy link"}
    </button>
  );
}

// The /traces landing: every filter — time range, agent, sort, status, multi-turn, text — is a
// server query over the whole thread set, never a pass over the rows on screen, so a match past
// the loaded page is found and the count, the empty state and the pages describe one result set.
// The view lives in the URL (shareable); responses are sequenced so a slow older query can never
// overwrite a newer one.
export function TracesExplorer({
  initial,
  initialTotal,
  initialView = DEFAULT_VIEW,
  pageSize,
  hasMore: initialHasMore,
  agents = [],
  searchScope,
}: {
  initial: ConvNode[];
  searchScope?: string;
  initialTotal?: number;
  initialView?: View;
  pageSize: number;
  hasMore: boolean;
  agents?: AgentRow[]; // the project's registry agents, for the Agent select
}) {
  const search = useSearchParams();
  const remember = useRememberAgent();
  const [advancedMode] = useAdvancedMode();
  function changeAgent(id:string) {
    const selected = agents.find(a => a.id === id);
    remember(selected ? {slug:selected.slug, id:selected.id} : null);
    apply({...view,agentId:id});
  }
  const table = search.get("layout") === "table";
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [error, setError] = useState<"query" | "more" | null>(null);
  const [view, setView] = useState<View>(initialView);
  const [rows, setRows] = useState<ConvNode[]>(initial);
  const [total, setTotal] = useState<number | null>(initialTotal ?? null);
  const [hasMore, setHasMore] = useState(initialHasMore);
  const [loading, setLoading] = useState(false);
  const [qText, setQText] = useState(initialView.q);
  const seq = useRef(0); // the newest request wins; anything older is dropped on arrival

  // Re-seed from the server when the page re-renders (workspace switch, back navigation).
  useEffect(() => {
    seq.current++;
    setLoading(false);
    setError(null);
    setRows(initial);
    setHasMore(initialHasMore);
    setTotal(initialTotal ?? null);
    setView(initialView);
    setQText(initialView.q);
  }, [initial, initialHasMore, initialTotal, initialView]);

  const fetchPage = useCallback(
    async (v: View, offset: number, replace: boolean, limit = pageSize) => {
      const mine = ++seq.current;
      setLoading(true);
      setError(null);
      try {
        const q = queryFromView(v);
        const qs = new URLSearchParams({ limit: String(limit), offset: String(offset) });
        if (q.from) qs.set("from", q.from);
        if (q.to) qs.set("to", q.to);
        if (q.agent) qs.set("agent", q.agent);
        if (q.sort !== DEFAULT_SORT.sort || q.order !== DEFAULT_SORT.order) {
          qs.set("sort", q.sort!);
          qs.set("order", q.order!);
        }
        if (q.failing) qs.set("failing", "true");
        if (q.multi) qs.set("multi", "true");
        if (q.q) qs.set("q", q.q);
        appendFilters(qs, q);
        const countQs = new URLSearchParams(qs);
        countQs.delete("limit");
        countQs.delete("offset");
        const [r, c] = await Promise.all([
          fetch(`/api/sessions?${qs.toString()}`, { cache: "no-store" }),
          replace ? fetch(`/api/sessions/count?${countQs.toString()}`, { cache: "no-store" }) : null,
        ]);
        if (mine !== seq.current) return; // a newer filter change already superseded this
        if (!r.ok) throw new Error("Query failed");
        const data: ConvNode[] = await r.json();
        if (mine !== seq.current) return;
        setRows((prev) => (replace ? data : [...prev, ...data]));
        setHasMore(data.length === limit);
        if (c) {
          const t = c.ok ? ((await c.json()) as { total?: number }).total : null;
          if (mine === seq.current) setTotal(typeof t === "number" ? t : null);
        }
      } catch {
        if (mine !== seq.current) return;
        setError(replace ? "query" : "more");
        if (replace) {
          setRows([]);
          setTotal(null);
        }
      } finally {
        if (mine === seq.current) setLoading(false);
      }
    },
    [pageSize],
  );

  // One entry point for every view change: state, URL (replace — filters are not history), query.
  const apply = useCallback(
    (next: View) => {
      setView(next);
      // Keep Next's search params in sync without a second, competing server render.
      window.history.replaceState(null, "", viewHref(next, table));
      void fetchPage(next, 0, true);
    },
    [table, fetchPage],
  );

  // Browser back/forward changes the URL underneath us: follow it.
  useEffect(() => {
    const fromUrl = viewFromParams(Object.fromEntries(search.entries()));
    if (paramsFromView(fromUrl) !== paramsFromView(view)) {
      setView(fromUrl);
      setQText(fromUrl.q);
      void fetchPage(fromUrl, 0, true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  // Text filter: debounced, then a server query like every other filter.
  useEffect(() => {
    if (qText === view.q || qText.trim() === view.q) return;
    const t = setTimeout(() => apply({ ...view, q: qText.trim().slice(0, 200) }), 300);
    return () => clearTimeout(t);
  }, [qText, view, apply]);

  // After a delete: drop the rows immediately, then re-read the same-sized window so the freed
  // slots refill with the threads that were below the fold.
  const onDeleted = useCallback(
    (threads: string[]) => {
      setRows((prev) => prev.filter((r) => !threads.includes(r.thread)));
      void fetchPage(view, 0, true, Math.max(pageSize, rows.length - threads.length));
    },
    [fetchPage, view, pageSize, rows.length],
  );

  const onSort = useCallback(
    (key: SessionSort) => {
      const next: SortBy =
        key === view.sortBy.sort
          ? { sort: key, order: view.sortBy.order === "desc" ? "asc" : "desc" }
          : { sort: key, order: "desc" };
      apply({ ...view, sortBy: next });
    },
    [apply, view],
  );

  function applyPreset(p: (typeof PRESETS)[number]) {
    apply({
      ...view,
      preset: p.key,
      range: { from: p.hours == null ? null : new Date(Date.now() - p.hours * 3_600_000).toISOString(), to: null },
    });
  }

  function applyCustom(from: string | null, to: string | null) {
    if (!from && !to) return applyPreset(PRESETS[0]);
    apply({ ...view, preset: "custom", range: { from, to } });
  }

  const rangeActive = view.range.from != null || view.range.to != null;
  const { grade, model, meta_key, min_latency_ms, max_latency_ms, min_cost_usd, max_cost_usd } = view.advanced ?? {};
  const extra = [rangeActive, view.agentId, grade, model, meta_key, min_latency_ms || max_latency_ms,
    min_cost_usd || max_cost_usd].filter(Boolean).length;
  const activeShortcut = view.filter === "all" && grade ? null : view.filter;
  const filtered = extra > 0 || view.filter !== "all" || view.q !== "";
  const href = viewHref(view, table);
  const dateLabel = (iso: string | null) => iso && new Date(iso).toLocaleDateString();
  const more = hasMore && (total == null || rows.length < total);

  return (
    <div className="min-w-0 space-y-4">
      <PageHeader title={advancedMode?"Traces":"Activity"} docs="/product/traces">
        {(advancedMode || filtersOpen) && <div className="flex flex-wrap items-center gap-1">
          {advancedMode && <Link className="inline-flex min-h-10 items-center px-2 text-xs font-medium text-signal hover:underline" href="/near-misses">Near misses →</Link>}
          {searchScope && <SavedSearches key={searchScope} scope={searchScope} href={href} />}
          <CopyView href={href} key={href} />
        </div>}
      </PageHeader>

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex w-full rounded-lg bg-ink-700 p-1 sm:w-auto" role="group" aria-label="Status filter">
          {(["all", "failing", "multi"] as const).map((f) => (
            <button
              key={f}
              onClick={() => {
                const advanced = { ...view.advanced };
                if (f !== "multi") delete advanced.grade;
                apply({ ...view, filter: f, advanced });
              }}
              aria-pressed={activeShortcut === f}
              className={clsx(
                "flex min-h-9 flex-1 items-center justify-center gap-1.5 whitespace-nowrap rounded-md px-3 text-[13px] font-medium transition-colors sm:min-h-8",
                activeShortcut === f ? "bg-ink-600 text-fg shadow-sm" : "text-fg-muted hover:text-fg",
              )}
            >
              {f === "failing" && <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-fail" />}
              {f === "all" ? "All" : f === "failing" ? "Failing" : "Multi-turn"}
            </button>
          ))}
        </div>
        <label className="relative min-w-0 flex-1 sm:ml-auto sm:max-w-sm">
          <IconSearch className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-fg-muted" />
          <input
            type="search"
            value={qText}
            maxLength={200}
            onChange={(e) => setQText(e.target.value)}
            placeholder="Search conversations"
            aria-label="Search conversations"
            title="Search input, answer, model, metadata or agent"
            className="h-10 w-full rounded-lg border border-line-bright bg-ink-800 pl-9 pr-3 text-base text-fg placeholder:text-fg-muted focus:border-signal sm:text-[13px]"
          />
        </label>
        <button
          aria-expanded={filtersOpen}
          aria-controls="trace-filters"
          onClick={() => setFiltersOpen(!filtersOpen)}
          className="inline-flex h-10 items-center gap-2 rounded-lg border border-line-bright bg-ink-800 px-3 text-[13px] text-fg-muted transition-colors hover:text-fg aria-expanded:bg-ink-700"
        >
          <FilterIcon className="h-4 w-4" />
          Filters
          {extra > 0 && <span className="font-medium text-signal">{extra}</span>}
        </button>
      </div>

      <div id="trace-filters" hidden={!filtersOpen}>
        <div className="flex flex-wrap items-center justify-end gap-2">
          {agents.length > 0 && (
            <div className="min-w-[8rem] flex-1 sm:max-w-60">
              <AgentPicker
                agents={agents}
                value={view.agentId}
                onChange={changeAgent}
                allLabel="All agents"
                ariaLabel="Filter by agent"
                id="traces-agent"
                className="h-9 w-full rounded-lg border border-line-bright bg-ink-800 pl-3 text-base text-fg placeholder:text-fg-muted focus:border-signal sm:text-[13px]"
              />
            </div>
          )}
          <DateRangePicker
            preset={view.preset}
            onPreset={applyPreset}
            from={view.preset === "custom" ? view.range.from : null}
            to={view.preset === "custom" ? view.range.to : null}
            onApply={applyCustom}
          />
        </div>
        {filtersOpen && <AdvancedFilters key={JSON.stringify([searchScope, view.advanced, view.filter])} view={view}
          onApply={(next) => { apply(next); setFiltersOpen(false); }} />}
      </div>

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 sm:gap-x-3">
          <span className="text-xs tabular-nums text-fg-muted sm:text-[13px]" role="status">
            {loading ? "Loading…" : total == null ? "" : total.toLocaleString("en-US") + (filtered ? " matching" : total === 1 ? " conversation" : " conversations")}
          </span>
          {!filtersOpen && view.agentId && (
            <button className="max-w-44 truncate rounded-md bg-ink-700 px-2 py-1 text-xs text-fg hover:text-signal"
              onClick={() => changeAgent("")} title="Remove agent filter">
              {agents.find((a) => a.id === view.agentId)?.slug || view.agentId} ×
            </button>
          )}
          {!filtersOpen && rangeActive && (
            <button className="rounded-md bg-ink-700 px-2 py-1 text-xs text-fg hover:text-signal"
              onClick={() => applyPreset(PRESETS[0])} title="Remove date filter" suppressHydrationWarning>
              {view.preset === "custom" ? [dateLabel(view.range.from) || "Start", dateLabel(view.range.to) || "Now"].join(" – ") : view.preset} ×
            </button>
          )}
          {!filtersOpen && <FilterChips view={view} onApply={apply} />}
          {filtered && (
            <button className="min-h-8 rounded text-xs text-signal hover:underline"
              onClick={() => { if (view.agentId) remember(null); setQText(""); apply({ ...DEFAULT_VIEW, sortBy: view.sortBy }); }}>
              Clear filters
            </button>
          )}
          <div className="ml-auto flex items-center gap-2">
            <select aria-label="Sort conversations" className="min-h-10 cursor-pointer rounded-lg border border-transparent bg-transparent text-xs text-fg-muted hover:text-fg sm:min-h-8"
              value={view.sortBy.sort + "-" + view.sortBy.order}
              onChange={(e) => {
                const next = orders.find((o) => o.sort + "-" + o.order === e.target.value);
                if (next) apply({ ...view, sortBy: { sort: next.sort, order: next.order } });
              }}>
              {orders.map(({ sort, order, label }) => (
                <option key={label} value={sort + "-" + order} className="bg-ink-800">{label}</option>
              ))}
            </select>
            {(advancedMode || table || filtersOpen) && <div role="group" aria-label="Results layout" className="flex rounded-lg border border-line bg-ink-800 p-0.5">
              {(["List", "Table"] as const).map((label) => (
                <button key={label}
                  aria-pressed={table === (label === "Table")}
                  title={label === "Table" ? "Custom columns, evaluations and bulk actions" : "Investigate conversations"}
                  onClick={() => window.history.replaceState(null, "", viewHref(view, label === "Table"))}
                  className="flex min-h-10 min-w-11 items-center justify-center gap-1.5 rounded-md px-2 sm:min-w-0 sm:px-2.5 text-xs font-medium text-fg-muted transition-colors hover:text-fg aria-pressed:bg-ink-600 aria-pressed:text-fg sm:min-h-7">
                  {label === "Table" ? <IconGrid className="hidden h-3.5 w-3.5 sm:block" /> : <TextGlyph className="hidden h-3.5 w-3.5 sm:block" />}
                  {label}
                </button>
              ))}
            </div>}
          </div>
        </div>

        {error === "query" ? (
          <div role="alert" className="card px-4 py-12 text-center text-sm">
            Could not load conversations. <button className="text-signal hover:underline" onClick={() => void fetchPage(view, 0, true)}>Try again</button>
          </div>
        ) : rows.length === 0 ? (
          <div className="card px-4 py-14 text-center text-sm text-fg-muted">
            {loading ? "Loading…" : filtered ? "No conversations match. Clear a filter or widen the date range." : (
              <>No traces yet. Send one with the SDK or point an OTLP exporter at <code>/v1/traces</code>.</>
            )}
          </div>
        ) : table ? (
          <TraceTable conversations={rows} onDeleted={onDeleted} sort={{ ...view.sortBy, onSort, busy: loading }} />
        ) : (
          <InvestigationList conversations={rows} />
        )}
      </div>
      {more && rows.length > 0 && (
        <div className="flex flex-wrap items-center justify-center gap-3 text-xs text-fg-muted">
          {error === "more" && <span role="alert">Could not load more conversations.</span>}
          <button onClick={() => void fetchPage(view, rows.length, false)} disabled={loading}
            className="rounded-lg border border-line bg-ink-800 px-4 py-2.5 font-medium transition-colors hover:text-fg disabled:opacity-50">
            {loading ? "Loading…" : error === "more" ? "Try again" : "Load more"}
          </button>
          <span>{rows.length} of {total ?? "?"} loaded</span>
        </div>
      )}
    </div>
  );
}
