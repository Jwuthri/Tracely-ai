"use client";

import Link from "next/link";
import { useEffect, useId, useState } from "react";
import type { Ops, Trends } from "@/app/lib/api";
import type { VersionHistory } from "@/app/lib/trends";
import { detectAnomalies, type Anomaly } from "./anomalies";
import { CopyTrendLink, SavedViews } from "./SavedViews";
import { selectionHref, selectedOffset, type Dimension, type Selection } from "./selection";
import { Investigation } from "./Investigation";
import { Timeline, useMarkers, type Marker } from "./Timeline";
import { dur, tokens, usd } from "@/app/components/ops-format";
import { axis, count, dateLabel, metrics, tracesLink, traceWindow, weeklyChange, type Metric } from "./series";

type Props = { query?: Selection; history?: VersionHistory | null; dates: string[]; now: string; days: number; trends: Trends | null; ops: Ops | null; costs: boolean };

type Line = Pick<Metric, "values" | "format" | "color">;

function paths(m: Line, max: number) {
  const segments: string[][] = [];
  let segment: string[] = [];
  m.values.forEach((v, i) => {
    if (v === null) {
      segment = [];
      return;
    }
    if (!segment.length) segments.push(segment);
    segment.push(`${m.values.length === 1 ? 500 : 1000 * i / (m.values.length - 1)},${200 * (1 - v / max)}`);
  });
  return segments;
}

/** `max` shares one axis between several lines. They are drawn without the area fill. */
export function Plot({ metric, small, max: shared }: { metric: Line; small?: boolean; max?: number }) {
  const id = useId();
  const max = shared ?? axis(metric.values, metric.format);
  const segments = paths(metric, max);
  const color = `rgb(var(--c-${metric.color}))`;
  return (
    <svg viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true"
      className={small ? "hidden h-8 w-1/3 max-w-20 xl:block" : "absolute inset-0 h-full w-full overflow-visible"}>
      <defs>
        <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
          <stop stopColor={color} stopOpacity=".22" />
          <stop offset="1" stopColor={color} stopOpacity=".01" />
        </linearGradient>
      </defs>
      {segments.map((points, i) => {
        const first = points[0].split(",")[0], last = points[points.length - 1].split(",")[0];
        const line = "M" + points.join(" L");
        return (
          <g key={i}>
            {!shared && <path d={`${line} L${last} 200 H${first} Z`} fill={`url(#${id})`} />}
            <path d={points.length === 1 ? line + " h0.01" : line} stroke={color} fill="none" vectorEffect="non-scaling-stroke"
              strokeWidth={small ? 1.5 : points.length === 1 ? 6 : shared ? 2 : 2.5} strokeLinejoin="round" strokeLinecap="round" />
          </g>
        );
      })}
    </svg>
  );
}

export function axisText(metric: Pick<Metric, "format" | "label">, n: number) {
  if (n === 0 && metric.format === dur) return "0ms";
  if (metric.format === usd && n < .04) return "$" + Number(n.toPrecision(3));
  if (metric.label.includes("rate") && n > 0 && n < .1) return Number(n.toPrecision(3)) + "%";
  if (metric.format === count || metric.format === tokens) return tokens(n);
  return metric.format(n);
}

