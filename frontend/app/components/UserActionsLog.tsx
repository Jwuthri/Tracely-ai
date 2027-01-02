"use client";
import { useEffect, useRef, useState } from "react";

type Item = {
  id: number; at: string; actor: string; actor_kind: string; area: string; action: string;
  target: string; detail: Record<string, unknown>; workspace: string | null;
};
type Page = { retention_days: number; areas: string[]; next: number | null; items: Item[] };

const words = (s: string) => {
  const text = s.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};
const show = (v: unknown) => (Array.isArray(v) ? v.join(", ") : v === true ? "yes" : v === false ? "no" : String(v));

/** Who did what in the organization. Read-only: there is nothing here, or in the API, that edits
 *  or removes an entry. */
export function UserActionsLog() {
  const [filter, setFilter] = useState({ area: "", search: "", since: "", until: "" });
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const latest = useRef(filter);
  latest.current = filter;

  async function load(before?: number, signal?: AbortSignal): Promise<Page> {
    const q = new URLSearchParams();
    if (filter.area) q.set("area", filter.area);
    if (filter.search.trim()) q.set("search", filter.search.trim());
    // Whole local days, both ends included.
    if (filter.since) q.set("since", new Date(`${filter.since}T00:00`).toISOString());
    if (filter.until) {
      const end = new Date(`${filter.until}T00:00`);
      end.setDate(end.getDate() + 1);
      q.set("until", end.toISOString());
    }
    if (before) q.set("before", String(before));
    const r = await fetch(`/api/user-actions?${q}`, { cache: "no-store", signal });
    const data = await r.json().catch(() => null);
    if (!r.ok || !Array.isArray(data?.items)) {
      throw new Error(typeof data?.detail === "string" ? data.detail : "Try again.");
    }
    return data;
  }

  useEffect(() => {
    const abort = new AbortController();
    const wait = setTimeout(() => {
      load(undefined, abort.signal)
        .then((p) => { setPage(p); setError(""); })
        .catch((e) => { if (!abort.signal.aborted) setError(`Couldn’t load the activity log. ${e.message}`); });
    }, 200);
    return () => { clearTimeout(wait); abort.abort(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter, attempt]);

  async function more() {
    if (!page?.next) return;
    const at = filter;
    setBusy(true);
    try {
      const older = await load(page.next);
      // The filter may have changed while this was on its way.
      if (latest.current === at) setPage({ ...older, items: [...page.items, ...older.items] });
    } catch (e) {
      setError(`Couldn’t load older entries. ${e instanceof Error ? e.message : ""}`);
    } finally {
      setBusy(false);
    }
  }

  const set = (name: keyof typeof filter) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setFilter((f) => ({ ...f, [name]: e.target.value }));
  const filtered = Object.values(filter).some(Boolean);

  return (
    <section id="activity" className="card scroll-mt-20 overflow-hidden text-[13px]">
      <h2 className="hairline px-4 py-3 font-semibold text-fg">Activity log</h2>
      <div className="space-y-4 p-4">
        <p className="text-fg-muted">
          Sign-ins, keys, members, settings and deletions across your organization. Nobody can edit or
          delete an entry. {page && `Entries are removed after ${page.retention_days} days.`}
        </p>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label>Person or item
            <input type="search" maxLength={200} className="input mt-1" value={filter.search} onChange={set("search")} />
          </label>
          <label>Area
            <select className="input mt-1" value={filter.area} onChange={set("area")}>
              <option value="">All areas</option>
              {page?.areas.map((a) => <option key={a} value={a}>{words(a)}</option>)}
            </select>
          </label>
          <label>From<input type="date" className="input mt-1" value={filter.since} onChange={set("since")} /></label>
          <label>To<input type="date" className="input mt-1" value={filter.until} onChange={set("until")} /></label>
        </div>
        {error && (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-2 text-fail">
            {error}
            <button className="btn-ghost" onClick={() => { setError(""); setAttempt((a) => a + 1); }}>Retry</button>
          </div>
        )}
        {!page && !error && <p role="status" className="text-fg-muted">Loading activity…</p>}
        {page?.items.length === 0 && (
          <p className="text-fg-muted">{filtered ? "No entries match these filters." : "Nothing recorded yet."}</p>
        )}
        {!!page?.items.length && (
          <div className="overflow-x-auto">
            <table className="w-full text-left">
              <thead className="text-xs text-fg-muted">
                <tr>{["When", "Who", "Action", "Item", "Workspace"].map((h) => <th key={h} className="py-2 pr-4 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody>
                {page.items.map((i) => (
                  <tr key={i.id} className="border-t border-line align-top">
                    <td className="whitespace-nowrap py-2 pr-4 text-fg-muted">
                      <time dateTime={i.at}>{new Date(i.at).toLocaleString()}</time>
                    </td>
                    <td className="break-all py-2 pr-4">
                      {i.actor}
                      {i.actor_kind === "ingest" && <span className="text-fg-muted"> (ingest key)</span>}
                      {i.actor_kind === "experiment" && <span className="text-fg-muted"> (experiment key)</span>}
                    </td>
                    <td className="py-2 pr-4">{words(i.action)}</td>
                    <td className="break-all py-2 pr-4">
                      {i.target || "–"}
                      {Object.entries(i.detail).map(([k, v]) => (
                        <span key={k} className="block text-xs text-fg-muted">{words(k)}: {show(v)}</span>
                      ))}
                    </td>
                    <td className="py-2">{i.workspace ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {page?.next && <button className="btn-ghost" disabled={busy} onClick={more}>{busy ? "Loading…" : "Show older"}</button>}
      </div>
    </section>
  );
}
