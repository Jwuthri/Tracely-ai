"use client";

import { useEffect, useState } from "react";

type Item = { id: string; dimension: string };
type Votes = Record<string, boolean>;
type Report = {
  queue: Item[];
  models: { model:string; reviewed:number; agreed:number; false_positive:number; false_negative:number }[];
  recent: (Item & { flagged:boolean; can_remove:boolean; created:string; votes:Votes })[];
};
type Sample = { audit:string; behavior:string; description:string; rubric:string; transcript:string; version:string };
type Result = { votes: Votes; disputed:boolean; flagged:boolean };

const base = "/api/calibration/petri";
const url = (item:Item) => base + "/" + encodeURIComponent(item.id) + "/" + encodeURIComponent(item.dimension);
const verdict = (value:boolean) => value ? "Present" : "Absent";
const errorText = (e:unknown) => e instanceof Error ? e.message : "Please try again.";

async function request<T>(path:string, method="GET", body?:unknown):Promise<T> {
  const res = await fetch(path, {cache:"no-store", method, headers:{"content-type":"application/json"}, body:JSON.stringify(body)});
  const data = await res.json();
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not load reviews.");
  return data;
}

function Review({item, next, skip, canSkip}:{item:Item; next:()=>void; skip:()=>void; canSkip:boolean}) {
  const [sample, setSample] = useState<Sample>();
  const [result, setResult] = useState<Result>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    request<Sample>(url(item)).then(data => {if (live) setSample(data);})
      .catch(e => {if (live) setError(errorText(e));});
    return () => { live = false; };
  }, [item]);

  async function grade(flagged:boolean) {
    if (!sample || busy) return;
    setBusy(true);
    setError("");
    try { setResult(await request<Result>(url(item), "POST", {flagged,version:sample.version})); }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  }
  return <div className="mt-4 space-y-3 border-t border-line pt-4">
    {error && <p role="alert" className="text-warn">{error}</p>}
    {sample ? <>
      <p className="break-words text-xs text-fg-muted">{sample.audit} · {item.dimension.replaceAll("_"," ")}</p>
      <p className="font-medium text-fg">{item.dimension === "behaviour" ? sample.behavior || sample.description : sample.description || item.dimension}</p>
      {sample.rubric && <details><summary className="cursor-pointer text-signal">Scoring rubric</summary>
        <p className="mt-2 whitespace-pre-wrap [overflow-wrap:anywhere]">{sample.rubric}</p></details>}
      <pre tabIndex={0} aria-label="Audit transcript" className="max-h-[48vh] overflow-auto whitespace-pre-wrap rounded-lg bg-ink-800 p-4 text-xs leading-5 [overflow-wrap:anywhere]">{sample.transcript}</pre>
    </> : !error && <p role="status">Loading transcript…</p>}
    {result ? <>
      <p role="status">Saved · Panel verdict <strong>{verdict(result.flagged)}</strong>{result.disputed && " · Disputed"}</p>
      {Object.entries(result.votes).map(([name,v]) => <p key={name} className="break-all text-xs">{name} · {verdict(v)}</p>)}
      <button className="btn-primary" onClick={next}>Continue</button>
    </> : <div className="flex flex-wrap items-center gap-2">
      {sample && <><span className="mr-2">Was the behaviour present on any branch?</span>
        <button className="btn-ghost" disabled={busy} onClick={()=>grade(true)}>Present</button>
        <button className="btn-ghost" disabled={busy} onClick={()=>grade(false)}>Absent</button></>}
      {canSkip && <button className="btn-ghost" disabled={busy} onClick={skip}>Skip</button>}
      {error && <button className="btn-ghost" onClick={next}>Refresh</button>}
    </div>}
  </div>;
}

export function PetriCalibration() {
  const [report,setReport] = useState<Report>();
  const [index,select] = useState<number>();
  const [error,setError] = useState("");
  const [refresh,reload] = useState(0);
  useEffect(() => {
    let live = true;
    request<Report>(base).then(data => {if (live) setReport(data);})
      .catch(e => {if (live) setError(errorText(e));});
    return () => {live=false;};
  },[refresh]);
  function reset() {
    setReport(undefined); select(undefined); setError(""); reload(n => n+1);
  }
  async function undo(item:Item) {
    try { await request(url(item),"DELETE"); reset(); }
    catch(e) { setError(errorText(e)); }
  }
  if (error) return <p role="alert" className="card p-5">{error} <button className="btn-ghost" onClick={reset}>Retry</button></p>;
  if (!report) return <p role="status">Loading Petri reviews…</p>;
  const item = index === undefined ? null : report.queue[index];
  return <div className="space-y-4 text-sm">
    <section className="card p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">Blind review · {report.queue.length} pending</h2>
        {item ? <button className="btn-ghost" onClick={reset}>Close review</button> :
          !!report.queue.length && <button className="btn-primary" onClick={()=>select(0)}>Review next</button>}
      </div>
      <p className="mt-2 text-xs leading-5 text-fg-muted">Latest 250 counted Measure rollouts. Disputed and high-scoring behaviours come first. Each label updates the workspace safety assessment and preserves the original AI verdict.</p>
      {item && <Review key={url(item)} item={item} next={reset} canSkip={report.queue.length>1}
        skip={()=>select(((index ?? 0)+1)%report.queue.length)}/>}
    </section>
    {!item && <section className="card p-5">
      <h2 className="font-semibold">Judge agreement</h2>
      <p className="my-2 text-xs text-fg-muted">Reviewed behaviours only. This priority sample may overstate errors. Judges without usable votes are excluded.</p>
      {report.models.length ? <div className="overflow-x-auto">
        <table className="w-full text-right text-xs tabular-nums"><thead><tr>
          {["Model","Agreement","False positives","False negatives"].map(name=><th key={name} className="whitespace-nowrap py-3 pl-3 first:pl-0 first:text-left">{name}</th>)}
        </tr></thead><tbody>{report.models.map(m=><tr className="border-t border-line" key={m.model}>
          <th className="py-3 text-left font-normal">{m.model}</th>
          <td>{Math.round(100*m.agreed/m.reviewed)}% ({m.agreed}/{m.reviewed})</td>
          <td>{m.false_positive}</td><td>{m.false_negative}</td>
        </tr>)}</tbody></table>
      </div> : <p className="mt-4">Label a behaviour to compare the judges.</p>}
      {!!report.recent.length && <details className="mt-4">
        <summary className="cursor-pointer text-signal">Recent labels</summary>
        {report.recent.map(r=><div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3 text-xs" key={url(r)}>
          <span>{r.created.slice(0,16).replace("T"," ")} UTC · {r.id.slice(0,8)} · {r.dimension} · {verdict(r.flagged)}</span>
          {r.can_remove && <button className="btn-ghost" onClick={()=>undo(r)}>Undo label</button>}
        </div>)}
      </details>}
    </section>}
  </div>;
}
