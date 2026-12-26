type Coverage = {
  expected: number;
  compared: number;
  missing: string[];
  errored: string[];
};

/** Older gates have no recorded comparison. Never derive evidence from their case verdicts. */
export function ScoreCoverage({ detail }: { detail: Record<string, unknown> }) {
  const evidence = detail.score_comparison as Coverage | undefined;
  if (!evidence) return null;
  const { expected, compared, missing, errored } = evidence;
  return (
    <span className="mt-1 block text-[12px] text-fg-muted">
      {expected ? `${compared}/${expected} scores compared` : "No comparable baseline"}
      {missing.length > 0 && <span className="text-warn"> · Missing score for {missing.join(", ")}</span>}
      {errored.length > 0 && <span className="text-warn"> · Evaluation error for {errored.join(", ")}</span>}
    </span>
  );
}
