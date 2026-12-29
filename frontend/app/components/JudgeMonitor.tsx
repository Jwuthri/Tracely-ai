"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { demoMonitor, dollars, pct, score, trend, type Report } from "@/app/lib/judgeMonitor";

const endpoint = "/api/judge-monitor";
const field = "ml-2 rounded-md border border-line bg-ink-800 px-2 py-1.5 text-fg max-w-full";
const change = (delta: number | null) =>
  delta === null ? "—" : (delta > 0 ? "+" : "") + Number(delta.toFixed(1)) + " pp";

function periodEnd(asOf: string, index: number) {
  const date = new Date(asOf);
  date.setUTCDate(date.getUTCDate() - index * 30);
  return date.toLocaleDateString("en-US", { timeZone: "UTC", month: "short", day: "numeric" });
}

export function JudgeMonitor({ demo }: { demo: boolean }) {
  const [version, setVersion] = useState(0);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [revision, setRevision] = useState(0);
  const [floor, setFloor] = useState(90);

  useEffect(() => {
    if (demo || busy) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const res = await fetch(endpoint + (version ? "?version=" + version : ""), {
          signal,
          cache: "no-store",
        });
        if (!res.ok) throw new Error();
        const data: Report = await res.json();
        if (!signal.aborted) {
          setReport(data);
          setError("");
        }
      } catch {
        if (!signal.aborted) {
          setReport(null);
          setError("Could not load judge monitoring.");
        }
      } finally {
        if (!signal.aborted && !version) timer = setTimeout(load, 60000);
      }
    }
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [demo, version, revision, busy]);

  const data = demo ? demoMonitor(version === 1, saved) : report;

  function choose(v: number) {
    setReport(null);
    setSaveError("");
    setError("");
    setVersion(v);
  }

  async function freeze() {
    if (!data) return;
    if (demo) {
      setSaved(true);
      choose(2);
      return;
    }
    setSaveError("");
    setBusy(true);
    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ digest: data.digest }),
      });
      const result = await res.json();
      if (!res.ok)
        throw new Error(typeof result.detail === "string" ? result.detail : "Could not save reference set.");
      choose(result.version);
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "Could not save reference set.");
    } finally {
      setBusy(false);
    }
  }

  const frozen = data?.versions.find((v) => v.digest === data.digest);
  return (
    <section className="space-y-4 text-xs text-fg-muted" aria-label="Judge monitoring">
      {demo && (
        <p className="text-signal">
          Demo · Fictional judge votes and prices. Saved sets reset when you leave.
        </p>
      )}
      {saveError && (
        <p role="alert" className="text-warn">
          {saveError}
        </p>
      )}
      {error && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-warn">
          {error}
          <button className="btn-ghost" onClick={() => setRevision((r) => r + 1)}>
            Retry
          </button>
          {version > 0 && (
            <button className="btn-ghost" onClick={() => choose(0)}>
              Back to live
            </button>
          )}
        </div>
      )}
      {!data ? (
        !error && <p role="status">Loading judge votes…</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <label>
              Reference set
              <select
                className={field}
                disabled={busy}
                value={version}
                onChange={(e) => choose(Number(e.target.value))}
              >
                <option value={0}>Live sample</option>
                {data.versions.map((v) => (
                  <option key={v.version} value={v.version}>
                    v{v.version} · {v.saved.slice(0, 10)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Agreement floor
              <select className={field} value={floor} onChange={(e) => setFloor(Number(e.target.value))}>
                {[80, 85, 90, 95].map((n) => (
                  <option key={n} value={n}>
                    {n}%
                  </option>
                ))}
              </select>
            </label>
            {!version && !!data.groups.length && (
              <button className="btn-ghost sm:ml-auto" disabled={busy || !!frozen} onClick={freeze}>
                {busy ? "Saving…" : frozen ? "Saved as v" + frozen.version : "Save reference set"}
              </button>
            )}
          </div>
          <p>
            {version ? "Frozen" : "Live · Saves all audits"} · Through {data.asOf.slice(0, 10)} UTC
            {!demo && !version && " · Updates every minute"}
            {data.truncated && " · Limited to the latest 1,000 reviewed trials"}
          </p>
          {data.groups.length ? (
            <Results key={version} report={data} floor={floor} />
          ) : (
            <div className="card p-6">
              <h2 className="mb-2 text-sm font-medium text-fg">Waiting for human consensus</h2>
              Measure trials from the last 120 days need a majority from at least two reviewers.{" "}
              <Link href="/calibration?view=consensus" className="text-signal">
                Review trials →
              </Link>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Results({ report, floor }: { report: Report; floor: number }) {
  const [selected, setSelected] = useState("");
  const [other, setOther] = useState("");
  const [dimension, setDimension] = useState("");
  const dimensions = [...new Set(report.groups.map((g) => g.dimension))].sort();
  const filter = dimensions.includes(dimension) ? dimension : "";
  const groups = report.groups.filter((g) => !filter || g.dimension === filter);
  const rows = [...new Set(groups.flatMap((g) => Object.keys(g.panel)))]
    .map((m) => trend(groups, m, floor))
    .sort((a, b) => (a.current.rate ?? 2) - (b.current.rate ?? 2) || a.model.localeCompare(b.model));
  const focus = rows.find((r) => r.model === selected) ?? rows[0];
  if (!focus) return <p>No judge votes available.</p>;
  const alternatives = rows.filter((r) => r !== focus).reverse();
  const paired = (name: string) =>
    groups.filter((g) => !g.period && Object.hasOwn(g.panel, focus.model) && Object.hasOwn(g.panel, name));
  const compare =
    alternatives.find((r) => r.model === other) ??
    alternatives.find((r) => paired(r.model).length) ??
    alternatives[0];
  const matches = compare ? paired(compare.model) : [];
  const left = score(matches, focus.model);
  const alerts = rows.filter((r) => ["Drift", "Below floor"].includes(r.status));
  const changes = [2, 1, 0].map((i) => {
    const added = rows.filter((r) => r.periods[i].n && !r.periods[i + 1].n);
    const missing = rows.filter((r) => !r.periods[i].n && r.periods[i + 1].n);
    if (
      (!added.length && !missing.length) ||
      !rows.some((r) => r.periods[i].n) ||
      !rows.some((r) => r.periods[i + 1].n)
    )
      return null;
    return (
      <p key={i}>
        Window ending {periodEnd(report.asOf, i)}
        {!!added.length && " · " + added.map((r) => r.model).join(", ") + " entered the sample"}
        {!!missing.length && " · " + missing.map((r) => r.model).join(", ") + " left the sample"}
      </p>
    );
  });
  const active = rows.filter((r) => r.current.n);
  const limited = active.some((r) => r.status !== "Stable");
  return (
    <>
      <div className="card space-y-4 p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-medium text-fg">Agreement with human reviewers</h2>
          {dimensions.length > 1 && (
            <label>
              Behaviour
              <select value={filter} className={field} onChange={(e) => setDimension(e.target.value)}>
                <option value="">All behaviours</option>
                {dimensions.map((d) => (
                  <option key={d}>{d}</option>
                ))}
              </select>
            </label>
          )}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full whitespace-nowrap text-right tabular-nums">
            <thead>
              <tr className="[&>th]:pb-3 [&>th]:pr-4 [&>th]:font-normal">
                <th className="text-left">Judge</th>
                {[3, 2, 1, 0].map((i) => (
                  <th key={i}>{periodEnd(report.asOf, i)}</th>
                ))}
                <th>Change</th>
                <th>Examples</th>
                <th>Misses</th>
                <th>False alarms</th>
                <th>Est. cost</th>
                <th>Signal</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const { current, model, status } = row;
                return (
                  <tr
                    key={model}
                    className={
                      "border-t border-line [&>td]:py-3 [&>td]:pr-4 " +
                      (focus === row ? "bg-signal/5 text-fg" : "")
                    }
                  >
                    <th className="pr-5 text-left">
                      <button
                        aria-pressed={focus === row}
                        className={focus === row ? "text-signal" : "text-fg hover:underline"}
                        onClick={() => {
                          setSelected(model);
                          setOther("");
                        }}
                      >
                        {model}
                      </button>
                    </th>
                    {[3, 2, 1, 0].map((i) => {
                      const { n, rate } = row.periods[i];
                      return (
                        <td key={i} title={n + " examples"} className={i === 0 ? "font-medium text-fg" : ""}>
                          {pct(rate)}
                          <div className="mt-1 h-1 w-full rounded bg-ink-800">
                            {rate !== null && (
                              <div
                                style={{ width: pct(rate) }}
                                className={
                                  "h-full rounded " +
                                  (n < 10 ? "bg-fg-muted" : rate * 100 < floor ? "bg-warn" : "bg-signal")
                                }
                              />
                            )}
                          </div>
                        </td>
                      );
                    })}
                    <td>{change(row.delta)}</td>
                    <td>{current.n}</td>
                    <td>{current.n ? current.fn : "—"}</td>
                    <td>{current.n ? current.fp : "—"}</td>
                    <td>{dollars(report.prices[model])}</td>
                    <td className={alerts.includes(row) ? "text-warn" : status === "Stable" ? "text-ok" : ""}>
                      {current.n ? status : "No recent votes"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {changes}
        <p>
          Each date ends a 30-day window. Counts cover the latest window. Dashes indicate missing votes or
          insufficient history. Cost assumes 10k input and 1k output tokens per judge.
        </p>
        <div className="border-t border-line pt-4" role="status">
          <strong className={alerts.length ? "text-warn" : "text-fg"}>
            {alerts.length
              ? "Review before release"
              : !active.length || limited
                ? "Insufficient evidence"
                : "No drift alerts"}
          </strong>
          {alerts.length > 0 &&
            " · " + alerts.map((r) => r.model + " (" + r.status.toLowerCase() + ")").join(", ")}
          <p className="mt-1">
            Advisory only. A drop of 10 percentage points or more flags drift. Each period needs 10 examples
            for comparison. Changes in sample mix can affect scores.
          </p>
        </div>
      </div>
      {compare && (
        <div className="card space-y-3 p-5">
          <div className="flex flex-wrap items-center gap-3">
            <h3 className="text-sm font-medium text-fg">{focus.model}</h3>
            <label>
              Compare with
              <select className={field} value={compare.model} onChange={(e) => setOther(e.target.value)}>
                {alternatives.map((r) => (
                  <option key={r.model}>{r.model}</option>
                ))}
              </select>
            </label>
          </div>
          {left.n ? (
            <p className="text-sm">
              <strong className="text-fg">
                {pct(left.rate)} vs {pct(score(matches, compare.model).rate)}
              </strong>{" "}
              agreement on {left.n} shared examples in the latest window.
            </p>
          ) : (
            <p>No shared examples in the latest window.</p>
          )}
          <p>Select a judge in the table to compare votes on identical behaviours and trials.</p>
        </div>
      )}
    </>
  );
}
