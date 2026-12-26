"use client";

import { useState } from "react";
import type { Ops } from "@/app/lib/api";
import type { CostReport, Spend } from "@/app/lib/costs";
import { dur, tokens, ttft, usd } from "@/app/components/ops-format";
import { count } from "./series";

type Row = [string, ...(number | null)[]];

function usage(name: string, data: Spend): Row {
  const known = data.calls > data.unpriced_calls;
  return [name, known ? data.reported_usd + data.estimated_usd : null,
    known ? data.reported_usd : null, known ? data.estimated_usd : null,
    data.unpriced_calls, data.calls, data.tokens];
}

export function Breakdown({ ops, costs }: { ops: Ops | null; costs?: CostReport | false }) {
  const [byAgent, setByAgent] = useState(true);
  if (!costs) return ops && (
    <section className="card min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2 px-5 py-4">
        <h2 className="text-[15px] font-semibold">Slowest operations</h2>
        <p className="text-[13px] text-fg-muted">Median time to first token · {ttft(ops.summary.ttft_p50)}</p>
      </div>
      <SortableTable title="Operations by p95 latency" headers={["Operation", "p95", "p50", "Max", "Calls", "Errors"]}
        rows={ops.slowest.map(o => [o.name + " · " + o.type.toLowerCase(), o.p95, o.p50, o.max, o.calls, o.errors])}
        formats={[dur, dur, dur, count, count]} initial={1} />
    </section>
  );
  const app = costs.application;
  const byModel = new Map(ops?.models.map(m => [m.model, m]));
  const rows: Row[] = byAgent
    ? costs.agents.map(a => usage(a.slug || "Unassigned", a))
    : costs.models.map(m => {
        const timing = byModel.get(m.model);
        return [...usage(m.model || "Unknown model", m), timing?.p50 ?? null, timing?.p95 ?? null, timing?.ttft_p50 ?? null];
      });
  const label = byAgent ? "Agent" : "Model";
  return (
    <section className="card min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <div>
          <h2 className="text-[15px] font-semibold">Application spend · {costs.days} days</h2>
          <p className="mt-1 text-xs text-fg-muted">
            {usd(app.reported_usd)} reported · {usd(app.estimated_usd)} estimated
            {app.unpriced_calls > 0 && <span className="text-warn"> · {count(app.unpriced_calls)} unpriced {app.unpriced_calls === 1 ? "call" : "calls"} excluded</span>}
          </p>
        </div>
        <div role="group" aria-label="Group application spend" className="flex rounded-lg border border-line bg-ink-900 p-1 text-[13px]">
          {["Agent", "Model"].map(name => (
            <button key={name} type="button" aria-pressed={label === name} onClick={() => setByAgent(name === "Agent")}
              className={`rounded-md px-3 py-1.5 font-medium ${label === name ? "bg-ink-600 text-fg" : "text-fg-muted hover:text-fg"}`}>
              {name}
            </button>
          ))}
        </div>
      </div>
      <SortableTable key={label} title={`Application spend by ${label.toLowerCase()}`} rows={rows} initial={1}
        headers={[label, "Cost", "Reported", "Estimated", "Unpriced calls", "Calls", "Tokens", ...(byAgent ? [] : ["p50", "p95", "TTFT"])]}
        formats={[usd, usd, usd, count, count, tokens, dur, dur, ttft]} />
    </section>
  );
}

function SortableTable({ title, headers, rows, formats, initial }: {
  title: string; headers: string[]; rows: Row[];
  formats: ((n: number) => string)[]; initial: number;
}) {
  const [sort, setSort] = useState({ col: initial, desc: true });
  if (!rows.length) return <p className="border-t border-line px-5 py-4 text-sm text-fg-muted">No matching spans in this range.</p>;
  // Keep unpriced groups at the bottom even when sorting from lowest to highest.
  const sorted = [...rows].sort((a, b) => {
    const x = a[sort.col], y = b[sort.col];
    if (x === null || y === null) return Number(x === null) - Number(y === null);
    return (sort.desc ? -1 : 1) * (Number(x) - Number(y));
  });
  const max = rows.reduce((top, row) => Math.max(top, Number(row[sort.col])), 0);
  return (
    <div className="max-h-[30rem] overflow-auto">
      <table aria-label={title} className="w-full whitespace-nowrap text-right text-[13px] tabular-nums">
        <thead className="sticky top-0 z-10 border-y border-line bg-ink-900 text-fg-muted">
          <tr>{headers.map((header, i) => (
            <th key={header} scope="col" aria-sort={sort.col !== i ? undefined : sort.desc ? "descending" : "ascending"}
              className="px-4 font-medium first:pl-5 first:text-left">
              {i === 0 ? header : (
                <button className="py-3 transition-colors hover:text-fg" onClick={() => setSort({ col: i, desc: sort.col !== i || !sort.desc })}>
                  {header}{sort.col === i && <span aria-hidden className="text-signal">{sort.desc ? " ↓" : " ↑"}</span>}
                </button>
              )}
            </th>
          ))}</tr>
        </thead>
        <tbody>{sorted.map(([name, ...values], index) => (
          <tr key={name + index} className="border-b border-line transition-colors last:border-0 hover:bg-hilite/[.025]">
            <th scope="row" className="max-w-[16rem] truncate py-3 pl-5 pr-4 text-left font-medium" title={name}>{name}</th>
            {values.map((n, i) => (
              <td key={headers[i+1]} className={`relative px-4 py-3 ${sort.col === i + 1 ? "text-fg" : "text-fg-muted"}`}>
                {n !== null && sort.col === i + 1 && max > 0 && <span aria-hidden className="absolute inset-y-2 right-2 rounded-sm bg-signal/10" style={{ width: `calc((100% - 16px) * ${n/max})` }} />}
                <span className="relative">{n === null ? "—" : formats[i](n)}</span>
              </td>
            ))}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
