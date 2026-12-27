"use client";

import { useEffect, useState } from "react";
import { DocLink } from "@/app/components/DocLink";
import type { VersionHistory } from "@/app/lib/trends";
import { type Anomaly } from "./anomalies";
import { count, dateLabel, type Metric } from "./series";

type Note = { date: string; label: string };
export type Marker = Note & { manual: boolean };

// Explorer is keyed by the server-resolved project. Never read or write an
// unscoped key, including when the optional version endpoint is unavailable.
export function useMarkers(history: VersionHistory | null, dates: string[]) {
  const key = history?.project_id ? "tracely:deployments:" + history.project_id : null;
  const [notes, setNotes] = useState<Note[]>([]);
  const [temporary, setTemporary] = useState(false);
  useEffect(() => {
    if (!key) return;
    try {
      const saved = JSON.parse(localStorage.getItem(key) ?? "[]");
      setNotes(saved.filter((n: Note) => typeof n?.date === "string" && typeof n.label === "string"));
    } catch {
      setTemporary(true);
    }
  }, [key]);

  function update(note: Note, remove: boolean) {
    const next = notes.filter(n => n.date !== note.date || n.label !== note.label);
    if (!remove) next.push({ date: note.date, label: note.label });
    setNotes(next);
    if (!key || temporary) return;
    try {
      localStorage.setItem(key, JSON.stringify(next));
    } catch {
      setTemporary(true);
    }
  }

  const versions = (history?.versions ?? []).map(v => ({
    date: new Date(v.registered_at).toISOString().slice(0, 10),
    label: v.agent + " · " + v.version,
    manual: false,
  }));
  const markers = [...versions, ...notes.map(n => ({ ...n, manual: true }))]
    .filter(m => dates.includes(m.date)).sort((a, b) => b.date.localeCompare(a.date));
  return { markers, update, temporary: temporary || !key, unavailable: !history };
}

type Props = {
  dates: string[];
  selected: number | null;
  findings: { metric: Metric; anomaly: Anomaly }[];
  checked: number;
  timeline: ReturnType<typeof useMarkers>;
  focus: (day: number, metric?: Metric) => void;
};

export function Timeline({ dates, selected, findings, checked, timeline, focus }: Props) {
  const [panel, setPanel] = useState<"anomalies" | "deployments" | null>(null);
  const { markers, temporary, unavailable, update } = timeline;
  const last = dates.length - 1;
  return (
    <div className="border-t border-line px-4 text-xs text-fg-muted sm:px-6">
      <div className="flex flex-wrap gap-x-5">
        <button type="button" className="flex items-center gap-2 py-3 hover:text-fg" aria-expanded={panel === "anomalies"}
          onClick={() => setPanel(panel === "anomalies" ? null : "anomalies")}>
          <span className={`h-2 w-2 rounded-full border ${findings.length ? "border-warn bg-warn" : "border-current"}`} />
          Anomalies {findings.length > 0 && "· " + findings.length} {panel === "anomalies" ? "−" : "+"}
        </button>
        <button type="button" className="flex items-center gap-2 py-3 hover:text-fg" aria-expanded={panel === "deployments"}
          onClick={() => setPanel(panel === "deployments" ? null : "deployments")}>
          <span className={`h-2 w-2 rotate-45 border ${markers.length ? "border-t_agent bg-t_agent" : "border-current"}`} />
          Deployments {markers.length > 0 && "· " + markers.length} {panel === "deployments" ? "−" : "+"}
        </button>
      </div>
      {panel === "anomalies" && (
        <div className="pb-4">
          <p className="mb-2 leading-5">
            {checked === 0 ? "Not enough history. " : !findings.length ? "No anomalies detected on eligible days. " : ""}
            Each metric needs five prior complete days in range with at least 30 traces per day (100 for p99).
            {" "}<DocLink path="/product/trends#automatic-anomalies" />
          </p>
          <div className="max-h-56 overflow-y-auto">
            {findings.map(({ metric, anomaly: a }) => (
              <button key={metric.label + a.day} onClick={() => { focus(a.day, metric); setPanel(null); }}
                className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 border-t border-line py-2 text-left hover:text-fg">
                <span className="text-warn">{dateLabel(dates[a.day])} {a.observed > a.baseline ? "↑" : "↓"}</span>
                <strong className="font-medium text-fg">{metric.label} · {metric.format(a.observed)}</strong>
                <span>Median {metric.format(a.baseline)} over {a.history} days</span>
                <span className="ml-auto">{count(a.samples)} traces →</span>
              </button>
            ))}
          </div>
        </div>
      )}
      {panel === "deployments" && (
        <div className="pb-4">
          <p className="mb-2 leading-5">
            {unavailable ? "Version history couldn’t load." : markers.some(m => !m.manual)
              ? "Version dates show first registration in Tracely. Actual deployment times may differ."
              : "No agent versions were registered in this range."}
            {" "}{temporary ? "Manual notes last until you leave this view." : "Manual notes stay in this browser for this project."}
            {" "}<DocLink path="/product/trends#deployment-markers" />
          </p>
          <form className="mb-3 flex flex-wrap gap-2" onSubmit={e => {
            e.preventDefault();
            const data = new FormData(e.currentTarget);
            const label = String(data.get("label")).trim();
            if (!label) return;
            const date = String(data.get("date"));
            update({ date, label }, false);
            e.currentTarget.reset();
            focus(dates.indexOf(date));
          }}>
            <input key={selected} type="date" className="input !w-auto" name="date" required aria-label="Deployment date (UTC)"
              min={dates[0]} max={dates[last]} defaultValue={dates[selected ?? last]} />
            <input className="input min-w-36 flex-1" name="label" required maxLength={100} pattern=".*\S.*"
              aria-label="Deployment label" placeholder="Deployment label" />
            <button className="btn-ghost">Add note</button>
          </form>
          <div className="max-h-56 overflow-y-auto">
            {markers.map((m, i) => (
              <div key={i} className="flex items-center gap-3 border-t border-line">
                <button onClick={() => focus(dates.indexOf(m.date))}
                  className="flex flex-1 flex-wrap items-center gap-x-3 py-2 text-left hover:text-fg">
                  <span>{dateLabel(m.date)}</span>
                  <span className="break-all text-fg">{m.label}</span>
                  <span>{m.manual ? "Manual" : "First registered"}</span>
                </button>
                {m.manual && <button className="py-2 hover:text-fg" aria-label={"Remove " + m.label} onClick={() => update(m, true)}>Remove</button>}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
