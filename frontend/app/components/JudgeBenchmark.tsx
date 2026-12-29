"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { incidentDemo } from "@/app/lib/incidentDemo";
import {
  benchmark,
  consensusRows,
  demoRows,
  parseBatch,
  type Example,
} from "@/app/lib/judgeBenchmark";
import { dollars, pct, type Report } from "@/app/lib/judgeMonitor";

export function JudgeBenchmark({ demo }: { demo: boolean }) {
  const [omit, setOmit] = useState<string[]>([]);
  const [report, setReport] = useState<Report>();
  const [risk, setRisk] = useState("");
  const [batch, setBatch] = useState<Example[]>();
  const [version, setVersion] = useState("");
  const [error, setError] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (demo) return;
    const ctrl = new AbortController();
    setError(false);
    fetch("/api/judge-monitor" + (version ? "?version=" + version : ""), {
      signal: ctrl.signal,
      cache: "no-store",
    })
      .then((res) => {
        if (!res.ok) throw Error();
        return res.json();
      })
      .then((data) => {
        if (!ctrl.signal.aborted) setReport(data);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) setError(true);
      });
    return () => ctrl.abort();
  }, [version, demo]);

  async function load(file: File) {
    setBusy(true);
    setInvalid(false);
    setBatch(undefined);
    setRisk("");
    try {
      if (file.size > 4_000_000) throw Error();
      setBatch(parseBatch(await file.text()));
    } catch {
      setInvalid(true);
    } finally {
      setBusy(false);
    }
  }

  const rows = demo
    ? demoRows()
    : (batch ?? (report ? consensusRows(report) : []));
  const { board, n, best, disagreement, excluded } = benchmark(
    rows,
    risk,
    batch || demo ? [] : omit,
  );
  const max = Math.max(...board.map((x) => x.usd ?? 0), 0.000001);

  return (
    <section className="space-y-4 text-sm">
      <div className="card space-y-3 p-5">
        <h2 className="text-lg font-semibold">Judge benchmark lab</h2>
        {demo ? (
          <p className="text-fg-muted">
            Demo · Fictional votes, costs and timings. In{" "}
            <Link className="text-signal" href={incidentDemo.replay}>
              {incidentDemo.id}
            </Link>
            , Orion 2 and Cedar missed a duplicate ${incidentDemo.amount}{" "}
            refund.{" "}
            <Link className="text-signal" href={incidentDemo.release}>
              Verify the fix →
            </Link>
          </p>
        ) : (
          <div className="space-y-3">
            <p>
              Compare recorded votes against human consensus, or{" "}
              <a
                className="text-signal"
                href="https://doc.tracely-ai.com/product/consensus#judge-benchmark-lab"
              >
                rerun approved examples locally
              </a>{" "}
              and import the JSON. Files stay in this tab.
            </p>
            <label>
              Import results{" "}
              <input
                disabled={busy}
                type="file"
                accept=".json"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) void load(file);
                  e.target.value = "";
                }}
              />
            </label>
            {invalid && (
              <p role="alert" className="text-fail">
                Invalid report. Choose a complete tracely.judges.v1 file up to 4
                MB.
              </p>
            )}
            {batch ? (
              <p>
                Imported results · Self-reported{" "}
                <button
                  className="btn-ghost"
                  onClick={() => {
                    setBatch(undefined);
                    setRisk("");
                  }}
                >
                  Clear import
                </button>
              </p>
            ) : error ? (
              <p role="alert">Reference sets unavailable. Try refreshing.</p>
            ) : !report ? (
              <p>Loading consensus…</p>
            ) : (
              <label className="block">
                Reference set{" "}
                <select
                  className="input w-auto"
                  value={version}
                  onChange={(e) => {
                    setVersion(e.target.value);
                    setOmit([]);
                    setReport(undefined);
                    setRisk("");
                  }}
                >
                  <option value="">Live consensus</option>
                  {report.versions.map((v) => (
                    <option key={v.version} value={v.version}>
                      v{v.version}
                    </option>
                  ))}
                </select>
                {report.truncated && " Latest 1,000 reviewed runs only."}
              </label>
            )}
          </div>
        )}
        {report && !batch && !!rows.length && (
          <details>
            <summary className="cursor-pointer text-signal">
              Choose matching judges
            </summary>
            <div className="flex flex-wrap gap-4 pt-3">
              {[...new Set(rows.flatMap((r) => Object.keys(r.votes)))].map(
                (name) => (
                  <label key={name}>
                    <input
                      type="checkbox"
                      checked={!omit.includes(name)}
                      onChange={(e) =>
                        setOmit(
                          e.target.checked
                            ? omit.filter((m) => m !== name)
                            : [...omit, name],
                        )
                      }
                    />{" "}
                    {name}
                  </label>
                ),
              )}
            </div>
          </details>
        )}
        {!!rows.length && (
          <div className="flex flex-wrap items-center gap-4">
            <label>
              Risk category{" "}
              <select
                className="input w-auto"
                value={risk}
                onChange={(e) => setRisk(e.target.value)}
              >
                <option value="">All risks</option>
                {[...new Set(rows.map((r) => r.risk))].map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </label>
            <span>
              {n} shared examples · {excluded} excluded
            </span>
          </div>
        )}
      </div>
      {!n ? (
        (report || batch) && (
          <p>
            No matching votes. Collect human consensus on the same examples for
            every judge, or import a batch.
          </p>
        )
      ) : (
        <>
          <div className="card space-y-3 overflow-x-auto p-5">
            <h3 className="font-semibold">Accuracy and cost</h3>
            <table className="w-full whitespace-nowrap text-right text-xs tabular-nums">
              <thead className="text-fg-muted">
                <tr>
                  {[
                    "Judge",
                    "Accuracy",
                    "False alarms",
                    "Misses",
                    "Order flips",
                    "Repeat flips",
                    "Mean cost",
                    "Mean time",
                  ].map((h) => (
                    <th className="px-2 pb-2 first:text-left" key={h}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {board.map((j) => (
                  <tr key={j.name} className="border-t border-line">
                    <th className="p-2 text-left">{j.name}</th>
                    <td className="p-2">
                      {pct(j.rate)}
                      <div
                        className="mt-1 h-1 rounded bg-signal"
                        style={{ width: pct(j.rate) }}
                      />
                    </td>
                    {[j.fp, j.fn, pct(j.swapped), pct(j.repeat)].map((x, i) => (
                      <td className="p-2" key={i}>
                        {x}
                      </td>
                    ))}
                    <td className="p-2">
                      {j.usd == null ? "—" : dollars(j.usd)}
                      {j.usd != null && (
                        <div
                          className="mt-1 h-1 rounded bg-fg-muted"
                          style={{ width: pct(j.usd / max) }}
                        />
                      )}
                    </td>
                    <td className="p-2">
                      {j.ms == null ? "—" : Math.round(j.ms) + " ms"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-xs text-fg-muted">
              Flips show changed decisions after reversing choices or repeating
              the prompt. Order sensitivity can include random variation. Dashes
              mean no measurement.
            </p>
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="card space-y-3 p-5">
              <h3 className="font-semibold">
                Suggested judges · {risk || "All risks"}
              </h3>
              {best ? (
                <>
                  <strong className="block text-lg text-signal">
                    {best.name}
                  </strong>
                  <p>
                    {pct(best.rate)} accuracy · {best.fn} missed failures ·{" "}
                    {best.fp} false alarms
                  </p>
                </>
              ) : (
                <p>At least 20 shared examples with both labels required.</p>
              )}
              <p className="text-xs text-fg-muted">
                Highest sample accuracy among individual judges
                {board.length <= 8 ? " and three-judge majorities" : ""}. Fewer
                misses break ties. Validate on separate examples before changing
                a release gate.
              </p>
            </div>
            <div className="card min-w-0 space-y-3 overflow-x-auto p-5">
              <h3 className="font-semibold">Pairwise disagreement</h3>
              <table className="w-full text-center text-xs">
                <thead>
                  <tr>
                    <th scope="col">Judge</th>
                    {board.map((j) => (
                      <th key={j.name} className="p-2">
                        {j.name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {board.map((a) => (
                    <tr key={a.name}>
                      <th className="p-2 text-left">{a.name}</th>
                      {board.map((b) => {
                        const delta = disagreement(a.name, b.name)!;
                        return (
                          <td
                            key={b.name}
                            className="rounded p-2"
                            style={{
                              backgroundColor:
                                "rgba(245,158,11," +
                                Math.min(0.55, delta * 2) +
                                ")",
                            }}
                          >
                            {a === b ? "—" : pct(delta)}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
