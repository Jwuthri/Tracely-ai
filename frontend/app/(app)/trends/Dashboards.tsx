"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { errorText, NEW_ID, STARTER_ID, type Chart, type Dashboard, type Library } from "@/app/lib/metrics";
import { ChartEditor } from "./ChartEditor";
import { Filters } from "./Filters";
import { MetricChart } from "./MetricChart";

const MAX_CHARTS = 24;

export function Dashboards({ library, board, range, days, missing }: {
  library: Library; board: Dashboard; range: { start: string; end: string };
  /** The preset range in view, which a save keeps. Null for custom dates. */
  days: number | null; missing: boolean;
}) {
  const router = useRouter();
  const project = library.project_id;
  const builtIn = board.id === STARTER_ID, fresh = board.id === NEW_ID;
  const [name, setName] = useState(board.name);
  const [filters, setFilters] = useState(board.config.filters);
  const [charts, setCharts] = useState(board.config.charts);
  const [editing, setEditing] = useState(fresh);
  const [open, setOpen] = useState<Chart | "new" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const nameInput = useRef<HTMLInputElement>(null);
  const dirty = JSON.stringify([name, filters, charts]) !== JSON.stringify([board.name, board.config.filters, board.config.charts]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const leave = () => !dirty || window.confirm("Discard your unsaved changes to this dashboard?");
  const show = (id: string) => router.push("/trends?view=dashboards&board=" + encodeURIComponent(id), { scroll: false });

  async function send(method: string, path: string, body?: object) {
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/dashboards" + path, {
        method, headers: { "Content-Type": "application/json", "X-Expected-Project": project },
        body: body && JSON.stringify(body),
      });
      const data = await response.json().catch(() => null);
      if (response.ok) return data as Dashboard;
      setStale(response.status === 409 && method === "PUT");
      setError(errorText(data, "Couldn’t save this dashboard. Try again."));
    } catch {
      setError("Couldn’t reach the server. Your changes are still here. Try again.");
    } finally {
      setBusy(false);
    }
    return null;
  }

  async function save(copy: boolean) {
    const title = name.trim();
    if (!title) {
      setError("Enter a name.");
      setEditing(true);
      requestAnimationFrame(() => nameInput.current?.focus());
      return;
    }
    const config = { days: days ?? board.config.days, filters, charts };
    const unique = copy && library.dashboards.some(d => d.name === title) ? title.slice(0, 95) + " copy" : title;
    const saved = copy ? await send("POST", "", { name: unique, config })
      : await send("PUT", "/" + encodeURIComponent(board.id), { name: title, config, revision: board.revision });
    if (!saved) return;
    setStale(false);
    setEditing(false);
    show(saved.id);
    router.refresh();
  }

  async function remove() {
    if (!window.confirm(`Delete “${board.name}” for everyone in this workspace? This can’t be undone.`)) return;
    if (!(await send("DELETE", "/" + encodeURIComponent(board.id)))) return;
    router.push("/trends?view=dashboards", { scroll: false });
    router.refresh();
  }

  function discard() {
    setName(board.name); setFilters(board.config.filters); setCharts(board.config.charts);
    setError(""); setStale(false); setEditing(false);
    if (fresh) router.push("/trends?view=dashboards", { scroll: false });
  }

  const move = (i: number, by: number) => setCharts(all => {
    const next = [...all];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    return next;
  });
  const copyFirst = builtIn || fresh;

  return (
    <div className="space-y-4">
      {missing && <p role="alert" className="card p-4 text-sm">That dashboard isn’t in this workspace. It may have been deleted. Showing “{board.name}”.</p>}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {editing ? (
          <input ref={nameInput} aria-label="Dashboard name" placeholder="Dashboard name" maxLength={100} autoFocus={fresh}
            className="input !w-56 max-w-full" value={name} onChange={e => setName(e.target.value)} />
        ) : (
          <select aria-label="Dashboard" className="input !w-56 max-w-full" value={board.id} onChange={e => { if (leave()) show(e.target.value); }}>
            {library.dashboards.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
        )}
        <Filters label="Dashboard filters" filters={filters} onChange={setFilters} range={range} project={project} max={5} />
        {library.can_edit && (
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {editing && board.can_delete && <button type="button" className="btn-ghost" disabled={busy} onClick={remove}>Delete</button>}
            {editing && <button type="button" className="btn-ghost" disabled={charts.length >= MAX_CHARTS}
              title={charts.length >= MAX_CHARTS ? `A dashboard holds up to ${MAX_CHARTS} charts` : undefined} onClick={() => setOpen("new")}>+ Chart</button>}
            {!editing && !dirty && <button type="button" className="btn-ghost" onClick={() => show(NEW_ID)}>New dashboard</button>}
            {!editing && <button type="button" className="btn-ghost" onClick={() => { setEditing(true); if (builtIn) setName("My dashboard"); }}>{builtIn ? "Customize" : "Edit"}</button>}
            {(editing || dirty) && <button type="button" className="btn-ghost" disabled={busy} onClick={() => leave() && discard()}>{dirty ? "Discard" : "Cancel"}</button>}
            {(editing || dirty) && <button type="button" className="btn-primary !py-1.5" disabled={busy || (!dirty && !copyFirst && days === board.config.days)}
              onClick={() => save(copyFirst)}>{busy ? "Saving…" : copyFirst ? "Save dashboard" : "Save for everyone"}</button>}
          </div>
        )}
      </div>
      {error && <p role="alert" className="text-sm text-warn">{error}{stale && <>
        {" "}<button type="button" className="text-signal hover:underline" disabled={busy} onClick={() => save(true)}>Save mine as a copy</button></>}</p>}
      {editing && <p className="text-xs text-fg-muted">
        Saved dashboards are shared with the workspace and open with {days ? `the last ${days} days` : `their saved range, the last ${board.config.days} days`}.
      </p>}
      {!charts.length && (
        <section className="card px-6 py-12 text-center">
          <h2 className="font-display text-lg font-semibold">{editing ? "Add your first chart" : "This dashboard has no charts"}</h2>
          <p className="mt-1 text-sm text-fg-muted">Pick a measure, how to group it, and how to draw it.</p>
          {library.can_edit && <button type="button" className="btn-primary mt-5" onClick={() => { setEditing(true); setOpen("new"); }}>Add chart</button>}
        </section>
      )}
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
        {charts.map((chart, i) => {
          const small = chart.type === "number";
          return (
            <div key={chart.id} className={`min-w-0 ${small ? chart.wide ? "col-span-2" : "" : `col-span-2 ${chart.wide ? "xl:col-span-4" : ""}`}`}>
              <MetricChart chart={chart} filters={filters} range={range} project={project} actions={editing && <span className="flex items-center">
                <Act label={`Move ${chart.title} earlier`} disabled={!i} onClick={() => move(i, -1)}>←</Act>
                <Act label={`Move ${chart.title} later`} disabled={i === charts.length - 1} onClick={() => move(i, 1)}>→</Act>
                <Act label={`Edit ${chart.title}`} onClick={() => setOpen(chart)}>Edit</Act>
                <Act label={`Remove ${chart.title}`} onClick={() => setCharts(charts.filter(c => c.id !== chart.id))}>×</Act>
              </span>} />
            </div>
          );
        })}
      </div>
      {open && <ChartEditor initial={open === "new" ? null : open} filters={filters} range={range} project={project} onDone={done => {
        setOpen(null);
        if (done) setCharts(all => all.some(c => c.id === done.id) ? all.map(c => c.id === done.id ? done : c) : [...all, done]);
      }} />}
    </div>
  );
}

function Act({ label, children, ...rest }: { label: string } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="button" aria-label={label} title={label} {...rest}
    className="min-h-7 min-w-7 rounded px-1.5 hover:bg-hilite/[.06] hover:text-fg disabled:opacity-30">{children}</button>;
}
