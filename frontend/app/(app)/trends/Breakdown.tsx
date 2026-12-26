"use client";

import { useState } from "react";
import type { Ops } from "@/app/lib/api";
import { dur, modelCost, tokens, totalCost, ttft, usd } from "@/app/components/ops-format";
import { count } from "./series";

export function Breakdown({ ops, costs }: { ops: Ops; costs: boolean }) {
  const s = ops.summary;
  const cost = totalCost(ops);
  return (
    <section className="card min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2 px-5 py-4">
        <h2 className="text-[15px] font-semibold">{costs ? "Model usage" : "Slowest operations"}</h2>
        <p className="text-[13px] text-fg-muted">
          {costs ? s.cost > 0 ? "Reported prices or list estimates by model" : cost > 0
            ? `${usd(cost)} estimated for the models shown` : "No price data available"
            : `Median time to first token · ${ttft(s.ttft_p50)}`}
        </p>
      </div>
      {costs ? (
        <SortableTable title="Models by call volume" headers={["Model", "Calls", "Tokens", "Cost", "p50", "p95", "TTFT"]}
          rows={ops.models.map(m => [m.model, m.calls, m.tokens, modelCost(m), m.p50, m.p95, m.ttft_p50])}
          formats={[count, tokens, n => n ? usd(n) : "—", dur, dur, ttft]} initial={1} />
      ) : (
        <SortableTable title="Operations by p95 latency" headers={["Operation", "p95", "p50", "Max", "Calls", "Errors"]}
          rows={ops.slowest.map(o => [o.name + " · " + o.type.toLowerCase(), o.p95, o.p50, o.max, o.calls, o.errors])}
          formats={[dur, dur, dur, count, count]} initial={1} />
      )}
    </section>
  );
}

function SortableTable({ title, headers, rows, formats, initial }: {
  title: string; headers: string[]; rows: [string, ...number[]][];
  formats: ((n: number) => string)[]; initial: number;
}) {
  const [sort, setSort] = useState({ col: initial, desc: true });
  if (!rows.length) return <p className="border-t border-line px-5 py-4 text-sm text-fg-muted">No matching spans in this range.</p>;
  const sorted = [...rows].sort((a, b) => (sort.desc ? -1 : 1) * (Number(a[sort.col]) - Number(b[sort.col])));
  const max = Number(sorted[sort.desc ? 0 : sorted.length - 1][sort.col]);
  return (
    <div className="overflow-x-auto">
      <table aria-label={title} className="w-full whitespace-nowrap text-right text-[13px] tabular-nums">
        <thead className="border-y border-line bg-ink-900/60 text-fg-muted">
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
        <tbody>{sorted.map(([name, ...values]) => (
          <tr key={name} className="border-b border-line transition-colors last:border-0 hover:bg-hilite/[.025]">
            <th scope="row" className="max-w-[16rem] truncate py-3 pl-5 pr-4 text-left font-medium" title={name}>{name}</th>
            {values.map((n, i) => (
              <td key={headers[i+1]} className={`relative px-4 py-3 ${sort.col === i + 1 ? "text-fg" : "text-fg-muted"}`}>
                {sort.col === i + 1 && max > 0 && <span aria-hidden className="absolute inset-y-2 right-2 rounded-sm bg-signal/10" style={{ width: `calc((100% - 16px) * ${n/max})` }} />}
                <span className="relative">{formats[i](n)}</span>
              </td>
            ))}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}
