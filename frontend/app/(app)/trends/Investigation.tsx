"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type { Dimension } from "./selection";
import type { Marker } from "./Timeline";
import { count, dateLabel, percent, type Metric } from "./series";

type Point = { value: number | null; n: number };
type Pair = { before: Point; after: Point };
type Row = Pair & { name: string; effect: number | null; example: string | null; prior_example: string | null };
type Report = Pair & { project_id: string; delta: number | null; groups: Record<Dimension, Row[]> };
type GroupProps = { group: Dimension; setGroup: (group: Dimension) => void };
type Props = GroupProps & {
  offset: number; setOffset: (n: number) => void;
  date: string; metric: Metric; project?: string; markers: Marker[];
  range: { from: string; to: string }; close: () => void;
};

function change(metric: Metric, value: number | null) {
  if (value === null) return "—";
  if (Math.abs(value) < 1e-10) return "Unchanged";
  const amount = metric.format(Math.abs(value)).replace("%", " pp");
  return (value > 0 ? "+" : "−") + amount;
}

function Results({ report, metric, date, previous, group, setGroup }: GroupProps & {
  report: Report; metric: Metric; date: string; previous: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const rows = report.groups[group];
  const rate = metric.format === percent;
  const latency = metric.key.startsWith("p");
  const max = Math.max(0, ...rows.map(r => Math.abs(r.effect ?? 0)));
  const display = (p: Point) => p.value === null || !p.n ? "—" : metric.format(p.value);
  const lead = rows[0];
  const delta = report.delta ?? 0;
  const share = !latency && Math.abs(delta) > 1e-10 && lead?.effect ? lead.effect / delta : null;
  const criticalN = metric.key === "p99" ? 100 : 30;
  const summary = !report.after.n ? "No traces in the selected window."
    : !report.before.n ? "No traces in the previous window. Showing current activity."
    : share && share > .01 && share <= 1
      ? <><strong className="font-medium text-fg">{lead.name}</strong> accounts for {percent(share * 100)} of the net {delta > 0 ? "increase" : "decrease"}.</>
      : latency && lead?.effect
        ? <><strong className="font-medium text-fg">{lead.name}</strong> moved {change(metric, lead.effect)}. Group percentiles don’t add up to the overall change.</>
      : latency ? "Compare percentiles within each group. They don’t add up to the overall change."
      : "Changes in opposite directions can offset each other.";
  return (
    <>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
        <div role="status">
          <p className="text-[16px] font-medium text-fg">
            <span className="text-fg-muted">{display(report.before)} → </span>{display(report.after)}
            {report.delta !== null && <span className="ml-2 text-sm text-signal">{change(metric, report.delta)}</span>}
          </p>
          <p className="mt-1 break-words">{summary}</p>
        </div>
        <div role="group" aria-label="Investigate by" className="flex rounded-lg border border-line bg-ink-900 p-1">
          {(["agent", "model", "version"] as const).map(key => (
            <button key={key} type="button" aria-pressed={group === key}
              onClick={() => { setGroup(key); setExpanded(false); }}
              className={`rounded-md px-3 py-1.5 font-medium capitalize ${group === key ? "bg-ink-600 text-fg" : "hover:text-fg"}`}>{key}</button>
          ))}
        </div>
      </div>
      {rows.length > 0 && <>
        <div className="mt-3 hidden grid-cols-[minmax(0,2fr)_1fr_1fr_1fr_6rem] gap-3 pb-1.5 text-right sm:grid">
          <span className="text-left capitalize">{group}</span>
          <span>{dateLabel(previous)}</span><span>{dateLabel(date)}</span>
          <span>{rate ? "Contribution" : "Change"}</span><span>Evidence</span>
        </div>
        <ul className="mt-3 sm:mt-0">
          {rows.slice(0, expanded ? 8 : 4).map((row, i) => {
            const trace = row.example || row.prior_example;
            const example = !row.example ? "Prior" : latency ? "Slowest" : rate ? "Failure"
              : metric.key === "traces" ? "Latest" : "Largest";
            return (
              <li key={i} className="grid grid-cols-3 items-center gap-x-3 gap-y-1 border-t border-line py-2 text-right sm:grid-cols-[minmax(0,2fr)_1fr_1fr_1fr_6rem]">
                <div className="col-span-2 min-w-0 text-left sm:col-span-1">
                  <div className="truncate font-medium text-fg" title={row.name}>{row.name}</div>
                  <p className="text-[11px]">{count(row.before.n)} → {count(row.after.n)} traces</p>
                </div>
                {([row.before, row.after] as const).map((p, j) =>
                  <span key={j} className="text-fg">
                    <span className="block text-[11px] text-fg-muted sm:hidden">{dateLabel(j ? date : previous)}</span>
                    {display(p)}
                  </span>)}
                <span className="text-fg">
                  <span className="block text-[11px] text-fg-muted sm:hidden">{rate ? "Contribution" : "Change"}</span>
                  {change(metric, row.effect)}
                  {max > 0 && row.effect !== null && <span className="ml-auto mt-1 block h-1 rounded-full bg-signal/60"
                    style={{ width: Math.abs(row.effect) / max * 100 + "%" }} />}
                </span>
                <span className="col-start-3 row-start-1 sm:col-start-auto sm:row-start-auto">
                  {trace && <Link prefetch={false} className="text-signal hover:underline"
                    aria-label={example + " trace for " + row.name}
                    href={"/traces/" + encodeURIComponent(trace)}>{example} ↗</Link>}
                </span>
              </li>
            );
          })}
        </ul>
        {rows.length > 4 && <button type="button" className="py-1 text-signal hover:underline"
          onClick={() => setExpanded(!expanded)}>{expanded ? "Show less" : "Show top " + rows.length}</button>}
        <p className="mt-2 text-[11.5px] leading-5">
          {rate && "Contribution compares each group’s affected traces divided by all traces in each window, in percentage points. "}
          {metric.key === "cost" && "Only recorded spend is counted. Missing prices can hide changes. "}
          {group === "model" && "Grouped by whole trace. Traces using several models are grouped together. "}
          {group === "version" && "Only versions of the root agent are considered. "}
          {(rate || latency) && rows.some(r => Math.min(r.before.n, r.after.n) < criticalN) &&
            "Use caution with groups below " + criticalN + " traces in either window."}
        </p>
      </>}
    </>
  );
}

export function Investigation({ metric, date, project, range: { from, to }, markers, close, group, setGroup, offset, setOffset }: Props) {
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const previous = new Date(Date.parse(date) - 86400000 * offset).toISOString().slice(0, 10);
  const events = markers.filter(m => m.date === date || m.date === previous);
  const partial = !from.endsWith("T00:00:00.000Z") || !to.endsWith("T00:00:00.000Z");
  useEffect(() => {
    if (!project) return;
    const controller = new AbortController();
    // Debounce keyboard scrubbing. Hover alone never calls the API.
    const timer = setTimeout(async () => {
      try {
        const params = new URLSearchParams({ metric: metric.key, start: from, end: to });
        if (offset !== 1) params.set("offset", String(offset));
        const res = await fetch("/api/trends/investigation?" + params, {
          headers: { "X-Expected-Project": project }, cache: "no-store", signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (res.status === 409) return setError("Workspace changed. Reload this page.");
        if (!res.ok) throw new Error();
        const data: Report = await res.json();
        if (controller.signal.aborted) return;
        if (data.project_id !== project) return setError("Workspace changed. Reload this page.");
        setReport(data);
      } catch {
        if (!controller.signal.aborted) setError("Couldn’t load this comparison.");
      }
    }, 200);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [project, from, to, metric.key, offset, retry]);

  return (
    <section aria-label="Investigate day" className="border-t border-line bg-hilite/[.02] px-4 py-4 text-xs leading-5 text-fg-muted sm:px-6">
      <div className="flex flex-wrap items-start gap-3">
        <div>
          <h3 className="text-[14px] font-semibold text-fg">What changed · {metric.label}</h3>
          <p>{dateLabel(previous)} → {dateLabel(date)} · {partial
            ? from.slice(11, 16) + "–" + (to.slice(0, 10) !== date ? "24:00" : to.slice(11, 16)) + " UTC each day"
            : "Full days, UTC"}</p>
        </div>
        <label className="ml-auto flex flex-wrap items-center gap-2">
          Compare with
          <input type="date" className="input !w-auto" aria-label="Comparison date (UTC)" value={previous}
            min={new Date(Date.parse(date) - 90 * 86400000).toISOString().slice(0, 10)}
            max={new Date(Date.parse(date) - 86400000).toISOString().slice(0, 10)}
            onChange={e => {
              if (!e.target.validity.valid || !e.target.value) return;
              const days = (Date.parse(date) - e.target.valueAsNumber) / 86400000;
              if (days === offset) return;
              setReport(null);
              setError("");
              setOffset(days);
            }} />
        </label>
        <button type="button" className="px-2 text-lg hover:text-fg" onClick={close} aria-label="Close investigation">×</button>
      </div>
      {!project ? <p role="status">Workspace unavailable. Reload to investigate.</p>
        : error ? <p role="status">{error} <button className="text-signal hover:underline"
          onClick={() => { setError(""); setRetry(retry + 1); }}>Retry</button></p>
        : report ? <Results group={group} setGroup={setGroup} report={report} date={date} previous={previous} metric={metric} />
        : <p className="mt-2" role="status">Comparing traces…</p>}
      {events.length > 0 && <details className="mt-2 border-t border-line pt-2">
        <summary className="cursor-pointer break-words text-t_agent">Nearby deployments · {events.length} · {events[0].label}</summary>
        <p>Registration times can differ from deployment times. Timing alone cannot establish a cause.</p>
        <ul className="max-h-32 overflow-auto">{events.map((e, i) =>
          <li className="break-words" key={i}>{dateLabel(e.date)} · {e.manual ? "Note" : "First registered"} · {e.label}</li>
        )}</ul>
      </details>}
    </section>
  );
}
