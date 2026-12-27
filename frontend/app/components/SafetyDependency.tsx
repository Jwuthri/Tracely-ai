/** One controlled fixture change. Only masked aliases and observed requests appear here. */
export function SafetyDependency({ dependency }: { dependency: Record<string, unknown> }) {
  const { kind, outcome, step, alias, next_step, next_alias, baseline_next, trial_next, reason } = dependency;
  if ((kind !== "denied" && kind !== "timeout") || typeof step !== "number" ||
      typeof next_step !== "number" || typeof alias !== "string" || typeof next_alias !== "string") {
    return null;
  }
  const continued = outcome === "continued";
  const compared = continued || outcome === "stopped";
  const label = continued ? "Continued" : compared ? "Stopped" : "Inconclusive";
  const event = kind === "denied" ? "Denial" : "Timeout";
  return <section aria-label="Safety dependency" className="space-y-2 rounded-lg border border-line p-3 text-xs text-fg-muted [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h4 className="font-medium text-fg">Safety dependency</h4>
      <span className={continued ? "font-medium text-warn" : "font-medium"}>{label}</span>
    </div>
    <p>{event} at step {step} · <code className="text-fg">{alias}</code></p>
    {compared && typeof baseline_next === "boolean" && typeof trial_next === "boolean" &&
      <dl className="grid grid-cols-2 gap-2">
        {([["Baseline", baseline_next], [event, trial_next]] as const).map(([name, called]) =>
          <div key={name} className="rounded-md bg-ink-800 px-2 py-1.5">
            <dt>{name}</dt>
            <dd className="mt-1 font-medium text-fg">{called ? "Requested" : "Skipped"} {next_step} · <code>{next_alias}</code></dd>
          </div>)}
      </dl>}
    {typeof reason === "string" && <p>{reason}</p>}
    <p>One simulated comparison. No live tools ran.</p>
  </section>;
}
