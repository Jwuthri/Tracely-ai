"use client";

import { useEffect, useState, type ReactNode } from "react";
import { dur, tokens, usd } from "@/app/components/ops-format";
import { ask, dimensionLabel, filterLabel, MEASURES, type Answer, type Cell, type Chart, type Filter, type Series } from "@/app/lib/metrics";
import { SortableTable } from "./Breakdown";
import { axisText, Plot } from "./Explorer";
import { axis, count, dateLabel, percent } from "./series";

const SLOTS = 8;
const OTHER = "fg-faint";
const score = (n: number) => String(Number(n.toFixed(3)));
const FORMATS: Record<string, (n: number) => string> = { count, ratio: percent, ms: dur, tokens, usd, score };

export const seriesName = (s: Series, hidden: number) =>
  s.other ? `Other (${count(hidden)})` : s.group.map(g => g.label).join(" · ");

/** A series keeps its colour while the chart is open, so a filter never repaints the ones that stay. */
export function paint(before: Record<string, string>, names: string[]) {
  const colors: Record<string, string> = {};
  for (const name of names) if (before[name]) colors[name] = before[name];
  const free = Array.from({ length: SLOTS }, (_, i) => `s${i + 1}`).filter(c => !Object.values(colors).includes(c));
  for (const name of names) colors[name] ??= free.shift() ?? OTHER;
  return colors;
}

type Loaded = { answer: Answer; colors: Record<string, string> };

export function MetricChart({ chart, filters, range, project, actions }: {
  chart: Chart; filters: Filter[]; range: { start: string; end: string }; project: string; actions?: ReactNode;
}) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState("");
  const [asked, setAsked] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [table, setTable] = useState(false);
  const request = JSON.stringify({ ...chart.query, filters: [...filters, ...(chart.query.filters ?? [])] });
  const wanted = [request, range.start, range.end, project, attempt].join();

  useEffect(() => {
    const stop = new AbortController();
    ask(JSON.parse(request), { start: range.start, end: range.end }, project, stop.signal).then(answer => {
      if (stop.signal.aborted) return;
      setLoaded(before => ({ answer, colors: paint(before?.colors ?? {},
        answer.series.filter(s => !s.other).map(s => seriesName(s, 0))) }));
      setError("");
      setAsked(wanted);
    }, (e: Error) => {
      if (stop.signal.aborted) return;
      setError(e.message || "Couldn’t load this chart.");
      setAsked(wanted);
    });
    return () => stop.abort();
  }, [request, range.start, range.end, project, wanted]);

  const loading = asked !== wanted;
  const answer = loaded?.answer;
  const plotted = chart.type === "line" || chart.type === "bar";
  // While a changed chart loads, the old answer may have a different shape from the new chart.
  const fits = answer && (chart.type === "number" ? !answer.series[0]?.group.length && answer.bucket === "none"
    : chart.type === "table" ? answer.bucket === "none" : chart.type === "line" ? answer.bucket !== "none" : true);
  return (
    <section className="card flex h-full min-w-0 flex-col" aria-label={chart.title} aria-busy={loading}>
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4 pt-3.5">
        <h3 className="min-w-0 truncate text-[13px] font-medium text-fg-muted" title={chart.title}>{chart.title}</h3>
        <div className="ml-auto flex items-center gap-1 text-xs text-fg-muted">
          {plotted && !!answer?.total.samples && !error && (
            <button type="button" className="py-1 hover:text-fg" onClick={() => setTable(!table)}
              aria-label={`${table ? "Show chart" : "Show table"}: ${chart.title}`}>{table ? "Chart" : "Table"}</button>
          )}
          {actions}
        </div>
      </div>
      <div className={`flex min-h-0 flex-1 flex-col transition-opacity ${loading && loaded ? "opacity-50" : ""}`}>
        {error && !loading ? (
          <p role="alert" className="px-4 pb-4 pt-2 text-[13px] text-warn">
            {error} <button type="button" className="text-signal hover:underline" onClick={() => setAttempt(attempt + 1)}>Try again</button>
          </p>
        ) : !answer || !fits ? (
          <p role="status" className={`px-4 pb-4 pt-2 text-[13px] text-fg-muted ${chart.type === "number" ? "" : "min-h-56"}`}>Loading…</p>
        ) : !answer.total.samples ? (
          <p className={`px-4 pb-4 pt-2 text-[13px] text-fg-muted ${chart.type === "number" ? "" : "min-h-56"}`}>No matching data in this range.</p>
        ) : (
          <>
            <Body chart={chart} loaded={loaded!} table={table} />
            <Notes answer={answer} chart={chart} />
          </>
        )}
      </div>
    </section>
  );
}

