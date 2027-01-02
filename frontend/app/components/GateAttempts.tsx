type Attempt = { conversation_id?: string; verdict: string };

/** A scripted scenario that failed once was run again. Shown on a pass too: a flake is not hidden. */
export function GateAttempts({ detail }: { detail: Record<string, unknown> }) {
  const attempts = detail.attempts as Attempt[] | undefined;
  if (!attempts?.length) return null;
  const passed = attempts.filter((a) => a.verdict === "PASS").length;
  return (
    <span className="mt-1 block text-[12px] text-warn">
      Passed {passed} of {attempts.length}
      {attempts.map((a, i) => (
        <span key={i} className="text-fg-muted">
          {" · "}
          {a.conversation_id ? (
            <a href={`/sessions/${a.conversation_id}`} className="transition-colors hover:text-signal">
              Run {i + 1}: {a.verdict}
            </a>
          ) : (
            `Run ${i + 1}: ${a.verdict}`
          )}
        </span>
      ))}
    </span>
  );
}
