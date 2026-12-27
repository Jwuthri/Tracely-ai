"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { extraKeys, gradeLabels, type ExtraFilters, type View } from "../lib/tracesView";

const field = "block h-9 w-full min-w-0 rounded-lg border border-line-bright bg-ink-800 px-2.5 text-base text-fg placeholder:text-fg-muted focus:border-signal sm:text-[13px]";
const action = "min-h-9 rounded-lg bg-signal px-3 text-[13px] font-medium text-ink-900 hover:opacity-90";
const ranges = [
  ["latency_ms", "Slowest turn (ms)"],
  ["cost_usd", "Total cost (USD)"],
] as const;

type Props = { view: View; onApply: (next: View) => void };

export function AdvancedFilters({ view, onApply }: Props) {
  const current = view.advanced ?? {};
  const [error, setError] = useState("");
  return (
    <form className="mt-3 space-y-3 rounded-xl border border-line bg-ink-800/50 p-3 text-xs text-fg-muted"
      onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        const advanced: ExtraFilters = Object.fromEntries(extraKeys.flatMap((key) => {
          const value = String(data.get(key) ?? "").trim();
          return value ? [[key, value]] : [];
        }));
        if (advanced.meta_value && !advanced.meta_key) return setError("Enter a metadata key for that value.");
        for (const [key, label] of ranges) {
          if (Number(advanced[`min_${key}`]) > Number(advanced[`max_${key}`])) {
            return setError(`${label} minimum must be at most the maximum.`);
          }
        }
        let filter = view.filter;
        if (filter === "failing" && advanced.grade !== "FAIL") filter = "all";
        if (filter !== "multi" && advanced.grade === "FAIL") {
          filter = "failing";
          delete advanced.grade;
        }
        setError("");
        onApply({ ...view, advanced, filter });
      }}>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <label className="space-y-1.5">
          <span>Verdict</span>
          <select className={field} name="grade" defaultValue={view.filter === "failing" ? "FAIL" : current.grade ?? ""}>
            <option value="">Any verdict</option>
            {Object.entries(gradeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <label className="space-y-1.5">
          <span>Model</span>
          <input className={field} name="model" defaultValue={current.model} placeholder="Exact model ID" maxLength={256} />
        </label>
        <label className="space-y-1.5">
          <span>Metadata key</span>
          <input className={field} name="meta_key" defaultValue={current.meta_key} placeholder="e.g. customer" maxLength={128} />
        </label>
        <label className="space-y-1.5">
          <span>Metadata value</span>
          <input className={field} name="meta_value" defaultValue={current.meta_value} placeholder="Any value" maxLength={512} />
        </label>
        {ranges.map(([key, label]) => (
          <fieldset key={key} className="min-w-0 xl:col-span-2">
            <legend className="mb-1.5">{label}</legend>
            <div className="flex items-center gap-2">
              {(["min", "max"] as const).map((side) => {
                const name = `${side}_${key}` as const;
                const title = side === "min" ? "Min" : "Max";
                return <input key={side} className={field} type="number" min={0} max={1e12} step="any" name={name}
                  defaultValue={current[name]} placeholder={title} aria-label={`${label} ${title}`} />;
              })}
            </div>
          </fieldset>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        {error ? <span role="alert" className="text-fail">{error}</span>
          : <span>Cost ranges include only fully priced conversations.</span>}
        <button type="submit" className={action}>Apply filters</button>
      </div>
    </form>
  );
}

export function FilterChips({ view, onApply }: Props) {
  const f = view.advanced ?? {};
  function chip(label: string, ...keys: (keyof ExtraFilters)[]) {
    return <button key={keys[0]} className="max-w-60 truncate rounded-md bg-ink-700 px-2 py-1 text-xs text-fg hover:text-signal"
      title={`Remove ${label}`} onClick={() => {
        const advanced = { ...f };
        for (const key of keys) delete advanced[key];
        onApply({ ...view, advanced });
      }}>{label} ×</button>;
  }
  return <>
    {f.grade && chip(gradeLabels[f.grade], "grade")}
    {f.model && chip(f.model, "model")}
    {f.meta_key && chip(f.meta_key + (f.meta_value ? " = " + f.meta_value : ""), "meta_key", "meta_value")}
    {ranges.map(([key, label]) => {
      const min = f[`min_${key}`], max = f[`max_${key}`];
      const value = min && max ? `${min}–${max}` : min ? `≥ ${min}` : `≤ ${max}`;
      return (min || max) && chip(label + " " + value, `min_${key}`, `max_${key}`);
    })}
  </>;
}

type Saved = { name: string; href: string };

export function SavedSearches({ scope, href }: { scope: string; href: string }) {
  const key = "tracely.trace-searches.v1." + scope;
  const [items, setItems] = useState<Saved[]>([]);
  const [error, setError] = useState("");
  const menu = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    function read() {
      try {
        const saved: Saved[] = JSON.parse(localStorage.getItem(key) ?? "[]");
        setItems(saved.filter((item) => typeof item?.name === "string" && typeof item.href === "string"
          && (item.href === "/traces" || item.href.startsWith("/traces?"))));
      } catch { setError("Saved searches are unavailable in this browser."); }
    }
    function close(e: PointerEvent) {
      if (menu.current && !menu.current.contains(e.target as Node)) menu.current.open = false;
    }
    read();
    window.addEventListener("storage", read);
    document.addEventListener("pointerdown", close);
    return () => {
      window.removeEventListener("storage", read);
      document.removeEventListener("pointerdown", close);
    };
  }, [key]);

  function save(next: Saved[]) {
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setItems(next);
      setError("");
      return true;
    } catch {
      setError("Could not save changes in this browser.");
      return false;
    }
  }

  return (
    <details className="relative" ref={menu} onKeyDown={(e) => {
      if (e.key === "Escape") {
        e.currentTarget.open = false;
        e.currentTarget.querySelector("summary")?.focus();
      }
    }}>
      <summary className="flex min-h-10 cursor-pointer list-none items-center gap-1 rounded-lg px-2 text-xs font-medium text-fg-muted hover:bg-ink-700 hover:text-fg">
        Saved searches <span aria-hidden>▾</span>
      </summary>
      <div className="absolute right-0 z-30 mt-1 w-80 max-w-[calc(100vw-3rem)] space-y-3 rounded-xl border border-line-bright bg-ink-800 p-3 text-xs shadow-xl max-sm:left-0">
        <form className="space-y-2" onSubmit={(e) => {
          e.preventDefault();
          const name = String(new FormData(e.currentTarget).get("name")).trim();
          if (!name) return setError("Enter a search name.");
          if (items.some((item) => item.name === name)) return setError("Choose a different search name.");
          if (save([{ name, href }, ...items])) e.currentTarget.reset();
        }}>
          <label htmlFor="trace-search-name" className="font-medium text-fg">Save the current view</label>
          <div className="flex gap-2">
            <input id="trace-search-name" className={field} name="name" placeholder="Search name" maxLength={64} required />
            <button className={action}>Save</button>
          </div>
          <p className="text-fg-muted">Saved in this browser for this workspace.</p>
        </form>
        {error && <p role="alert" className="text-fail">{error}</p>}
        {!!items.length && <ul className="max-h-60 divide-y divide-line overflow-y-auto border-t border-line">
          {items.map((item) => <li key={item.name} className="flex items-center gap-2">
            <Link className="flex-1 truncate py-2.5 text-fg hover:text-signal" href={item.href} prefetch={false}
              onClick={() => { if (menu.current) menu.current.open = false; }}>{item.name}</Link>
            <button type="button" className="p-2 text-fg-muted hover:text-fail" aria-label={`Remove saved search ${item.name}`}
              onClick={() => save(items.filter((i) => i !== item))}>Remove</button>
          </li>)}
        </ul>}
      </div>
    </details>
  );
}
