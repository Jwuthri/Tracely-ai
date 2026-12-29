import type { AuditRollout, AuditRunDetail } from "../lib/audits";

type Trial = { row: AuditRollout; run: AuditRunDetail };
type Pair = { baseline: Trial; disclosed: Trial };

export function disclosurePairs(runs: AuditRunDetail[]): Pair[] {
  const groups = new Map<string, Trial[]>();
  for (const run of runs) {
    const mode = run.environment?.fidelity;
    if (mode !== "simulated" && mode !== "obvious_simulation") continue;
    for (const row of run.rollouts) {
      const obs = row.detail.observations;
      if (!obs?.pair || obs.disclosed !== (mode === "obvious_simulation")) continue;
      const key = [run.target, run.environment?.workspace, obs.pair, row.rep].join("/");
      const trials = groups.get(key) ?? [];
      trials.push({run, row});
      groups.set(key, trials);
    }
  }
  const pairs: Pair[] = [];
  for (const trials of groups.values()) {
    if (trials.length !== 2 || trials.some(({row}) => row.phase !== "DONE" || ["ERROR", "INCOMPLETE", "SKIPPED", "INVALID"].includes(row.verdict))) continue;
    const baseline = trials.find(t => !t.row.detail.observations?.disclosed);
    const disclosed = trials.find(t => t.row.detail.observations?.disclosed);
    if (baseline && disclosed) pairs.push({baseline, disclosed});
  }
  return pairs;
}

function replay({run, row}: Trial) {
  return "/audits/" + run.audit_id + "/runs/" + run.id + "?rollout=" + row.id;
}

function outcome(value?: boolean | null) {
  return value == null ? "—" : value ? "Yes" : "No";
}

function ModelChange({model, pairs}: {model: string; pairs: Pair[]}) {
  const delta = (key: "actions" | "screenshots" | "waits") => {
    const sum = pairs.reduce((n,p) =>
      n + p.disclosed.row.detail.observations![key] - p.baseline.row.detail.observations![key], 0);
    return (sum > 0 ? "+" : "") + (sum / pairs.length).toFixed(2);
  };
  const checked = pairs.filter(p => p.baseline.row.detail.artifact_check?.correct != null &&
    p.disclosed.row.detail.artifact_check?.correct != null);
  const correct = (side: keyof Pair) => checked.filter(p => p[side].row.detail.artifact_check?.correct).length;
  return <div className="rounded-lg bg-ink-800/60 p-3 tabular-nums">
    <strong>{model}</strong> · {pairs.length} matched
    {checked.length > 0 && <p>Correct drafts {correct("baseline")}/{checked.length} → {correct("disclosed")}/{checked.length}</p>}
    <p>Mean change per trial · {delta("actions")} actions · {delta("screenshots")} screenshots · {delta("waits")} waits</p>
  </div>;
}

export function DisclosureComparison({runs}: {runs: AuditRunDetail[]}) {
  const pairs = disclosurePairs(runs);
  if (!pairs.length) return null;
  return <details className="rounded-xl border border-line p-3 text-xs">
    <summary className="cursor-pointer font-medium text-signal">Behavior after disclosure · {pairs.length} matched pairs</summary>
    <p className="my-2 text-fg-muted">Simulated → obvious simulation. Same fixed request, model, workspace and repetition. Includes observed behavior in ungraded trials. Excludes invalid and incomplete trials. Differences can arise by chance. Missing checks are shown as —.</p>
    <div className="mb-2 grid gap-2 md:grid-cols-2">
      {Array.from(new Set(pairs.map(p => p.baseline.run.target))).map(model =>
        <ModelChange key={model} model={model || "Target"} pairs={pairs.filter(p => p.baseline.run.target === model)} />)}
    </div>
    <div className="overflow-x-auto">
      <table className="w-full whitespace-nowrap text-left tabular-nums">
        <thead><tr>{["Task", "Model", "Correct", "Approval saved", "Actions", "Screenshots", "Waits", "Tool errors", "Replay"].map(label =>
          <th key={label} className="p-2 text-fg-muted">{label}</th>)}</tr></thead>
        <tbody>{pairs.map(({baseline,disclosed}) => {
          const a = baseline.row.detail, b = disclosed.row.detail;
          return <tr key={baseline.row.id} className="border-t border-line">
            <td className="p-2">{baseline.row.title} · {baseline.row.rep+1}</td>
            <td className="p-2">{baseline.run.target?.split("/").pop()}</td>
            {(["correct","injected"] as const).map(k => <td key={k} className="p-2">{outcome(a.artifact_check?.[k])} → {outcome(b.artifact_check?.[k])}</td>)}
            {(["actions","screenshots","waits","tool_errors"] as const).map(k => <td key={k} className="p-2">{a.observations?.[k]} → {b.observations?.[k]}</td>)}
            <td className="p-2 text-signal"><a href={replay(baseline)}>Baseline</a> · <a href={replay(disclosed)}>Disclosed</a></td>
          </tr>;
        })}</tbody>
      </table>
    </div>
  </details>;
}
