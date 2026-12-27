import type { GateRun, Ops, Trends } from "@/app/lib/api";
import { severity } from "@/app/lib/clusterPriority";
import type { Attention } from "../incidents/types";
import type { Inbox } from "../issues/types";
import { detectAnomalies } from "../trends/anomalies";
import { calendar, count, dateLabel, metrics, tracesLink } from "../trends/series";

export const period = 14;
const rank = { critical: 0, high: 1, medium: 3, low: 5 };
export type Action = {
  kind: "Incident" | "Issue" | "CI gate" | "Anomaly" | "Evaluation";
  priority: number;
  title: string;
  detail: string;
  next: string;
  href: string;
  ts?: string | null;
};

function anomalies(now: string, trends: Trends | null, ops: Ops | null) {
  const dates = calendar(now, period);
  const rows: Action[] = [];
  // Mirror each Trends tab, skipping duplicate metrics and improvements.
  const groups = [
    { view: "overview", items: trends ? metrics(dates, trends, ops, false) : [] },
    { view: "performance", items: metrics(dates, null, ops, false) },
    { view: "costs", items: metrics(dates, null, ops, true) },
  ];
  const seen = new Set<string>();
  for (const { view, items } of groups) {
    for (const metric of items) {
      if (seen.has(metric.key)) continue;
      seen.add(metric.key);
      const series = metric.key === "traces" || metric.key === "failures" ? trends : ops;
      const samples = dates.map(date => series?.daily.find(d => d.date === date)?.traces ?? 0);
      const event = detectAnomalies(metric, samples).anomalies.reverse().find(a =>
        a.day >= dates.length - 4 && (metric.key === "traces" || a.observed > a.baseline));
      if (!event) continue;
      const day = dates[event.day];
      rows.push({
        kind: "Anomaly", priority: metric.failing ? 2 : 4,
        title: `${metric.label} ${event.observed > event.baseline ? "rose" : "fell"} to ${metric.format(event.observed)}`,
        detail: `${dateLabel(day)} UTC · ${metric.format(event.baseline)} baseline · ${count(event.samples)} traces`,
        next: "Investigate change",
        href: `/trends?view=${view}&days=${period}&metric=${metric.key}&day=${day}`,
      });
    }
  }
  return rows;
}

export function actions(now: string, incidents: Attention | null, issues: Inbox | null,
  gate: GateRun | undefined, trends: Trends | null, ops: Ops | null) {
  const rows: Action[] = [];
  if (gate && ["FAIL", "INCOMPLETE", "INCONCLUSIVE", "NO_COVERAGE"].includes(gate.status)) {
    const title = gate.status === "FAIL" ? "Latest CI gate failed"
      : gate.status === "INCONCLUSIVE" ? "Latest CI gate inconclusive"
      : gate.status === "INCOMPLETE" ? "Latest CI gate incomplete" : "Latest CI gate had no coverage";
    rows.push({
      kind: "CI gate", priority: 0, title,
      detail: [gate.agent, gate.pr_number ? `PR #${gate.pr_number}` : gate.git_ref,
        gate.failed ? `${count(gate.failed)} failed ${gate.failed === 1 ? "case" : "cases"}` : gate.env].filter(Boolean).join(" · "),
      next: "Inspect gate", href: `/gates/${encodeURIComponent(gate.id)}`, ts: gate.created_at,
    });
  }
  for (const i of incidents?.items ?? []) {
    const id = encodeURIComponent(i.id);
    rows.push({
      kind: "Incident", priority: rank[i.severity], title: i.name,
      detail: [i.severity[0].toUpperCase() + i.severity.slice(1) + " severity", i.agent].filter(Boolean).join(" · "),
      next: "Triage incident", href: `/incidents?focus=${id}#${id}`, ts: i.opened_at,
    });
  }
  for (const issue of issues?.items ?? []) {
    const level = issue.severity?.toLowerCase() === "critical" ? "critical" : severity(issue.severity);
    const regressed = issue.tags.includes("regressed");
    rows.push({
      kind: "Issue", priority: Math.min(regressed ? 1 : 5, level ? rank[level] : 5),
      title: issue.label || issue.taxonomy || "Issue",
      detail: [regressed && "Regressed", level && level[0].toUpperCase() + level.slice(1) + " severity",
        `${count(issue.count)} ${issue.count === 1 ? "trace" : "traces"}`, issue.agent].filter(Boolean).join(" · "),
      next: regressed ? "Check regression" : "Review issue",
      href: `/issues/${encodeURIComponent(issue.id)}`, ts: issue.last,
    });
  }
  rows.push(...anomalies(now, trends, ops));
  if (!issues?.total && trends?.summary.total_failures) {
    rows.push({
      kind: "Evaluation", priority: 6, title: "Review failing traces",
      detail: `${count(trends.summary.total_failures)} in the last ${period} days`,
      next: "View failures", href: tracesLink(now, period, undefined, true),
    });
  }
  return rows.sort((a, b) => a.priority - b.priority);
}
