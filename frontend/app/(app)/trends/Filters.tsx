"use client";

import { useEffect, useId, useState } from "react";
import { addFilter, ask, DIMENSIONS, filterLabel, type Filter } from "@/app/lib/metrics";

type Props = {
  filters: Filter[]; onChange: (filters: Filter[]) => void; range: { start: string; end: string }; project: string;
  /** Only grades have an evaluator. */
  evaluator?: boolean; max: number; label: string;
};

export function Filters({ filters, onChange, range, project, evaluator, max, label }: Props) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [dimension, setDimension] = useState("agent");
  const [key, setKey] = useState("");
  const [op, setOp] = useState("is");
  const [value, setValue] = useState("");
  const [known, setKnown] = useState<string[]>([]);
  const needsValue = op !== "set" && op !== "unset";
  const field = dimension === "metadata" ? key.trim() : dimension;

  // The values to pick from are the ones in the range: the same query a chart would ask.
  useEffect(() => {
    if (!open || !field) return;
    const stop = new AbortController();
    const timer = setTimeout(() => {
      ask({ measure: dimension === "evaluator" ? "evaluator_fail_rate" : "traces", limit: 50,
        group_by: [{ dimension, ...(dimension === "metadata" ? { key: field } : {}) }] }, range, project, stop.signal)
        .then(a => setKnown(a.series.filter(s => !s.other && s.group[0].value).map(s => s.group[0].label)), () => {});
    }, dimension === "metadata" ? 400 : 0);
    return () => { stop.abort(); clearTimeout(timer); setKnown([]); };
  }, [open, dimension, field, range, project]);

  function add(e: React.FormEvent) {
    e.preventDefault();
    if (!field || (needsValue && !value)) return;
    onChange(addFilter(filters, {
      dimension, ...(dimension === "metadata" ? { key: field } : {}),
      op: op === "set" ? "is_not" : op === "unset" ? "is" : op as Filter["op"], values: [needsValue ? value : ""],
    }));
    setValue("");
    setOpen(false);
  }

  return (
    <div role="group" aria-label={label} className="flex min-w-0 flex-wrap items-center gap-2 text-[13px]">
      {filters.map((f, i) => (
        <span key={JSON.stringify(f)} className="inline-flex max-w-full items-center rounded-md border border-line bg-ink-900 pl-2.5">
          <span className="truncate" title={filterLabel(f)}>{filterLabel(f)}</span>
          <button type="button" aria-label={`Remove filter: ${filterLabel(f)}`} className="px-2 py-1.5 text-fg-muted hover:text-fg"
            onClick={() => onChange(filters.filter((_, n) => n !== i))}>×</button>
        </span>
      ))}
      {!open ? filters.length < max && (
        <button type="button" className="btn-ghost" onClick={() => setOpen(true)}>+ Filter</button>
      ) : (
        <form onSubmit={add} className="flex flex-wrap items-center gap-2"
          onKeyDown={e => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setOpen(false); } }}>
          <select autoFocus aria-label="Field" className="input !w-auto" value={dimension} onChange={e => {
            setDimension(e.target.value);
            setValue("");
            if (op === "contains" && ["agent", "version"].includes(e.target.value)) setOp("is");
          }}>
            {Object.entries(DIMENSIONS).map(([k, name]) => (k !== "evaluator" || evaluator) && <option key={k} value={k}>{name}</option>)}
          </select>
          {dimension === "metadata" && <input aria-label="Metadata key" placeholder="Key" required maxLength={128} className="input !w-28"
            value={key} onChange={e => setKey(e.target.value)} />}
          <select aria-label="Condition" className="input !w-auto" value={op} onChange={e => setOp(e.target.value)}>
            <option value="is">is</option><option value="is_not">is not</option>
            {!["agent", "version"].includes(dimension) && <option value="contains">contains</option>}
            <option value="set">is set</option><option value="unset">is not set</option>
          </select>
          {needsValue && <>
            <input aria-label="Value" placeholder="Value" required maxLength={256} list={id} autoComplete="off" className="input !w-44"
              value={value} onChange={e => setValue(e.target.value)} />
            <datalist id={id}>{known.map(v => <option key={v} value={v} />)}</datalist>
          </>}
          <button className="btn-ghost">Add</button>
          <button type="button" className="text-fg-muted hover:text-fg" onClick={() => setOpen(false)}>Cancel</button>
        </form>
      )}
    </div>
  );
}
