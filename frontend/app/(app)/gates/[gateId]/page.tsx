import { WatchLink } from "@/app/components/WatchLink";
import { RunActions } from "@/app/components/ExperimentTools";
import { getGate } from "@/app/lib/api";
import { GateBadge, GateResult, GateRevision, GateWarnings } from "@/app/components/GateResult";
import { GateAttempts } from "@/app/components/GateAttempts";
import { ScoreCoverage } from "@/app/components/ScoreCoverage";
import { CaseChecks } from "@/app/components/CaseChecks";
import { CopyId } from "@/app/components/CopyId";
import { GateAutoRefresh } from "@/app/components/GateAutoRefresh";
import { IconArrowLeft } from "@/app/components/icons";
import { ShareButton } from "@/app/components/ShareButton";

export default async function GatePage({ params }: { params: Promise<{ gateId: string }> }) {
  const { gateId } = await params;
  const g = await getGate(gateId);
  if (!g) {
    return (
      <div className="card p-10 text-center">
        <p className="text-fg-muted">Gate not found.</p>
        <a href="/gates" className="mt-3 inline-block text-signal">← CI gates</a>
      </div>
    );
  }
  const running = g.status === "RUNNING" || (!g.finished_at && g.status !== "ERROR");
  const cases = g.cases ?? [];

  return (
    <div className="space-y-6">
      <header className="reveal flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-4">
          <a href="/gates" className="inline-flex items-center gap-1.5 text-[13px] text-fg-muted transition-colors hover:text-signal">
            <IconArrowLeft className="h-4 w-4" /> CI gates
          </a>
          <WatchLink />
        </div>
        {/* The CLI mints one of these for every PR comment; this is the same link, by hand. */}
        <div className="flex flex-wrap items-center gap-3">
          <RunActions kind="gate" id={gateId} />
          <ShareButton kind="gate" id={gateId} label="this gate result" />
        </div>
      </header>

      <section className="reveal card p-5 sm:p-6">
        <GateResult gate={g} />
        <GateRevision gate={g} />
        {running && <div className="mt-3"><GateAutoRefresh label="Waiting for results…" /></div>}
        <GateWarnings warnings={g.warnings} runId={g.run_id} />
      </section>

      <dl className="reveal card grid grid-cols-2 gap-4 p-5 sm:grid-cols-3 lg:grid-cols-6">
        <Meta k="Agent" v={g.agent ?? "—"} />
        <Meta k="Environment" v={g.env} />
        <Meta k="Git reference" v={g.git_ref || "—"} />
        <Meta k="Pull request" v={g.pr_number ? `#${g.pr_number}` : "—"} />
        <Meta k="Tokens" v={g.total_tokens ? g.total_tokens.toLocaleString() : "—"} />
        <Meta k="Latency" v={g.latency_ms ? `${Math.round(g.latency_ms)} ms` : "—"} />
        {g.endpoint_url && <Meta k="Endpoint for this run" v={g.endpoint_url} />}
        {g.run_id && <Meta k="Run ID" v={g.run_id} />}
        {g.execution_mode && <Meta k="Execution mode" v={g.execution_mode.replaceAll("_", " ")} />}
      </dl>

      <section className="reveal card overflow-hidden" style={{ animationDelay: "120ms" }}>
        <div className="border-b border-line px-4 py-3 text-sm font-semibold text-fg">Cases</div>
        {cases.length === 0 ? (
          <div className="px-4 py-10 text-center text-sm text-fg-muted">
            {running
              ? "Driving the conversations — results appear as each one is graded."
              : "No promoted cases or scenarios for this agent yet."}
          </div>
        ) : (
          cases.map((c, i) => {
            const errs = Array.isArray((c.detail as { erroring_steps?: string[] })?.erroring_steps)
              ? (c.detail as { erroring_steps: string[] }).erroring_steps
              : [];
            const reason = (c.detail as { reason?: string })?.reason;
            const quality = c.detail as { quality_pass?: boolean; quality_reason?: string };
            // An emulated conversation: `candidate_trace_id` is the thread id, and the detail
            // carries per-turn traces + how many scores actually graded it.
            const sim = c.scenario_id
              ? (c.detail as {
                  turns?: number;
                  scores?: number;
                  error?: string;
                  expectations?: number;
                  failed_expectations?: string[];
                  failed_scores?: string[];
                  unchecked_expectations?: string[];
                })
              : null;
            return (
              <div
                key={i}
                className="grid grid-cols-[auto_minmax(0,1fr)] sm:grid-cols-[110px_minmax(0,1fr)_auto] items-center gap-3 border-b border-line/50 px-4 py-3 text-sm last:border-0"
              >
                <GateBadge status={c.verdict} />
                <div className="min-w-0 [overflow-wrap:anywhere]">
                  <span className="text-fg">{c.title}</span>
                  {sim && (
                    <span className="ml-2 text-[13px] text-fg-muted">
                      {sim.turns ?? 0} turn{sim.turns === 1 ? "" : "s"} · {sim.scores ?? 0} score
                      {sim.scores === 1 ? "" : "s"}
                      {sim.expectations
                        ? ` · ${sim.expectations} expectation${sim.expectations === 1 ? "" : "s"} checked`
                        : ""}
                    </span>
                  )}
                  {sim && <GateAttempts detail={c.detail} />}
                  {sim && <ScoreCoverage detail={c.detail} />}
                  {sim?.unchecked_expectations?.map((item, index) => (
                    <span key={index} className="mt-1 block text-[12px] text-warn">{item}</span>
                  ))}
                  {sim?.error && (
                    <span className="ml-2 text-[13px] text-fail">{sim.error}</span>
                  )}
                  {(sim?.failed_expectations ?? []).map((f, j) => (
                    <span key={j} className="mt-1 block text-[13px] text-fail">
                      ✗ {f}
                    </span>
                  ))}
                  {/* Evaluator FAILs — the cause when a conversation sank on the project's own
                      evaluators rather than an authored expectation. */}
                  {(sim?.failed_scores ?? []).map((f, j) => (
                    <span key={j} className="mt-1 block text-[13px] text-fail">
                      ✗ {f}
                    </span>
                  ))}
                  {c.verdict === "UNGRADED" && !sim?.unchecked_expectations?.length && (
                    <span className="ml-2 text-[13px] text-warn">
                      {reason || "No evaluator graded this conversation."}
                    </span>
                  )}
                  {sim && c.verdict === "INCOMPLETE" && reason && (
                    <span className="mt-1 block text-[13px] text-warn">{reason}</span>
                  )}
                  {errs.length > 0 && <span className="ml-2 text-[13px] text-fail">errors: {errs.join(", ")}</span>}
                  {quality?.quality_pass === false && (
                    <span className="ml-2 text-[13px] text-fail">
                      answer quality{quality.quality_reason ? `: ${quality.quality_reason}` : ""}
                    </span>
                  )}
                  {c.verdict === "SKIP" && reason && <span className="mt-1 block text-[13px] text-fg-muted">{reason === "not exercised in this run" ? "No trace matched this case." : reason}</span>}
                  {!sim && <CaseChecks detail={c.detail} compact={c.verdict === "PASS"} />}
                </div>
                {c.candidate_trace_id ? (
                  sim ? (
                    <a
                      href={`/sessions/${c.candidate_trace_id}`}
                      className="col-start-2 text-[13px] text-fg-muted transition-colors hover:text-signal sm:col-start-auto"
                    >
                      View conversation →
                    </a>
                  ) : (
                    <span className="col-start-2 flex items-center gap-1.5 sm:col-start-auto text-[13px] text-fg-muted">
                      Candidate <CopyId value={c.candidate_trace_id} label="candidate trace" />
                    </span>
                  )
                ) : null}
              </div>
            );
          })
        )}
      </section>
    </div>
  );
}

function Meta({ k, v }: { k: string; v: string }) {
  return <div className="min-w-0 [overflow-wrap:anywhere]">
    <dt className="text-xs text-fg-muted">{k}</dt>
    <dd className="mt-1 text-sm text-fg [overflow-wrap:anywhere]">{v}</dd>
  </div>;
}
