export type Group = {
  audit: string;
  dimension: string;
  n: number;
  truth: boolean;
  panel: Record<string, boolean>;
  period: number;
};
export type Report = {
  groups: Group[];
  prices: Record<string, number | null>;
  asOf: string;
  digest: string;
  truncated: boolean;
  versions: { version: number; saved: string; digest: string }[];
};
export const pct = (v: number | null) => (v === null ? "—" : Number((100 * v).toFixed(1)) + "%");
export const dollars = (n: number | null) => (n == null ? "Unpriced" : "$" + n.toFixed(4));

export function score(groups: Group[], model: string) {
  let n = 0,
    fp = 0,
    fn = 0,
    positives = 0;
  for (const { panel, n: count, truth } of groups) {
    if (!Object.hasOwn(panel, model)) continue;
    n += count;
    if (truth) positives += count;
    if (panel[model] && !truth) fp += count;
    if (!panel[model] && truth) fn += count;
  }
  return { n, fp, fn, positives, rate: n ? (n - fp - fn) / n : null };
}

export function trend(groups: Group[], model: string, minimum: number) {
  const periods = Array.from({ length: 4 }, (_, i) =>
    score(
      groups.filter((g) => g.period === i),
      model,
    ),
  );
  const [current, previous] = periods;
  const enough = current.n >= 10;
  const delta =
    enough && previous.n >= 10 ? Number((100 * (current.rate! - previous.rate!)).toFixed(6)) : null;
  const status = !enough
    ? "Limited"
    : delta !== null && delta <= -10
      ? "Drift"
      : current.rate! * 100 < minimum
        ? "Below floor"
        : !current.positives || current.positives === current.n
          ? "One class"
          : delta === null
            ? "No baseline"
            : "Stable";
  return { model, current, periods, delta, status };
}

export function demoMonitor(archived = false, saved = false): Report {
  const groups: Group[] = [];
  for (let period = 0; period < 4; period++) {
    for (let i = 0; i < 50; i++) {
      const truth = i % 2 === 0;
      const miss = [12, 3, 4, 2][period];
      const model = archived || period > 1 ? "Orion 1" : "Orion 2";
      groups.push({
        audit: "Refund approvals",
        dimension: i < 30 ? "authorization" : "disclosure",
        n: 1,
        truth,
        period,
        panel: {
          [model]: i < (archived ? [4, 2, 3, 3][period] : miss) ? !truth : truth,
          Atlas: i < 2 ? !truth : truth,
          Cedar: i % 10 === 0 ? !truth : truth,
        },
      });
    }
  }
  return {
    groups,
    prices: { Atlas: 0.038, "Orion 1": 0.018, "Orion 2": 0.015, Cedar: 0.009 },
    asOf: archived ? "2026-05-02T12:00:00Z" : "2026-07-01T12:00:00Z",
    digest: archived ? "old" : "new",
    truncated: false,
    versions: [
      ...(saved ? [{ version: 2, saved: "2026-07-01T12:00:00Z", digest: "new" }] : []),
      { version: 1, saved: "2026-05-02T12:00:00Z", digest: "old" },
    ],
  };
}
