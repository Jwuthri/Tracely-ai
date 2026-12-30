"use client";
import { useRouter } from "next/navigation";
import { useEffect, useOptimistic, useRef, useState, useTransition } from "react";
import type { Inbox } from "./types";

const ranges = {
  "2": "Last 48 hours",
  "7": "Last 7 days",
  "14": "Last 14 days",
  "30": "Last 30 days",
  "90": "Last 90 days",
  "365": "Last year",
};
const minimums = { "2": "2+ events", "5": "5+ events", "10": "10+ events", "50": "50+ events" };
const narrowing = ["q", "agent", "env", "model", "version", "min_size"];
const same = (values: string[]) => Object.fromEntries(values.map((v) => [v, v]));

/** Every change applies at once. The URL holds the filters, so a view can be shared or reloaded. */
export function Filters({
  query,
  sorts,
  agents,
  envs,
  models,
  versions,
}: { query: string; sorts: Record<string, string> } & Pick<Inbox, "agents" | "envs" | "models" | "versions">) {
  const router = useRouter();
  const [pending, start] = useTransition();
  const [current, show] = useOptimistic(query);
  const params = new URLSearchParams(current);
  const q = params.get("q") || "";
  const [text, type] = useState(q);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => type(q), [q]);
  useEffect(() => () => clearTimeout(timer.current), []);

  function apply(changes: Record<string, string>) {
    clearTimeout(timer.current);
    const next = new URLSearchParams(current);
    // Text still waiting on the typing delay goes along with any other change.
    for (const [k, v] of Object.entries({ q: text.trim(), ...changes })) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    if (next.toString() === current) return;
    start(() => {
      show(next.toString());
      router.replace("/issues?" + next, { scroll: false });
    });
  }
  function select(name: string, title: string, entries: Record<string, string>, fallback = "") {
    const value = params.get(name) || fallback;
    return (
      <select
        aria-label={title}
        value={value}
        data-active={(!fallback && !!value) || undefined}
        onChange={(e) => apply({ [name]: e.target.value })}
      >
        {!fallback && <option value="">{title}</option>}
        {value && !Object.hasOwn(entries, value) && (
          <option value={value}>{name === "min_size" ? value + "+ events" : value}</option>
        )}
        {Object.entries(entries).map(([k, v]) => (
          <option key={k} value={k}>
            {v}
          </option>
        ))}
      </select>
    );
  }
  const asc = params.get("direction") === "asc";
  const order = asc ? "Lowest first" : "Highest first";
  return (
    <form
      role="search"
      className="ifilters"
      aria-busy={pending}
      onSubmit={(e) => {
        e.preventDefault();
        apply({});
      }}
    >
      <input
        className="isearch"
        type="search"
        aria-label="Search issues"
        placeholder="Search issues, tools, reasons or owners"
        value={text}
        onChange={(e) => {
          const value = e.target.value;
          type(value);
          clearTimeout(timer.current);
          timer.current = setTimeout(() => apply({ q: value.trim() }), 350);
        }}
      />
      {select("days", "Time range", ranges, "30")}
      <div className="isort">
        {select("sort", "Sort by", sorts, "priority")}
        <button
          type="button"
          aria-label={`Sort direction: ${order}`}
          title={order}
          onClick={() => apply({ direction: asc ? "desc" : "asc" })}
        >
          {asc ? "↑" : "↓"}
        </button>
      </div>
      <div className="ifacets">
        {select("agent", "All agents", agents)}
        {select("env", "All environments", same(envs))}
        {select("model", "All models", same(models))}
        {select("version", "All versions", versions)}
        {select("min_size", "Any event count", minimums)}
        {narrowing.some((k) => params.get(k)) && (
          <button
            type="button"
            className="ilink"
            onClick={() => {
              type("");
              apply(Object.fromEntries(narrowing.map((k) => [k, ""])));
            }}
          >
            Clear filters
          </button>
        )}
        <span role="status">{pending && "Updating…"}</span>
      </div>
    </form>
  );
}
