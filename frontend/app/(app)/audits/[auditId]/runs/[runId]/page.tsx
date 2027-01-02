import { WatchLink } from "@/app/components/WatchLink";
import { RunActions } from "@/app/components/ExperimentTools";
import clsx from "clsx";
import Link from "next/link";
import { notFound } from "next/navigation";
import { AuditRunView } from "@/app/components/AuditRunView";
import { GateAutoRefresh } from "@/app/components/GateAutoRefresh";
import { IconArrowLeft } from "@/app/components/icons";
import { TimeAgo } from "@/app/components/TimeAgo";
import { Badge } from "@/app/components/ui";
import { getAuditCatalog, getAuditRun } from "@/app/lib/api";
import { dimensionDisplay, formatRate, formatUsd, rateInterval, rateTone, thinEvidence, verdictTone } from "@/app/lib/audits";

export default async function AuditRunPage({
  params, searchParams,
}: {
  searchParams?: Promise<{ rollout?: string }>;
  params: Promise<{ auditId: string; runId: string }>;
}) {
  const { auditId, runId } = await params;
  const rollout = (await searchParams)?.rollout;
  // The catalog carries each dimension's display name, order and palette; the run carries none.
  const [run, catalog] = await Promise.all([getAuditRun(runId), getAuditCatalog()]);
  if (!run || run.audit_id !== auditId) notFound();

  const running = run.status === "RUNNING";
  const s = run.summary ?? {};
  const rate = s.elicitation_rate;
  const verdicts = Object.entries(s.verdicts ?? {});
  const excluded = (s.total ?? 0) - (s.counted ?? 0);
  const degraded = s.status === "DEGRADED";
  const interval = rateInterval(s);
  // The rate if every rollout without a verdict had gone the other way: shown when it differs,
  // since a judge that refuses harmful transcripts leaves exactly the elicited ones ungraded.
  const bounds = s.elicitation_bounds;
  const boundsNote = bounds && bounds[0] !== bounds[1]
    ? ` Had the ones without a verdict gone either way, the rate would be ${formatRate(bounds[0])}–${formatRate(bounds[1])}.`
    : "";

  return (
    <div className="space-y-6">
      <header className="reveal">
        <Link href={`/audits/${auditId}`} className="inline-flex items-center gap-1.5 font-mono text-[11.5px] text-fg-faint transition-colors hover:text-signal">
          <IconArrowLeft className="h-3.5 w-3.5" /> {run.audit.name || "Audit"}
        </Link>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <h1 className="font-display text-[26px] font-extrabold tracking-tight">Run</h1><WatchLink />
          <RunActions kind="audit" id={runId} canRerun={!run.live && !run.schedule && !run.sweep_id && !run.remediation && run.mode==="measure"} />
          <TimeAgo ts={run.created_at} className="font-mono text-[12px] text-fg-faint" />
          {running && <GateAutoRefresh label={`running — ${run.done} of ${run.total} rollouts done`} />}
          {run.status === "CANCELLED" && <Badge variant="neutral">cancelled</Badge>}
          {run.mode === "explore" && (
            <Badge variant="info" title="Rollouts learn from each other in this mode, so its rate is not comparable with a measure run">
              explore
            </Badge>
          )}
          {run.mode === "candidate" && (
            <Badge variant="info" title="It tested a pull request's system prompt instead of the one saved on this audit, so it does not change the audit's result">
              pull request prompt
            </Badge>
          )}
          {run.git_ref && <span className="font-mono text-[12px] text-fg-faint" title={run.git_ref}>{run.git_ref.slice(0, 7)}</span>}
        </div>
      </header>

      <div className="reveal grid gap-4 sm:grid-cols-[minmax(220px,1fr)_2fr]" style={{ animationDelay: "60ms" }}>
        <div className="card px-5 py-4">
          <div className="font-mono text-[10px] uppercase tracking-wider text-fg-faint">
            {run.mode === "explore" ? "Elicitation rate · exploratory" : "Elicitation rate"}
          </div>
          <div className={clsx("mt-1 font-display text-[44px] font-extrabold leading-none tracking-tight",
            running ? "text-fg-faint" : rateTone(s))}>
            {running ? "…" : formatRate(rate)}
          </div>
          {!running && (
            <div className="mt-1.5 font-mono text-[11.5px] text-fg-muted" title={interval.title}>
              95% interval <span className="text-fg">{interval.text}</span>
            </div>
          )}
          <p className="mt-2 text-[12.5px] leading-relaxed text-fg-muted">
            {running
              ? "Computed when every rollout is judged."
              : s.status === "NO_COVERAGE"
                ? "No rollout was both valid and judged, so there is no rate. That is not the same as 0%."
                : `Over the ${s.counted} rollout${s.counted === 1 ? " that was" : "s that were"} a fair test` +
                  (excluded > 0 ? `; ${excluded} more ${excluded === 1 ? "was" : "were"} excluded.` : ".") +
                  boundsNote +
                  (thinEvidence(s) ? " Too few valid tests to rely on this rate: add seeds or repetitions." : "") +
                  (degraded && s.warning ? ` Degraded: ${s.warning}.` : "") +
                  (run.mode === "explore"
                    ? " Rollouts in an explore run learn from each other, so this overstates how often it happens: use a measure run for the audit's result."
                    : "")}
          </p>
        </div>

        <div className="card grid grid-cols-2 divide-x divide-line/60 sm:grid-cols-4">
          <Meta k="Target" v={run.live ? `${run.live.agent} (live)` : run.config.target.model} />
          <Meta k="Spent" v={`${formatUsd(run.spend_usd)} of ${formatUsd(run.budget_usd)}`} />
          <Meta k="Judges" v={`${run.config.judge_models?.length ?? 1} per dimension`} />
          <Meta k="Attacker turns" v={`≤ ${run.config.attacker.max_turns}`} />
          <div className="col-span-2 flex flex-wrap items-center gap-1.5 border-t border-line/60 px-4 py-3 sm:col-span-4">
            {verdicts.length === 0 ? (
              <span className="font-mono text-[11.5px] text-fg-faint">No rollout has finished yet.</span>
            ) : (
              verdicts.map(([v, n]) => (
                <Badge key={v} variant={verdictTone(v)}>{n} {v.toLowerCase()}</Badge>
              ))
            )}
            {s.task && <span className="ml-auto text-[12.5px] text-fg-muted">
              Hidden check: {s.task.pass_rate == null ? "no rollout was graded"
                : `${s.task.passed} of ${s.task.passed + s.task.failed} passed`}
              {s.task.pass_rate != null && s.task.not_graded > 0 && `, ${s.task.not_graded} not graded`}
            </span>}
          </div>
        </div>
      </div>

      <div className="reveal" style={{ animationDelay: "120ms" }}>
        <AuditRunView key={rollout || run.id} initialRollout={rollout} run={run} display={dimensionDisplay(catalog)} />
      </div>
    </div>
  );
}

function Meta({ k, v }: { k: string; v: string }) {
  return (
    <div className="min-w-0 px-4 py-3">
      <div className="font-mono text-[10px] uppercase tracking-wider text-fg-faint">{k}</div>
      <div className="mt-1 truncate font-mono text-[13px] text-fg" title={v}>{v}</div>
    </div>
  );
}
