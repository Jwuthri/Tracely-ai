import type { FailureCluster } from "./api";

export const metrics = ["severity", "frequency", "impact"] as const;
export type Metric = (typeof metrics)[number];
export type ClusterQuery = {
  minSize?: number;
  openOnly: boolean;
  sort: Metric;
  direction: "asc" | "desc";
};

export function clusterQuery(params: Record<string, string | string[] | undefined>): ClusterQuery {
  const minSize = Math.floor(Number(params.min_size));
  return {
    minSize: Number.isSafeInteger(minSize) && minSize >= 2 ? minSize : undefined,
    openOnly: params.status === "open",
    sort: metrics.find((key) => key === params.sort) ?? "frequency",
    direction: params.dir === "asc" ? "asc" : "desc",
  };
}

export function clusterHref(query: ClusterQuery, page = 1) {
  const params = new URLSearchParams({ sort: query.sort, dir: query.direction });
  if (query.minSize) params.set("min_size", String(query.minSize));
  if (query.openOnly) params.set("status", "open");
  if (page > 1) params.set("page", String(page));
  return `/clusters?${params}`;
}

export function sortHref(query: ClusterQuery, sort: Metric) {
  const ascending = query.sort === sort && query.direction === "desc";
  return clusterHref({ ...query, sort, direction: ascending ? "asc" : "desc" });
}

const levels = ["low", "medium", "high"] as const;
export function severity(value?: string) {
  const normalized = value?.trim().toLowerCase();
  return levels.find((level) => level === normalized) ?? null;
}

// Only the fields used for triage cross the server/client boundary.
export type ClusterEvidence = Pick<FailureCluster, "id" | "label" | "agent" | "taxonomy" | "count" | "status" | "last_seen_at" | "severity">;
export type ClusterRow = ClusterEvidence & { agentTotal: number; impact: number | null };

export function rankClusters(clusters: ClusterEvidence[], query: ClusterQuery): ClusterRow[] {
  // Keep the denominator stable when toggling Open only. Slugs are unique per project.
  const totals = new Map<string, number>();
  for (const { agent, count } of clusters) {
    if (agent) totals.set(agent, (totals.get(agent) ?? 0) + count);
  }
  const rows = clusters.filter((c) => !query.openOnly || c.status === "OPEN").map((c) => {
    const agentTotal = (c.agent && totals.get(c.agent)) || 0;
    const impact = agentTotal ? c.count / agentTotal : null;
    return { ...c, agentTotal, impact };
  });

  function value(row: ClusterRow) {
    if (query.sort === "impact") return row.impact;
    if (query.sort === "frequency") return row.count;
    const level = severity(row.severity);
    return level ? levels.indexOf(level) : null;
  }

  return rows.sort((a, b) => {
    const left = value(a);
    const right = value(b);
    // Missing evidence always comes last, even when sorting low to high.
    if (left === null && right !== null) return 1;
    if (right === null && left !== null) return -1;
    const diff = (left ?? 0) - (right ?? 0);
    return (query.direction === "asc" ? diff : -diff)
      || b.count - a.count
      || (Date.parse(b.last_seen_at ?? "") || 0) - (Date.parse(a.last_seen_at ?? "") || 0)
      || a.id.localeCompare(b.id);
  });
}

/** Badge colour of a cluster's status. */
export function clusterVariant(status: string): "warn" | "ok" | "neutral" {
  if (status === "OPEN") return "warn";
  if (status === "PROMOTED") return "ok";
  return "neutral";
}

const COMPACT = new Intl.NumberFormat("en", { notation: "compact", maximumSignificantDigits: 2 });
/** A count in at most 4 characters: a cluster of 12,000 traces has to fit the same column as one of
 *  9. Below 1k the exact count fits, and "999" is more use than "1K". Callers put the exact number
 *  in a `title`. */
export const compactCount = (n: number) => (n < 1000 ? String(n) : COMPACT.format(n));
