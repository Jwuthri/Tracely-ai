import { Badge, verdictVariant } from "./ui";

export function gateLabel(status: string) {
  switch (status) {
    case "PASS": return "Passed";
    case "FAIL": return "Failed";
    case "SKIP": return "Skipped";
    case "NO_COVERAGE": return "No coverage";
    case "UNGRADED": return "Not graded";
    case "RUNNING": return "In progress";
    default: {
      const words = status.replaceAll("_", " ").toLowerCase().trim();
      return words ? words[0].toUpperCase() + words.slice(1) : "Unknown";
    }
  }
}

export function GateBadge({ status }: { status: string }) {
  const variant = status === "INCONCLUSIVE" ? "warn" : status === "RUNNING" ? "info" : verdictVariant(status);
  return <Badge variant={variant} dot className="w-fit !font-sans !text-xs !font-medium !normal-case !tracking-normal">
    {gateLabel(status)}
  </Badge>;
}

type Summary = { status: string; passed: number; failed: number; skipped: number; incomplete?: number };

function explanation(g: Summary) {
  switch (g.status) {
    case "NO_COVERAGE":
      if (g.passed || g.failed) return "Part of the requested suite had no coverage. Check which cases and scenarios were selected, then rerun the gate.";
      if (g.skipped === 1) return "One case was skipped and no checks produced a result. Review the skipped case and rerun the gate.";
      if (g.skipped) return `${g.skipped} cases were skipped and no checks produced a result. Review the skipped cases and rerun the gate.`;
      return "No checks produced a result. Check the selected cases, matching traces and scenario configuration, then rerun the gate.";
    case "INCONCLUSIVE": return "A required evaluation or score comparison couldn’t run. Check the missing evidence and rerun the gate.";
    case "INCOMPLETE": return "A required evaluation, replay or conversation didn’t finish. Review the incomplete checks and rerun the gate.";
    case "FAIL": return "Review the failed checks before merging.";
    case "ERROR": return "The gate encountered an error. Check the run details and try again.";
    case "UNGRADED": return "No evaluator returned a grade. Check your evaluator settings and rerun the gate.";
    default: return null;
  }
}

export function GateResult({ gate: g }: { gate: Summary }) {
  const message = explanation(g);
  const blocked = ["NO_COVERAGE", "INCOMPLETE", "INCONCLUSIVE", "UNGRADED", "FAIL", "ERROR"].includes(g.status);
  const counters = [["Passed",g.passed,"text-ok"],["Failed",g.failed,"text-fail"],["Skipped",g.skipped,"text-fg"],["Incomplete",g.incomplete,"text-warn"]] as const;
  return <div className="flex flex-wrap items-center justify-between gap-5">
    <div className="min-w-0 flex-1 basis-80">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="font-display text-2xl font-semibold tracking-tight text-fg">{gateLabel(g.status)}</h1>
        {blocked && <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${verdictVariant(g.status)==="fail" ? "bg-fail/10 text-fail" : "bg-warn/10 text-warn"}`}>Merge blocked</span>}
      </div>
      {message && <p className="mt-2 max-w-prose text-sm leading-relaxed text-fg-muted">{message}</p>}
    </div>
    <dl className="flex max-w-full flex-wrap gap-x-6 gap-y-3">
      {counters.map(([label,n,color]) => label==="Incomplete" && !n ? null :
        <div key={label} className="flex flex-col-reverse gap-1">
          <dt className="text-xs text-fg-muted">{label}</dt>
          <dd className={`text-xl font-semibold tabular-nums ${n ? color : "text-fg-muted"}`}>{n}</dd>
        </div>)}
    </dl>
  </div>;
}

export function GateWarnings({warnings = [], runId}: {warnings?: string[]; runId?: string}) {
  const other = warnings.filter(w => runId || !w.startsWith("candidates paired without a run id"));
  if (runId && !other.length) return null;
  return <aside className="mt-5 space-y-3 border-t border-line pt-4 text-sm leading-relaxed text-fg-muted">
    {!runId && <div>
      <h2 className="font-medium text-fg">Missing run ID</h2>
      <p>Matching by input alone can include traces from an earlier run.</p>
      <details className="mt-1">
        <summary className="cursor-pointer text-signal">How to verify this run</summary>
        <p className="mt-1">Set <code>TRACELY_RUN_ID</code> when running the agent and use the same ID for the gate, or use <code>tracely replay</code>.</p>
      </details>
    </div>}
    {!!other.length && <div>
      <h2 className="font-medium text-warn">Warnings</h2>
      <ul className="list-disc space-y-1 pl-5 [overflow-wrap:anywhere]">{other.map((warning,i)=><li key={i}>{warning}</li>)}</ul>
    </div>}
  </aside>;
}

type Target = { git_ref: string; revision_check?: string; served_revision?: string };

/** Whether the endpoint confirmed it runs the commit this gate is about. */
export function GateRevision({ gate: g }: { gate: Target }) {
  const served = (g.served_revision ?? "").slice(0, 12);
  const ref = g.git_ref.slice(0, 12);
  switch (g.revision_check) {
    case "VERIFIED":
      return <p className="mt-3 text-sm text-ok">Commit verified. The endpoint runs {served}.</p>;
    case "MISMATCH":
      return <p className="mt-3 text-sm text-fail">Wrong commit. The endpoint runs {served}, not {ref}. Wait for the deployment, then rerun the gate.</p>;
    case "UNVERIFIED":
      return <p className="mt-3 text-sm text-warn">Commit not verified. The endpoint did not confirm that it runs {ref}, so this result may be about other code. Send the commit in the <code>x-tracely-revision</code> response header to check it.</p>;
    default:
      return null;
  }
}
