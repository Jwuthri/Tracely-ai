import { dur, tokens, usd } from "@/app/components/ops-format";
import { percent, type Metric } from "./series";

export type Anomaly = {
  day: number;
  observed: number;
  baseline: number;
  history: number;
  samples: number;
};

function median(data: number[]) {
  const sorted = [...data].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return (sorted[mid] + sorted[sorted.length - 1 - mid]) / 2;
}

// Require a material move even on perfectly flat series (MAD = 0). For rates,
// include sampling noise with one pseudo-count on each side near 0% and 100%.
function floor(metric: Metric, baseline: number, samples: number) {
  if (metric.format === percent) {
    const p = (baseline * samples / 100 + 1) / (samples + 2);
    return Math.max(5, 400 * Math.sqrt(p * (1 - p) / samples));
  }
  const relative = baseline * .4;
  if (metric.format === dur) return Math.max(100, relative);
  if (metric.format === usd) return Math.max(.1, relative);
  if (metric.format === tokens) return Math.max(1000, relative);
  return Math.max(20, relative, 4 * Math.sqrt(baseline));
}

export function detectAnomalies(metric: Metric, samples: number[], partial?: boolean[]) {
  const anomalies: Anomaly[] = [];
  let checked = 0;
  const minimum = metric.label === "p99 latency" ? 100 : 30;
  // A missing price or unreported usage also arrives as zero in the ops feed.
  const needsUsage = metric.format === usd || metric.format === tokens;
  const valid = (i: number) => i >= 0 && i < metric.values.length &&
    !(partial ? partial[i] : i === 0 || i === metric.values.length - 1) &&
    samples[i] >= minimum && Number.isFinite(metric.values[i]) && (!needsUsage || metric.values[i]! > 0);
  for (let i = 0; i < metric.values.length; i++) {
    if (!valid(i)) continue;
    const history: number[] = [];
    const sizes: number[] = [];
    for (let j = Math.max(0, i - 14); j < i; j++) {
      if (!valid(j)) continue;
      history.push(metric.values[j]!);
      sizes.push(samples[j]);
    }
    if (history.length < 5) continue;
    const baseline = median(history);
    // Lack of instrumented usage, price or latency isn't a reliable baseline.
    if (metric.format !== percent && !baseline) continue;
    checked++;
    const observed = metric.values[i]!;
    const mad = median(history.map(v => Math.abs(v - baseline)));
    const threshold = Math.max(4 * 1.4826 * mad, floor(metric, baseline, Math.min(samples[i], median(sizes))));
    if (Math.abs(observed - baseline) <= threshold) continue;
    // Don't relabel a regular weekly peak or trough each time it recurs.
    if (valid(i - 7) && Math.abs(observed - metric.values[i - 7]!) <= threshold) continue;
    anomalies.push({ day: i, observed, baseline, history: history.length, samples: samples[i] });
  }
  return { anomalies, checked };
}
