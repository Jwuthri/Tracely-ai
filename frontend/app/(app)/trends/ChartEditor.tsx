"use client";

import { useEffect, useRef, useState } from "react";
import { AGGREGATIONS, defaultTitle, DIMENSIONS, fit, graded, MEASURES, problem, type Chart, type Filter, type Query } from "@/app/lib/metrics";
import { Filters } from "./Filters";
import { MetricChart } from "./MetricChart";

const TYPES = { line: "Line", bar: "Bars", number: "Number", table: "Table" };

export function ChartEditor({ initial, filters, range, project, onDone }: {
  initial: Chart | null; filters: Filter[]; range: { start: string; end: string }; project: string;
  onDone: (chart: Chart | null) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [chart, setChart] = useState<Chart>(() => fit(initial ?? {
    id: crypto.randomUUID(), title: "", type: "line", query: { measure: "failure_rate", group_by: [{ dimension: "agent" }] },
  }));
  // A title that only repeats the settings follows them. One the author typed stays.
  const [named, setNamed] = useState(!!initial && initial.title !== defaultTitle(fit(initial).query));
  useEffect(() => dialog.current?.showModal(), []);

  const q = chart.query;
  const groups = q.group_by ?? [];
  const wrong = problem(chart);
  const title = (named && chart.title.trim()) || defaultTitle(q);
  const overTime = (q.bucket ?? "none") !== "none";
  const set = (patch: Partial<Query>) => setChart(c => fit({ ...c, query: { ...c.query, ...patch } }));
  const hours = (Date.parse(range.end) - Date.parse(range.start)) / 3_600_000;
  const dimensions = Object.entries(DIMENSIONS).filter(([k]) => k !== "evaluator" || graded(q.measure));
  const group = (i: number, dimension: string) => set({ group_by: dimension
    ? [...groups.slice(0, i), { dimension }, ...groups.slice(i + 1)] : groups.filter((_, n) => n !== i) });

  return (
    <dialog ref={dialog} aria-labelledby="chart-editor" onClose={() => onDone(null)}
      className="m-auto w-[min(94vw,56rem)] rounded-2xl border border-line-bright bg-ink-800 p-5 text-[13px] text-fg shadow-xl backdrop:bg-black/60 sm:p-6">
      <h2 id="chart-editor" className="text-lg font-semibold">{initial ? "Edit chart" : "Add chart"}</h2>
      <div className="mt-4 grid gap-5 md:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
        <div className="min-w-0 space-y-3.5">
          <div role="group" aria-label="Chart type" className="flex rounded-lg border border-line bg-ink-900 p-1">
            {(Object.keys(TYPES) as Chart["type"][]).map(type => (
              <button key={type} type="button" aria-pressed={chart.type === type} onClick={() => setChart(c => fit({ ...c, type }))}
                className={`flex-1 rounded-md px-2 py-1.5 font-medium ${chart.type === type ? "bg-ink-600 text-fg" : "text-fg-muted hover:text-fg"}`}>{TYPES[type]}</button>
            ))}
          </div>
          <div className="grid grid-cols-2 gap-3">
            <label className="block">Measure<select className="input mt-1" value={q.measure} onChange={e => set({ measure: e.target.value, aggregation: undefined })}>
              {Object.entries(MEASURES).map(([k, m]) => <option key={k} value={k}>{m.label}</option>)}</select></label>
            {MEASURES[q.measure].aggregations.length > 1 && (
              <label className="block">Show<select className="input mt-1" value={q.aggregation} onChange={e => set({ aggregation: e.target.value })}>
                {MEASURES[q.measure].aggregations.map(a => <option key={a} value={a}>{AGGREGATIONS[a]}</option>)}</select></label>
            )}
            {(chart.type === "line" || chart.type === "bar") && (
              <label className="block">Over time<select className="input mt-1" value={q.bucket ?? "none"} onChange={e => set({ bucket: e.target.value,
                ...(e.target.value === "none" && !groups.length ? { group_by: [{ dimension: graded(q.measure) ? "evaluator" : "agent" }] } : {}) })}>
                {chart.type === "bar" && <option value="none">Off</option>}
                <option value="auto">Automatic</option>
                <option value="hour" disabled={hours > 14 * 24}>Hourly{hours > 14 * 24 ? " (up to 14 days)" : ""}</option>
                <option value="day">Daily</option><option value="week">Weekly</option></select></label>
            )}
          </div>
          {chart.type !== "number" && (
            <div className="grid grid-cols-2 gap-3">
              {[0, 1].map(i => i <= groups.length && (
                <div key={i} className="min-w-0 space-y-2">
                  <label className="block">{i ? "Then by" : "Group by"}<select className="input mt-1" value={groups[i]?.dimension ?? ""} onChange={e => group(i, e.target.value)}>
                    <option value="">None</option>
                    {dimensions.map(([k, name]) => <option key={k} value={k} disabled={groups.some((g, n) => n !== i && g.dimension === k)}>{name}</option>)}
                  </select></label>
                  {groups[i]?.dimension === "metadata" && <input aria-label="Metadata key to group by" placeholder="Metadata key" maxLength={128}
                    className="input" value={groups[i].key ?? ""} onChange={e => set({ group_by: groups.map((g, n) => n === i ? { ...g, key: e.target.value } : g) })} />}
                </div>
              ))}
              {groups.length > 0 && <label className="block">Groups shown<select className="input mt-1" value={q.limit} onChange={e => set({ limit: Number(e.target.value) })}>
                {[...new Set([3, 5, 8, ...(overTime ? [] : [10, 20, 50]), q.limit ?? 5])].sort((a, b) => a - b).map(n => <option key={n} value={n}>Top {n}</option>)}</select></label>}
            </div>
          )}
          <div><span className="mb-1.5 block">Only this chart</span>
            <Filters label="Chart filters" filters={q.filters ?? []} onChange={f => set({ filters: f })} range={range} project={project}
              evaluator={graded(q.measure)} max={10 - filters.length} /></div>
          <label className="block">Title<input className="input mt-1" maxLength={100} placeholder={defaultTitle(q)} value={named ? chart.title : ""}
            onChange={e => { setNamed(!!e.target.value); setChart({ ...chart, title: e.target.value }); }} /></label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={!!chart.wide} onChange={e => setChart({ ...chart, wide: e.target.checked })} />Double width</label>
        </div>
        <div className="min-w-0" aria-label="Preview">
          {wrong ? <p role="alert" className="rounded-xl border border-line p-4 text-warn">{wrong}</p>
            : <MetricChart chart={{ ...chart, title }} filters={filters} range={range} project={project} />}
        </div>
      </div>
      <div className="mt-5 flex justify-end gap-4">
        <button type="button" className="text-fg-muted hover:text-fg" onClick={() => dialog.current?.close()}>Cancel</button>
        <button type="button" className="btn-primary" disabled={!!wrong} onClick={() => onDone({ ...chart, title })}>{initial ? "Apply" : "Add chart"}</button>
      </div>
    </dialog>
  );
}
