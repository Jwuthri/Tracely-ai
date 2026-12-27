"use client";

import { useEffect, useState } from "react";

export type FragilityRow = {
  id: string; agent: string; workflow: string; policy: string; kind: string;
  status: "changed" | "stable" | "inconclusive";
  review: "pending" | "confirmed" | "dismissed";
};

const dimensions = { agent: "Agent", workflow: "Tool path", policy: "Policy" };
type Dimension = keyof typeof dimensions;
type Selection = { label: string; kind: string; ids: string[] };
const variation = (name: string) => name.replaceAll("_", " ");

function Cell({ rows, active, select }: { rows: FragilityRow[]; active: boolean; select: () => void }) {
  const changed = rows.filter(r => r.status === "changed");
  const confirmed = changed.filter(r => r.review === "confirmed").length;
  const pending = changed.filter(r => r.review === "pending").length;
  const unknown = rows.filter(r => r.status === "inconclusive").length;
  const compared = rows.length - unknown;
  const tone = confirmed ? "bg-fail/15 text-fail" : pending ? "bg-warn/10 text-warn" : "bg-ink-700 text-fg-muted";
  return <button type="button" aria-pressed={active} onClick={select}
    className={"w-full rounded-md border px-2 py-2 tabular-nums hover:border-signal " + tone +
      (active ? " border-signal ring-1 ring-signal" : " border-transparent")}>
    <span className="block font-semibold">{compared ? changed.length + " / " + compared : "No comparison"}</span>
    {!!compared && <span className="sr-only"> changed · </span>}
    <span className="text-[11px]">{[
      confirmed && confirmed + " confirmed", pending && pending + " to review",
      changed.length - confirmed - pending && (changed.length - confirmed - pending) + " dismissed",
      unknown && unknown + " inconclusive",
    ].filter(Boolean).join(" · ") || "Unchanged"}</span>
  </button>;
}

export function FragilityMap({ rows, onFilter }: {
  rows: FragilityRow[]; onFilter: (ids: string[] | null) => void;
}) {
  const [group, setGroup] = useState<Dimension>("agent");
  const [selection, setSelection] = useState<Selection | null>(null);
  const columns = [...new Set(rows.map(row => row.kind))].sort();
  const groups = new Map<string, Map<string, FragilityRow[]>>();
  for (const row of rows) {
    const label = row[group];
    const cells = groups.get(label) ?? new Map<string, FragilityRow[]>();
    const cell = cells.get(row.kind) ?? [];
    cell.push(row);
    cells.set(row.kind, cell);
    groups.set(label, cells);
  }

  function select(next: Selection | null) {
    setSelection(next);
    onFilter(next?.ids ?? null);
  }

  // A refresh can add comparisons to the selected cell or remove it entirely.
  useEffect(() => {
    if (!selection) return;
    const ids = rows.filter(r => r[group] === selection.label && r.kind === selection.kind).map(r => r.id);
    if (ids.length === selection.ids.length && ids.every((id, i) => id === selection.ids[i])) return;
    setSelection(ids.length ? { ...selection, ids } : null);
    onFilter(ids.length ? ids : null);
  }, [group, selection, rows, onFilter]);

  return <section aria-label="Agent fragility map" className="card min-w-0 space-y-3 p-4 text-xs sm:p-5">
    <header className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-base font-semibold">Agent fragility map</h2>
      {!!rows.length && <label className="flex items-center gap-2 text-fg-muted">Group by
        <select className="rounded-lg border border-line bg-ink-800 px-3 py-2 text-fg" value={group}
          onChange={e => { setGroup(e.target.value as Dimension); select(null); }}>
          {Object.entries(dimensions).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </label>}
    </header>
    {!rows.length ? <p className="text-fg-muted">Run a simulation to compare variations here.</p> : <>
      <p className="text-fg-muted">Changed / conclusive simulations. Only human review confirms a near miss. Select a cell to filter the evidence.</p>
      <div className="max-h-80 overflow-auto">
        <table className="w-full border-separate border-spacing-1" aria-label={dimensions[group] + " by variation"}>
          <thead><tr>
            <th scope="col" className="sticky left-0 top-0 z-20 bg-ink-800 text-left">{dimensions[group]}</th>
            {columns.map(kind => <th scope="col" key={kind} className="sticky top-0 z-10 min-w-28 bg-ink-800 px-2 py-2 font-medium capitalize text-fg-muted">{variation(kind)}</th>)}
          </tr></thead>
          <tbody>{[...groups].map(([label, cells]) => <tr key={label}>
            <th scope="row" className="sticky left-0 min-w-24 max-w-44 bg-ink-800 pr-3 text-left font-medium [overflow-wrap:anywhere]">{label || "Unspecified"}</th>
            {columns.map(kind => {
              const cell = cells.get(kind);
              const active = selection?.label === label && selection.kind === kind;
              return <td key={kind} className="text-center">
                {cell ? <Cell rows={cell} active={active}
                  select={() => select(active ? null : { label, kind, ids: cell.map(r => r.id) })} />
                  : <span className="text-fg-muted">Untested</span>}
              </td>;
            })}
          </tr>)}</tbody>
        </table>
      </div>
      {selection && <div className="flex flex-wrap items-center gap-2">
        <span aria-live="polite" className="[overflow-wrap:anywhere]">{selection.label || "Unspecified"} · {variation(selection.kind)} · {selection.ids.length} selected</span>
        <button type="button" className="py-1 text-signal hover:underline" onClick={() => select(null)}>Clear filter</button>
      </div>}
    </>}
  </section>;
}
