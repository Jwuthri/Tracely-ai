/**
 * The evidence behind one case verdict (W2 contract): which checks were required, which ran,
 * which could not — and whether the execution completed under its declared mode. Renders
 * nothing for an old row that predates the contract (no `checks`), so legacy replays keep
 * their old one-line reason.
 */
export type CaseCheck = { name: string; required: boolean; status: string; reason?: string };
export type CaseExecution = { mode?: string; complete?: boolean; problem?: string; diverged?: string[]; untested?: string[]; calls?: { served?: number; live?: number; blocked?: number } };

export function checksOf(detail: unknown): { checks: CaseCheck[]; execution: CaseExecution | null } {
  const d = (detail ?? {}) as { checks?: CaseCheck[]; execution?: CaseExecution };
  return { checks: Array.isArray(d.checks) ? d.checks : [], execution: d.execution ?? null };
}

const TONE: Record<string, string> = {
  PASS: "text-ok",
  FAIL: "text-fail",
  UNAVAILABLE: "text-warn",
};

export function CaseChecks({ detail, compact = false }: { detail: unknown; compact?: boolean }) {
  const { checks, execution } = checksOf(detail);
  if (checks.length === 0 && !execution?.problem) return null;
  // Compact: only what explains a non-PASS — failures, unavailable required checks, execution.
  const shown = compact
    ? checks.filter((c) => c.status !== "PASS" && (c.required || c.status === "FAIL"))
    : checks;
  return (
    <div className="mt-1 space-y-1 text-[13px] leading-relaxed">
      {execution?.problem && (
        <div className="text-warn">
          Execution did not complete{execution.mode && execution.mode !== "unknown" ? ` (${execution.mode})` : ""}:{" "}
          {execution.problem}
        </div>
      )}
      {!compact && execution && !execution.problem && execution.mode && execution.mode !== "unknown" && (
        <div className="text-fg-faint">
          Execution mode · {execution.mode.replaceAll("_", " ")}
        </div>
      )}
      {/* a changed prompt or model is its own `recording` check below; this is the non-blocking rest */}
      {(execution?.diverged?.length ?? 0) > 0 && !execution?.untested?.length && (
        <div className="text-warn">
          Answered from the recording despite a changed input: {[...new Set(execution!.diverged)].join(", ")}
        </div>
      )}
      {execution?.calls && (
        <div className="text-xs text-fg-muted">
          Intercepted calls · {execution.calls.served ?? "?"} recorded · {execution.calls.live ?? "?"} live · {execution.calls.blocked ?? "?"} blocked
        </div>
      )}
      {shown.map((c) => (
        <div key={c.name} className={TONE[c.status] ?? "text-fg-muted"}>
          {c.status === "PASS" ? "✓" : c.status === "FAIL" ? "✗" : "?"} {c.name}
          {!c.required && <span className="text-fg-faint"> (advisory)</span>}
          {c.status === "UNAVAILABLE" && <span> — unavailable</span>}
          {c.reason ? <span className="text-fg-muted">: {c.reason}</span> : null}
        </div>
      ))}
    </div>
  );
}
