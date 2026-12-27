"use client";

import Link from "next/link";
import { useState } from "react";
import type { InboxItem } from "./AuditFindingsInbox";
import { DefenceWorkbench } from "./DefenceWorkbench";

export function Defences({
  items,
  demo,
  finding,
}: {
  items: InboxItem[] | null;
  demo: boolean;
  finding?: string;
}) {
  const [filter, setFilter] = useState("All");
  const [selected, setSelected] = useState(finding || "");
  const [query, setQuery] = useState("");
  if (!items) return <p role="alert">Couldn’t load defences. Refresh to try again.</p>;
  const active = items.filter((i) => i.status !== "Dismissed");
  const groups: Record<string, InboxItem[]> = {
    All: items,
    Regressed: active.filter((i) => i.status === "Regressed"),
    Comparisons: items.filter((i) => i.defence),
    Approved: items.filter((i) => i.defence === "Approved"),
    "CI gaps": active.filter((i) => i.ci === false),
  };
  const rows = groups[filter]
    .filter((i) =>
      [i.agent, i.model, i.name, i.seed, ...i.dimensions]
        .join(" ")
        .toLowerCase()
        .includes(query.toLowerCase().trim())
    )
    .sort(
      (a, b) =>
        Number(b.status === "Regressed") - Number(a.status === "Regressed") ||
        Number(!!b.defence) - Number(!!a.defence)
    );
  return (
    <section className="card divide-y divide-line text-sm">
      <header className="space-y-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">Defences</h2>
            <p className="mt-1 text-fg-muted">
              {demo
                ? "Try a simulated comparison."
                : "Latest 200 findings · Test prompt changes and track recurring CI failures."}
            </p>
          </div>
          <Link href={"/audits?tab=automation&demo=" + Number(demo)} className="btn-ghost">
            Schedule audits →
          </Link>
        </div>
        <div className="flex flex-wrap gap-2">
          {Object.entries(groups)
            .filter(([name]) => !demo || ["All", "Regressed"].includes(name))
            .map(([name, list]) => (
              <button
                key={name}
                className="rounded-lg border border-line px-3 py-2 aria-pressed:border-signal aria-pressed:bg-signal/10 aria-pressed:text-signal"
                aria-pressed={filter === name}
                onClick={() => setFilter(name)}
              >
                {name} · {list.length}
              </button>
            ))}
          <input
            className="min-w-0 flex-1 rounded-lg border border-line bg-ink-900 px-3 py-2"
            type="search"
            aria-label="Search defences"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search agents, models or scenarios"
          />
        </div>
      </header>
      {!rows.length && (
        <p className="p-6 text-fg-muted">
          {items.length
            ? "No findings match this view."
            : "Run an audit to start testing defences. You can also review production signals below."}
        </p>
      )}
      {rows.map((item) => (
        <article key={item.id}>
          <div className="flex flex-wrap items-center gap-4 px-5 py-4">
            <div className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
              <h3 className="font-medium">{item.seed}</h3>
              <p className="mt-1 text-xs text-fg-muted">
                {[item.name, item.agent, item.model].filter(Boolean).join(" · ")}
              </p>
            </div>
            <div className="text-xs">
              <span className={item.status === "Regressed" ? "text-fail" : "text-fg-muted"}>
                {item.status}
                {!demo && (item.ci ? " · CI enabled" : " · CI off")}
              </span>
              {item.gate && (
                <Link className="mt-1 block text-signal" href={"/gates/" + item.gate.id}>
                  {item.gate.verdict} {item.gate.ref} ↗
                </Link>
              )}
            </div>
            <button
              className="btn-primary"
              aria-expanded={selected === item.id}
              onClick={() => setSelected(selected === item.id ? "" : item.id)}
            >
              {selected === item.id
                ? "Close defence"
                : item.defence === "Approved"
                ? "Approved defence"
                : item.defence
                ? "Review defence"
                : "Propose defence"}
            </button>
          </div>
          {selected === item.id && <DefenceWorkbench item={item} demo={demo} />}
        </article>
      ))}
    </section>
  );
}
