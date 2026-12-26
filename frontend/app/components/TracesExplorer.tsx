"use client";

import clsx from "clsx";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import type { AgentRow, ConvNode, SessionSort } from "../lib/api";
import { DEFAULT_SORT, DEFAULT_VIEW, PRESETS, paramsFromView, queryFromView, viewFromParams, type SortBy, type View } from "../lib/tracesView";
export { DEFAULT_VIEW, paramsFromView, queryFromParams, queryFromView, viewFromParams, type View } from "../lib/tracesView";
import { IconSearch } from "./icons";
import { AgentPicker } from "./AgentPicker";
import { DateRangePicker } from "./DateRangePicker";
import { TraceTable } from "./TraceTable";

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
}: {
  initial: ConvNode[];
  initialTotal?: number;
  initialView?: View;
  pageSize: number;
  hasMore: boolean;
  agents?: AgentRow[]; // the project's registry agents, for the Agent select
}) {
  const router = useRouter();
  const search = useSearchParams();
  const [view, setView] = useState<View>(initialView);
  const [rows, setRows] = useState<ConvNode[]>(initial);
  const [total, setTotal] = useState<number | null>(initialTotal ?? null);
  const [hasMore, setHasMore] = useState(initialHasMore);
  const [loading, setLoading] = useState(false);
  const [qText, setQText] = useState(initialView.q);
  const seq = useRef(0); // the newest request wins; anything older is dropped on arrival

  // Re-seed from the server when the page re-renders (workspace switch, back navigation).
  useEffect(() => {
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
        const countQs = new URLSearchParams(qs);
        countQs.delete("limit");
        countQs.delete("offset");
        const [r, c] = await Promise.all([
          fetch(`/api/sessions?${qs.toString()}`, { cache: "no-store" }),
          replace ? fetch(`/api/sessions/count?${countQs.toString()}`, { cache: "no-store" }) : null,
        ]);
        if (mine !== seq.current) return; // a newer filter change already superseded this
        const data: ConvNode[] = r.ok ? await r.json() : [];
        setRows((prev) => (replace ? data : [...prev, ...data]));
        setHasMore(data.length === limit);
        if (c) {
          const t = c.ok ? ((await c.json()) as { total?: number }).total : null;
          if (mine === seq.current) setTotal(typeof t === "number" ? t : null);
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
      const qs = paramsFromView(next);
      router.replace(qs ? `?${qs}` : "?", { scroll: false });
      void fetchPage(next, 0, true);
    },
    [router, fetchPage],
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
    if (qText === view.q) return;
    const t = setTimeout(() => apply({ ...view, q: qText.trim().slice(0, 200) }), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qText]);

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

  const filtered = view.range.from != null || view.range.to != null || view.agentId !== "" || view.filter !== "all" || view.q !== "";
  const shareUrl = paramsFromView(view);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex rounded-lg bg-ink-700 p-1" role="group" aria-label="Status filter">
          {(["all", "failing", "multi"] as const).map((f) => (
            <button
              key={f}
              onClick={() => apply({ ...view, filter: f })}
              disabled={loading}
              aria-pressed={view.filter === f}
              className={clsx(
                "flex-1 whitespace-nowrap rounded-md px-2 sm:px-3 py-1 text-[13px] font-medium transition-colors disabled:opacity-60",
                view.filter === f ? "bg-ink-600 text-fg shadow-sm" : "text-fg-muted hover:text-fg",
              )}
            >
              {f === "all" ? "All" : f === "failing" ? "Failing" : "Multi-turn"}
            </button>
          ))}
        </div>
        <span className="px-1 text-xs tabular-nums text-fg-muted sm:text-[13px]" aria-live="polite">
          {total == null ? "" : total.toLocaleString("en-US") + (filtered ? " matching" : total === 1 ? " conversation" : " conversations")}
        </span>
        {filtered && (
          <button className="rounded text-xs text-signal hover:underline"
            onClick={() => { setQText(""); apply({ ...DEFAULT_VIEW, sortBy: view.sortBy }); }}>
            Clear filters
          </button>
        )}
        <div className="ml-auto flex w-full flex-wrap items-center gap-2 xl:w-auto xl:flex-1">
          <label className="relative min-w-0 basis-full sm:flex-1 sm:basis-40 xl:ml-auto xl:max-w-64">
            <IconSearch className="pointer-events-none absolute left-3 top-3 h-3.5 w-3.5 text-fg-muted" />
            <input
              type="search"
              value={qText}
              onChange={(e) => setQText(e.target.value)}
              placeholder="Search conversations"
              aria-label="Search conversations"
              title="Search input, answer, model, metadata or agent"
              className="h-9 w-full rounded-lg border border-line-bright bg-ink-800 pl-9 pr-3 text-[13px] text-fg placeholder:text-fg-muted focus:border-signal"
            />
          </label>
          {agents.length > 0 && (
            <div className="min-w-[7rem] flex-1 sm:max-w-44 sm:basis-32">
              <AgentPicker
                agents={agents}
                value={view.agentId}
                onChange={(id) => apply({ ...view, agentId: id })}
                allLabel="All agents"
                ariaLabel="Filter by agent"
                id="traces-agent"
                disabled={loading}
                className="h-9 w-full rounded-lg border border-line-bright bg-ink-800 pl-3 text-[13px] text-fg placeholder:text-fg-muted transition-colors focus:border-signal disabled:opacity-50"
              />
            </div>
          )}
          <DateRangePicker
            preset={view.preset}
            onPreset={applyPreset}
            from={view.preset === "custom" ? view.range.from : null}
            to={view.preset === "custom" ? view.range.to : null}
            disabled={loading}
            onApply={applyCustom}
          />
        </div>
      </div>

      {rows.length === 0 ? (
        <div className="card px-4 py-14 text-center text-sm text-fg-muted">
          {loading ? (
            "Loading…"
          ) : filtered ? (
            "No conversations match. Clear a filter or widen the date range."
          ) : (
            <>
              No traces yet — send one with the SDK or point an OTLP exporter at <code className="text-fg-muted">/v1/traces</code>.
            </>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          <TraceTable conversations={rows} onDeleted={onDeleted} sort={{ ...view.sortBy, onSort, busy: loading }} />
          <div className="flex flex-wrap items-center justify-center gap-3 pt-1">
            {hasMore ? (
              <button
                onClick={() => void fetchPage(view, rows.length, false)}
                disabled={loading}
                className="rounded-lg border border-line bg-ink-800 px-4 py-2 text-[12.5px] font-medium text-fg-muted transition-colors hover:text-fg disabled:opacity-50"
              >
                {loading ? "Loading…" : "Load more"}
              </button>
            ) : null}
            {hasMore && <span className="text-xs text-fg-muted">{rows.length} of {total ?? "?"} loaded</span>}
            {shareUrl && (
              <a href={`?${shareUrl}`} className="text-xs text-fg-muted hover:text-signal" title="This URL reproduces the current view">
                link to this view
              </a>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