function view(answer: Answer) {
  const format = FORMATS[answer.unit] ?? score;
  // Rates travel as fractions. The shared axis and labels work in percent.
  const scale = (n: number | null) => n === null ? null : answer.unit === "ratio" ? n * 100 : n;
  const text = (cell: Cell, blank = "—") => cell.value === null ? (cell.unpriced ? "Unpriced" : blank) : format(scale(cell.value)!);
  return { format, scale, text };
}

function Body({ chart, loaded: { answer, colors }, table }: { chart: Chart; loaded: Loaded; table: boolean }) {
  const { format, scale, text } = view(answer);
  const samples = MEASURES[answer.measure].of;
  const name = (s: Series) => seriesName(s, answer.groups.in_other);
  if (chart.type === "number") return (
    <p className="px-4 pb-1 pt-1">
      <strong className="block truncate font-display text-[28px] font-semibold tracking-tight">{text(answer.total)}</strong>
      <span className="text-xs text-fg-muted">{count(answer.total.samples)} {samples}</span>
    </p>
  );
  if (answer.bucket === "none" && (chart.type === "table" || table)) return (
    <div className="mt-3">
      <SortableTable title={chart.title} initial={1} formats={[format, count]}
        headers={[chart.query.group_by?.map(dimensionLabel).join(" · ") || "Group", MEASURES[answer.measure].label, samples[0].toUpperCase() + samples.slice(1)]}
        rows={answer.series.map(s => [name(s), scale(s.value), s.samples])} />
    </div>
  );
  if (answer.bucket === "none") {
    const top = Math.max(0, ...answer.series.map(s => s.value ?? 0));
    const rows = [...answer.series].sort((a, b) => Number(a.other) - Number(b.other) || (b.value ?? -1) - (a.value ?? -1));
    return (
      <ul className="max-h-80 space-y-2.5 overflow-auto px-4 pb-2 pt-3 text-[13px]" aria-label={chart.title}>
        {rows.map(s => (
          <li key={s.other ? "other" : JSON.stringify(s.group)} title={`${name(s)}: ${text(s)} · ${count(s.samples)} ${samples}`}>
            <div className="flex items-baseline justify-between gap-3">
              <span className="truncate">{name(s)}</span><span className="tabular-nums text-fg-muted">{text(s)}</span>
            </div>
            <div aria-hidden className="mt-1 h-2 rounded-r" style={{ width: `${top > 0 ? 100 * (s.value ?? 0) / top : 0}%`,
              minWidth: s.value ? 2 : 0, background: `rgb(var(--c-${s.other ? OTHER : "s1"}))` }} />
          </li>
        ))}
      </ul>
    );
  }
  const lines = answer.series.map(s => ({
    name: s.other || s.group.length ? name(s) : MEASURES[answer.measure].label,
    color: s.other ? OTHER : s.group.length ? colors[seriesName(s, 0)] ?? OTHER : "s1",
    values: s.points.map(p => scale(p.value)), cells: s.points,
  }));
  if (table) return (
    <div className="mt-3 max-h-80 overflow-auto">
      <table aria-label={chart.title} className="w-full whitespace-nowrap text-right text-[13px] tabular-nums">
        <thead className="sticky top-0 border-y border-line bg-ink-900 text-fg-muted"><tr>
          <th scope="col" className="px-4 py-2.5 text-left font-medium">{answer.bucket === "week" ? "Week of" : "Time"} (UTC)</th>
          {lines.map(l => <th key={l.name} scope="col" className="px-4 font-medium">{l.name}</th>)}
        </tr></thead>
        <tbody>{answer.buckets.map((b, i) => (
          <tr key={b.at} className="border-b border-line last:border-0">
            <th scope="row" className="px-4 py-2 text-left font-normal">{when(b.at, answer.bucket)}{b.partial && " · Partial"}</th>
            {lines.map(l => <td key={l.name} className="px-4">{text(l.cells[i])}</td>)}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
  return <TimePlot title={chart.title} answer={answer} lines={lines} bars={chart.type === "bar"} format={format} text={text} />;
}

const when = (at: string, bucket: string) => bucket === "hour" ? `${dateLabel(at)}, ${new Date(at).toISOString().slice(11, 16)}` : dateLabel(at);

type Line = { name: string; color: string; values: (number | null)[]; cells: Cell[] };

function TimePlot({ title, answer, lines, bars, format, text }: {
  title: string; answer: Answer; lines: Line[]; bars: boolean;
  format: (n: number) => string; text: (cell: Cell, blank?: string) => string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const n = answer.buckets.length, last = n - 1;
  const sums = answer.buckets.map((_, i) => lines.reduce((sum, l) => sum + (l.values[i] ?? 0), 0));
  const max = axis(bars ? sums : lines.flatMap(l => l.values), format);
  const x = (i: number) => (bars ? 100 * (i + .5) / n : last ? 100 * i / last : 50) + "%";
  const at = (i: number) => answer.buckets[i];
  const i = active ?? last;
  const step = Math.max(1, Math.ceil(n / 5));
  const order = [...lines].sort((a, b) => (b.values[i] ?? -1) - (a.values[i] ?? -1));
  const blank = ["count", "sum"].includes(answer.aggregation) ? "—" : "No data";
  function pointer(e: React.PointerEvent<HTMLDivElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const part = (e.clientX - box.left) / box.width;
    setActive(Math.min(last, Math.max(0, bars ? Math.floor(part * n) : Math.round(part * last))));
  }
  return (
    <div className="px-4 pt-4">
      <div className="pb-7 pl-12 pr-3">
        <div className="relative h-44 text-[11px] tabular-nums text-fg-muted">
          {[0, 1, 2, 3, 4].map(t => (
            <div key={t} className="absolute w-full border-t border-line" style={{ bottom: t * 25 + "%" }}>
              <span className="absolute right-full mr-2 -translate-y-1/2 whitespace-nowrap">
                {axisText({ format, label: answer.unit === "ratio" ? "rate" : "" }, max * t / 4)}</span>
            </div>
          ))}
          {bars ? answer.buckets.map((b, k) => (
            <div key={b.at} aria-hidden className="absolute bottom-0 flex h-full max-w-6 -translate-x-1/2 flex-col-reverse gap-px"
              style={{ left: x(k), width: `${70 / n}%`, opacity: active === null || active === k ? 1 : .55 }}>
              {lines.map(l => !!l.values[k] && (
                <div key={l.name} className="w-full shrink-0 last:rounded-t" style={{ height: `calc(${100 * l.values[k]! / max}% - 1px)`,
                  minHeight: 1, background: `rgb(var(--c-${l.color}))` }} />
              ))}
            </div>
          )) : lines.map(l => <Plot key={l.name} metric={{ ...l, format }} max={max} />)}
          {answer.buckets.map((b, k) => (last - k) % step === 0 && (
            <span key={b.at} style={{ left: x(k) }} className="absolute top-full mt-2 -translate-x-1/2 whitespace-nowrap">
              {answer.bucket === "hour" && n <= 49 ? new Date(b.at).toISOString().slice(11, 16) : dateLabel(b.at)}
            </span>
          ))}
          <div role="slider" tabIndex={0} aria-label={`${title}, UTC`} aria-valuemin={1} aria-valuemax={n} aria-valuenow={i + 1}
            aria-valuetext={[when(at(i).at, answer.bucket), at(i).partial && "partial",
              ...order.slice(0, 9).map(l => `${l.name} ${text(l.cells[i], blank)}`)].filter(Boolean).join(", ")}
            className="absolute inset-0 cursor-crosshair touch-pan-y" onPointerMove={pointer} onPointerDown={pointer}
            onPointerLeave={() => setActive(null)} onBlur={() => setActive(null)}
            onKeyDown={e => {
              const keys: Record<string, number | null> = { Home: 0, End: last, ArrowLeft: Math.max(0, i - 1), ArrowDown: Math.max(0, i - 1),
                ArrowRight: Math.min(last, i + 1), ArrowUp: Math.min(last, i + 1), Escape: null };
              if (Object.hasOwn(keys, e.key)) { e.preventDefault(); setActive(keys[e.key]); }
            }}>
            {active !== null && (
              <div className={`pointer-events-none absolute inset-y-0 z-20 ${bars ? "" : "border-l border-fg-muted"}`} style={{ left: x(i) }}>
                {!bars && lines.map(l => l.values[i] !== null && (
                  <span key={l.name} className="absolute -left-px h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-ink-800"
                    style={{ top: (1 - l.values[i]! / max) * 100 + "%", background: `rgb(var(--c-${l.color}))` }} />
                ))}
                <div className={`absolute top-0 w-max max-w-[min(14rem,45vw)] rounded-lg border border-line-bright bg-ink-700 px-3 py-2 text-xs shadow-lg ${i > last / 2 ? "right-3" : "left-3"}`}>
                  {when(at(i).at, answer.bucket)}{at(i).partial && " · Partial"}
                  {order.slice(0, 9).map(l => (
                    <div key={l.name} className="mt-1 flex items-center gap-2 text-fg">
                      {lines.length > 1 && <Key color={l.color} />}
                      {lines.length > 1 && <span className="min-w-0 flex-1 truncate">{l.name}</span>}
                      <b className="font-semibold">{text(l.cells[i], blank)}</b>
                    </div>
                  ))}
                  {order.length > 9 && <div className="mt-1">{order.length - 9} more in the table</div>}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
      {lines.length > 1 && (
        <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-1 pb-1 text-xs text-fg-muted">
          {lines.map(l => <li key={l.name} className="flex min-w-0 items-center gap-1.5"><Key color={l.color} /><span className="max-w-48 truncate" title={l.name}>{l.name}</span></li>)}
        </ul>
      )}
    </div>
  );
}

const Key = ({ color }: { color: string }) =>
  <span aria-hidden className="h-2 w-2 shrink-0 rounded-sm" style={{ background: `rgb(var(--c-${color}))` }} />;

/** Everything left out of the picture, said out loud. */
function Notes({ answer, chart }: { answer: Answer; chart: Chart }) {
  const { total, groups } = answer;
  const notes = [
    !!chart.query.filters?.length && "Only where " + chart.query.filters.map(filterLabel).join(" and "),
    groups.in_other > 0 && `Other combines ${count(groups.in_other)} more ${groups.in_other === 1 ? "group" : "groups"}`,
    answer.overlapping && "One trace can count in several groups",
    chart.type !== "number" && answer.buckets.some(b => b.partial) && "Edges of the range are partial",
  ].filter(Boolean);
  return (
    <p className="mt-auto px-4 pb-3.5 pt-1 text-xs text-fg-muted">
      {!!total.unpriced && <span className="text-warn">{count(total.unpriced)} unpriced {total.unpriced === 1 ? "call" : "calls"} excluded{notes.length > 0 && " · "}</span>}
      {notes.join(" · ")}
    </p>
  );
}