function Chart({ metric, dates, selected, onSelect, markers, anomalies, partial }: {
  partial: boolean[];
  markers: Marker[]; anomalies: Anomaly[];
  metric: Metric; dates: string[]; selected: number | null; onSelect: (day: number | null) => void;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const active = hover ?? selected;
  const last = dates.length - 1;
  const i = active ?? last;
  const val = metric.values[i];
  const change = weeklyChange(metric, i, partial);
  const anomaly = anomalies.find(a => a.day === i);
  const events = markers.filter(m => m.date === dates[i]);
  const eventDates = new Set(markers.map(m => m.date));
  const event = events[0];
  const note = event && ((event.manual ? "Manual" : "Registered") + " · " + event.label +
    (events.length > 1 ? " +" + (events.length - 1) : ""));
  const warning = anomaly && "Anomaly · median " + metric.format(anomaly.baseline);
  function pointerIndex(e: React.MouseEvent<HTMLDivElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    return Math.min(last, Math.max(0, Math.round((e.clientX - box.left) / box.width * last)));
  }
  const max = axis(metric.values, metric.format);
  const color = `rgb(var(--c-${metric.color}))`;
  const x = (n: number) => (last ? 100 * n / last : 50) + "%";
  const label = val === null ? "No traces" : metric.format === tokens ? count(val) : metric.format(val);
  return (
    <div className="pb-12 pl-[4.25rem] pr-6 pt-6 sm:pl-20 sm:pr-10">
      <div className="relative h-48 text-xs tabular-nums text-fg-muted sm:h-60">
        {[0, 1, 2, 3, 4].map(tick => (
          <div key={tick} className="absolute w-full border-t border-dashed border-line-bright/75" style={{ bottom: tick * 25 + "%" }}>
            <span className="absolute right-full mr-3 -translate-y-1/2 whitespace-nowrap">{axisText(metric, max * tick / 4)}</span>
          </div>
        ))}
        {dates.map((date, n) => eventDates.has(date) && (
          <div key={date} aria-hidden="true" style={{ left: x(n) }}
            className={`absolute inset-y-0 border-l border-dashed ${eventDates.size > 12 && n !== active ? "border-transparent" : "border-t_agent/60"}`}>
            <span className="absolute -left-px -top-1 h-2 w-2 -translate-x-1/2 rotate-45 bg-t_agent" />
          </div>
        ))}
        <Plot metric={metric} />
        {anomalies.map(a => (
          <span key={a.day} aria-hidden="true" style={{ left: x(a.day), top: (1 - a.observed / max) * 100 + "%" }}
            className="absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-ink-800 bg-warn" />
        ))}
        {dates.map((date, n) => {
          const ticks = last === 7 ? 7 : 6;
          const pos = last ? Math.round(n * ticks / last) : 0;
          if (Math.round(pos * last / ticks) !== n) return null;
          return (
            <span key={date} style={{ left: x(n) }}
              className={`absolute top-full mt-3 -translate-x-1/2 whitespace-nowrap ${pos % 2 && n !== last ? "hidden sm:block" : ""}`}>
              {dateLabel(date)}
            </span>
          );
        })}
        <div role="slider" tabIndex={0} aria-label={metric.label + " by day, UTC"} aria-valuemin={1} aria-valuemax={dates.length}
          aria-valuenow={i + 1} aria-valuetext={[dates[i], label, change && change + " vs last week", warning, note].filter(Boolean).join(", ")}
          className="absolute inset-0 cursor-crosshair touch-pan-y"
          onPointerMove={e => setHover(pointerIndex(e))}
          onPointerLeave={() => setHover(null)}
          onClick={e => {
            const n = pointerIndex(e);
            onSelect(selected === n ? null : n);
            setHover(null);
          }}
          onKeyDown={e => {
            const keys: Record<string, number | null> = { Home: 0, End: last, ArrowLeft: Math.max(0, i - 1),
              ArrowRight: Math.min(last, i + 1), ArrowDown: Math.max(0, i - 1), ArrowUp: Math.min(last, i + 1), Escape: null };
            if (Object.hasOwn(keys, e.key)) {
              e.preventDefault();
              setHover(null);
              onSelect(keys[e.key]);
            }
          }}>
          {active !== null && (
            <div className="pointer-events-none absolute inset-y-0 border-l border-dashed border-fg-muted" style={{ left: x(i) }}>
              {val !== null && <span className="absolute -left-px h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-ink-800"
                style={{ top: (1 - val / max) * 100 + "%", background: color }} />}
              <div className={`absolute top-1 w-max max-w-[125px] rounded-lg border border-line-bright bg-ink-700 px-3 py-2 shadow-lg ${i > last / 2 ? "right-2" : "left-2"}`}>
                {dateLabel(dates[i])}{partial[i] ? " · Partial" : ""}
                <div className="mt-1 text-sm font-semibold text-fg">{label}</div>
                {metric.counts && val !== null && <div>{count(metric.counts.values[i])} {metric.counts.label.toLowerCase()}</div>}
                {warning && <div className="mt-1 text-warn">{warning}</div>}
                {note && <div className="mt-1 line-clamp-2 break-all text-t_agent">{note}</div>}
                {change && <div className="mt-1 border-t border-line-bright pt-1">{change}<br />vs {dateLabel(dates[i - 7])}</div>}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function Explorer({ history = null, dates, now, days, trends, ops, costs, query = {} }: Props) {
  const series = metrics(dates, trends, ops, costs);
  const since = query.start && query.end ? dates[0] : undefined;
  const bounds = traceWindow(now, days, undefined, since);
  const partial = dates.map(date => Date.parse(date) < Date.parse(bounds.from)
    || Date.parse(date) + 86400000 > Date.parse(bounds.to));
  const [index, setIndex] = useState(() => Math.max(0, series.findIndex(m => m.key === query.metric)));
  const [selected, setSelected] = useState<number | null>(() => {
    const n = dates.indexOf(query.day ?? "");
    return n < 0 || (query.metric && !series.some(m => m.key === query.metric)) ? null : n;
  });
  const [group, setGroup] = useState<Dimension>(query.group === "model" || query.group === "version" ? query.group : "agent");
  const [offset, setOffset] = useState(() => selectedOffset(query.offset));
  const [table, setTable] = useState(false);
  const metric = series[index] ?? series[0];
  const timeline = useMarkers(history, dates);
  const volume = new Map(trends?.daily.map(d => [d.date, d.traces]));
  const opsVolume = new Map(ops?.daily.map(d => [d.date, d.traces]));
  const results = series.map(m => detectAnomalies(m,
    dates.map(date => (m.format === count || m.failing ? volume : opsVolume).get(date) ?? 0), partial));
  const findings = results.flatMap((result, i) => result.anomalies.map(anomaly => ({ metric: series[i], anomaly })))
    .sort((a, b) => b.anomaly.day - a.anomaly.day);
  const peak = Math.max(...metric.values.filter(v => v !== null));
  const selectedDate = selected === null ? undefined : dates[selected];
  const selection = {
    view: trends ? "overview" : costs ? "costs" : "performance", project: history?.project_id,
    days, now, custom: !!since, dates, day: selectedDate, metric: metric.key, group, offset,
  };
  const rolling = !since && !selectedDate && !query.asof;
  const saved = selectionHref(selection, !rolling);
  const snapshot = selectionHref(selection, true);
  // A plain dashboard follows the workspace switcher. Shared links, saved
  // views and open investigations stay pinned to the original workspace.
  const address = query.project || selectedDate ? saved
    : selectionHref({ ...selection, project: undefined }, !rolling);
  useEffect(() => {
    if (location.pathname === "/trends" && history?.project_id && location.pathname + location.search !== address) {
      window.history.replaceState(null, "", address);
    }
  }, [address, history?.project_id]);
  const href = (date?: string) => tracesLink(now, days, date, metric.failing, since);
  const columns = series.flatMap(m => m.counts ? [m, { ...m.counts, format: count }] : [m]);
  const csv = [
    ["UTC date", "Partial day", ...columns.map(m => m.label + (m.format === dur ? " (ms)" : m.format === usd ? " (USD)" : m.label.includes("rate") ? " (%)" : ""))],
    ...dates.map((date, i) => [date, partial[i], ...columns.map(m => m.values[i])]),
  ].map(row => row.join(",")).join("\r\n");

  return (
    <section className="card min-w-0 tabular-nums" aria-label="Daily metrics">
      <div className={`grid rounded-t-xl border-b border-line ${series.length > 1 ? "grid-cols-2" : ""} ${series.length === 4 ? "md:grid-cols-4" : ""}`}>
        {series.map((m, i) => (
          <button type="button" key={m.label} aria-pressed={metric === m} onClick={() => setIndex(i)}
            className={`flex min-w-0 items-center justify-between gap-2 first:rounded-tl-xl last:rounded-tr-xl px-4 py-4 text-left transition-colors sm:px-6 sm:py-5
              ${i % 2 ? "border-l border-line" : i === 2 ? "md:border-l md:border-line" : ""} ${i > 1 ? "border-t border-line md:border-t-0" : ""}
              ${metric === m ? "bg-hilite/[.035]" : "hover:bg-hilite/[.025]"}`}
            style={{ boxShadow: metric === m ? `inset 0 -2px rgb(var(--c-${m.color}))` : undefined }}>
            <span className="min-w-0">
              <span className="block text-[13px] font-medium text-fg-muted">{m.label}</span>
              <strong className="my-1 block truncate font-display text-2xl font-semibold tracking-tight sm:text-[28px]" title={m.format === tokens ? count(m.total) : m.format(m.total)}>{m.format === count && m.total > 999999 ? tokens(m.total) : m.format(m.total)}</strong>
              <span className="block truncate text-xs text-fg-muted" title={m.detail}>{m.detail}</span>
            </span>
            <Plot metric={m} small />
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 pb-1 pt-4 sm:px-6">
        <h2 className="text-sm font-semibold">{metric.label} <span className="ml-1 text-xs font-normal text-fg-muted">Daily · UTC</span></h2>
        <div className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1 text-xs font-medium text-fg-muted sm:gap-x-4">
          <button className="py-1.5 transition-colors hover:text-fg" onClick={() => { setTable(!table); setSelected(null); }}>
            {table ? "Show chart" : "Show table"}
          </button>
          <a className="flex items-center gap-1.5 py-1.5 transition-colors hover:text-fg" download={`trends-${days}d.csv`}
            href={"data:text/csv;charset=utf-8," + encodeURIComponent(csv)}>
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true"><path d="M8 1v9m-4-4 4 4 4-4M2 10v4h12v-4"/></svg>CSV
          </a>
          {history?.project_id && <CopyTrendLink key={snapshot} href={snapshot} />}
          <SavedViews history={history} href={saved} rolling={rolling} />
        </div>
      </div>
      {table ? (
        <div className="my-3 max-h-80 overflow-auto">
          <table className="w-full whitespace-nowrap text-right text-[13px]">
            <thead className="sticky top-0 bg-ink-700 text-fg-muted"><tr>
              <th className="px-5 py-2 text-left font-medium">Date (UTC)</th>
              <th className="px-2 text-left font-medium">Details</th>
              {columns.map(m => <th key={m.label} className="px-5 py-2 font-medium">{m.label}</th>)}
            </tr></thead>
            <tbody>{dates.map((date, i) => (
              <tr key={date} className="border-b border-line">
                <td className="px-5 py-2 text-left"><Link prefetch={false} className="text-signal hover:underline" href={href(date)}>{dateLabel(date)} ↗</Link></td>
                <td className="px-2 text-left"><button type="button" className="text-fg-muted hover:text-signal"
                  aria-label={"Investigate " + dateLabel(date)} onClick={() => { setSelected(i); setTable(false); }}>
                  Investigate
                </button></td>
                {columns.map(m => {
                  const value = m.values[i];
                  return <td key={m.label} className="px-5 py-2">{value === null ? "—" : m.format === tokens ? count(value) : m.format(value)}</td>;
                })}
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <Chart metric={metric} partial={partial} dates={dates} selected={selected} onSelect={setSelected}
        markers={timeline.markers} anomalies={results[series.indexOf(metric)].anomalies} />}
      {selectedDate && (
        <Investigation key={selectedDate + metric.key} metric={metric} date={selectedDate}
          group={group} setGroup={setGroup} offset={offset} setOffset={setOffset}
          range={traceWindow(now, days, selectedDate, since)} project={history?.project_id} markers={timeline.markers}
          close={() => setSelected(null)} />
      )}
      <Timeline dates={dates} selected={selected} timeline={timeline} findings={findings}
        checked={results.reduce((sum, r) => sum + r.checked, 0)}
        focus={(day, target) => {
          if (target) setIndex(series.indexOf(target));
          setTable(false);
          setSelected(day);
        }} />
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-line px-4 py-3 text-[13px] text-fg-muted sm:px-6">
        {selectedDate ? <button onClick={() => setSelected(null)} className="text-fg transition-colors hover:text-signal">Clear {dateLabel(selectedDate)} ×</button> :
          <span>{Number.isFinite(peak) && peak > 0 && <>Peak <b className="font-semibold text-fg">{metric.format(peak)}</b> on {dateLabel(dates[metric.values.indexOf(peak)])} · </>}{partial.some(Boolean) && (since ? "Last day is partial · " : "First and last days are partial · ")}Select a day to investigate</span>}
        <Link prefetch={false} className="font-medium text-signal hover:underline" href={href(selectedDate)}>
          {metric.failing ? "Failing traces" : "View traces"}{selectedDate && " · " + dateLabel(selectedDate)} →
        </Link>
      </div>
    </section>
  );
}
