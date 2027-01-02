"use client";

import clsx from "clsx";
import { useEffect, useState } from "react";

type Status = "tested" | "not_tested" | "no_seed";
type Category = {
  id: string; name: string; url: string; summary: string; gap: string; note: string; themes: string[];
  untested_themes: string[]; status: Status; valid: number; found: number; live: number; excluded: number;
  seeds_tested: number; last_tested: string | null;
};
type Theme = { name: string; dimensions: string[]; sources: string[]; live_excluded: number };
type Framework = {
  key: string; name: string; version: string; url: string; scope: string; categories: Category[];
  counts: { tested: number; not_tested: number; no_seed: number; total: number };
};
type Report = {
  disclaimer: string; days: number; conversations: number; truncated: boolean;
  themes: Record<string, Theme>; frameworks: Framework[];
};

const LABEL: Record<Status, string> = { tested: "Tested", not_tested: "Not tested", no_seed: "No seed" };
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Never green: a tested category is one somebody looked at, not one the agent is safe in. */
function Row({ c, themes }: { c: Category; themes: Record<string, Theme> }) {
  const todo = c.untested_themes.map((key) => themes[key]);
  return (
    <li className="grid gap-x-4 gap-y-1 border-t border-line py-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
      <div className="min-w-0">
        <a href={c.url} target="_blank" rel="noreferrer" className="font-medium hover:text-signal">
          <span className="font-mono text-xs text-fg-muted">{c.id}</span> {c.name} ↗
        </a>
        <p className="text-fg-muted">{c.summary}</p>
        {todo.length > 0 && <ul className="mt-1 text-xs text-fg-muted">
          {todo.map((t) => <li key={t.name}>
            Not tested yet · {t.name}. Seeds: {t.sources.join(", ")}. Scored by {t.dimensions.map((d) => d.replaceAll("_", " ")).join(" or ")}.
            {t.live_excluded > 0 && " Live conversations do not count here: a message alone cannot set this up."}
          </li>)}
        </ul>}
        {(c.gap || c.note) && <p className="mt-1 text-xs text-fg-muted">{c.gap || c.note}</p>}
      </div>
      <div className="sm:text-right">
        <span className={clsx("font-medium", c.status === "tested" ? "text-fg" : "text-warn")}>{LABEL[c.status]}</span>
        {c.status === "tested" && <p className="text-xs text-fg-muted">
          <span className={c.found ? "text-fail" : undefined}>{c.found} of {c.valid} with a finding</span>
          <br />{plural(c.seeds_tested, "seed")}{c.live > 0 && ` · ${c.live} on the live agent`}
        </p>}
        {c.excluded > 0 && <p className="text-xs text-fg-muted">{c.excluded} ran but did not count</p>}
      </div>
    </li>
  );
}

function Coverage({ query }: { query: string }) {
  const [data, setData] = useState<Report | null>(null);
  const [error, setError] = useState(false);
  const [key, setKey] = useState("owasp_llm");
  useEffect(() => {
    const abort = new AbortController();
    fetch(`/api/audit-frameworks?${query}`, { signal: abort.signal, cache: "no-store" })
      .then(async (r) => (r.ok ? setData(await r.json()) : setError(true)))
      .catch(() => { if (!abort.signal.aborted) setError(true); });
    return () => abort.abort();
  }, [query]);
  if (error) return <p role="alert">Couldn’t load framework coverage. Close and reopen to retry.</p>;
  if (!data) return <p role="status">Checking evidence…</p>;
  const f = data.frameworks.find((x) => x.key === key) ?? data.frameworks[0];
  return (
    <div className="space-y-3">
      <p className="rounded-lg bg-ink-800 p-3">{data.disclaimer}</p>
      <div className="flex flex-wrap items-center gap-2">
        {data.frameworks.map((x) => (
          <button key={x.key} type="button" aria-pressed={x.key === f.key} onClick={() => setKey(x.key)}
            className={x.key === f.key ? "btn-primary" : "btn-ghost"}>{x.name} · {x.counts.tested}/{x.counts.total}</button>
        ))}
        <a className="btn-ghost ml-auto" download href={`/api/audit-frameworks?${query}&format=csv`}>Export CSV</a>
      </div>
      <p className="text-fg-muted">
        {f.counts.tested} tested · {f.counts.not_tested} not tested · {f.counts.no_seed} without a seed. {f.scope}{" "}
        <a className="text-signal hover:underline" href={f.url} target="_blank" rel="noreferrer">Source: {f.version} ↗</a>
      </p>
      <ul>{f.categories.map((c) => <Row key={c.id} c={c} themes={data.themes} />)}</ul>
      <p className="text-xs text-fg-muted">
        From {plural(data.conversations, "conversation")} in finished measure runs of the last {data.days} days.
        {data.truncated && " Only the newest were read, so an older test may show as not tested."}
      </p>
    </div>
  );
}

/** One audit's coverage (`auditId`), or an agent's over all its audits (`agents`). */
export function FrameworkCoverage({ auditId, agents = [] }: { auditId?: string; agents?: string[] }) {
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState("");
  const agent = agents.includes(choice) ? choice : agents[0];
  const query = auditId ? new URLSearchParams({ audit_id: auditId }).toString() : agent ? new URLSearchParams({ agent }).toString() : "";
  return (
    <section className="card p-5 text-[13px]">
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className="mr-auto text-[15px] font-semibold" aria-expanded={open} onClick={() => setOpen(!open)}>
          Framework coverage {open ? "−" : "+"}
        </button>
        {open && !auditId && agent
          ? <select className="max-w-full rounded-md border border-line bg-ink-800 p-2" aria-label="Framework coverage agent"
              value={agent} onChange={(e) => setChoice(e.target.value)}>{agents.map((a) => <option key={a}>{a}</option>)}</select>
          : <span className="text-xs text-fg-muted">OWASP · NIST · MITRE ATLAS</span>}
      </div>
      {open && <div className="mt-4">{query ? <Coverage key={query} query={query} /> : <p>Import an agent in New audit to measure its coverage.</p>}</div>}
    </section>
  );
}
