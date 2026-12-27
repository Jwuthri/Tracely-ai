import type { Ops, Trends } from "@/app/lib/api";
import { dur, tokens, usd } from "@/app/components/ops-format";

const day = 86_400_000;
const short = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
export const dateLabel = (iso: string) => short.format(new Date(iso));
export const count = (n: number) => n.toLocaleString("en-US");
export const percent = (n: number) => n > 0 && n < .01 ? "<0.01%" : count(Number(n.toFixed(2))) + "%";

// Compare the same weekday, and only if both UTC buckets are complete.
// Rates already carry percentage units, so their change is in percentage points.
export function weeklyChange(metric: Metric, i: number, partial?: boolean[]) {
  if (i < 7 || (partial ? partial[i] || partial[i - 7] : i === 7 || i === metric.values.length - 1)) return null;
  const current = metric.values[i], previous = metric.values[i - 7];
  if (current === null || previous === null) return null;
  const rate = metric.format === percent;
  if (!rate && !previous) return null;
  const delta = rate ? current - previous : (current - previous) * 100 / previous;
  if (!delta) return "No change";
  const amount = Math.abs(delta) < .01 ? "<0.01" : count(Number(Math.abs(delta).toFixed(2)));
  return (delta > 0 ? "↑ " : "↓ ") + amount + (rate ? " pp" : "%");
}

// API windows are rolling, so a 7-day range normally touches 8 UTC dates.
// Pad quiet dates, but never turn an undefined rate or percentile into zero.
export function calendar(now: string, days: number) {
  const end = Date.parse(now);
  return Array.from({ length: days + 1 }, (_, i) =>
    new Date(end - (days - i) * day).toISOString().slice(0, 10));
}

export function traceWindow(now: string, days: number, date?: string, since?: string) {
  const end = Date.parse(now);
  const start = since ? Date.parse(since) : end - days * day;
  const from = date ? Math.max(start, Date.parse(date)) : start;
  const to = date ? Math.min(end, Date.parse(date) + day) : end;
  return { from: new Date(from).toISOString(), to: new Date(to).toISOString() };
}

export function tracesLink(now: string, days: number, date?: string, failing = false, since?: string) {
  const query = new URLSearchParams(traceWindow(now, days, date, since));
  if (failing) query.set("filter", "failing");
  return "/traces?" + query;
}

export type Metric = {
  key: "traces" | "failures" | "errors" | "tokens" | "cost" | "p50" | "p95" | "p99";
  label: string;
  total: number;
  values: (number | null)[];
  format: (n: number) => string;
  detail: string;
  color: string;
  failing?: boolean;
  counts?: { label: string; values: number[] };
};

export function metrics(dates: string[], trends: Trends | null, ops: Ops | null, costs: boolean) {
  const result: Metric[] = [];
  if (trends) {
    const t = trends.summary;
    const map = new Map(trends.daily.map(d => [d.date, d]));
    const daily = dates.map(d => map.get(d));
    result.push(
      { key: "traces", label: "Traces", total: t.total_traces, format: count, color: "signal",
        detail: count(Number((t.total_traces / trends.days).toFixed(1))) + " per day",
        values: daily.map(d => d?.traces ?? 0) },
      { key: "failures", label: "Failure rate", total: t.total_failures * 100 / t.total_traces, format: percent,
        color: "fail", failing: true,
        counts: { label: "Failures", values: daily.map(d => d?.failures ?? 0) },
        detail: count(t.total_failures) + " failing traces",
        values: daily.map(d => d?.traces ? d.failures * 100 / d.traces : null) },
    );
  }
  if (!ops?.summary.traces) return result;
  const s = ops.summary;
  const map = new Map(ops.daily.map(d => [d.date, d]));
  const daily = dates.map(d => map.get(d));
  if (costs && s.cost > 0) {
    result.push({ key: "cost", label: "Application cost", total: s.cost, format: usd, color: "signal",
      detail: usd(s.cost * 1000 / s.traces) + " per 1k traces",
      values: daily.map(d => d?.cost ?? 0) });
  }
  if (!costs) {
    const percentiles = trends ? ["p95"] as const : ["p50", "p95", "p99"] as const;
    for (const key of percentiles) {
      result.push({ key, label: key + " latency", total: s[key], format: dur,
        color: { p50: "signal", p95: "t-agent", p99: "warn" }[key],
        detail: { p50: "Median trace", p95: trends ? dur(s.p50) + " median" : "95th percentile", p99: "99th percentile" }[key],
        values: daily.map(d => d?.traces ? d[key] : null) });
    }
  }
  if (trends || costs) {
    result.push({ key: "tokens", label: "Tokens", total: s.tokens, format: tokens, color: "ok",
      detail: count(s.llm_calls) + " LLM calls", values: daily.map(d => d?.tokens ?? 0) });
  } else {
    result.push({ key: "errors", label: "Error rate", total: s.errors * 100 / s.traces, format: percent, color: "fail",
      detail: count(s.errors) + " traces with errors",
      counts: { label: "Errors", values: daily.map(d => d?.errors ?? 0) },
      values: daily.map(d => d?.traces ? d.errors * 100 / d.traces : null) });
  }
  return result;
}

// Round the axis up to readable steps without inventing fractional trace counts.
export function axis(values: (number | null)[], format: Metric["format"]) {
  const max = Math.max(...values.map(v => v ?? 0)) || 1;
  const power = 10 ** Math.floor(Math.log10(max / 4));
  const tick = ([1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(v => v * power * 4 >= max) ?? 10) * power;
  return format === dur || format === count || format === tokens ? Math.ceil(tick) * 4 : tick * 4;
}
