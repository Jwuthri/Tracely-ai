// What a dashboard chart can ask, in the words the UI uses. The backend owns the allowlist
// (`domain/metrics.py`) and refuses anything else, so a mistake here is a 422, never a wrong number.

export type DimensionRef = { dimension: string; key?: string };
export type Filter = DimensionRef & { op: "is" | "is_not" | "contains"; values: string[] };
export type Query = {
  measure: string; aggregation?: string; bucket?: string;
  filters?: Filter[]; group_by?: DimensionRef[]; limit?: number;
};
export type Chart = { id: string; title: string; type: "line" | "bar" | "number" | "table"; wide?: boolean; query: Query };
export type Config = { days: number; filters: Filter[]; charts: Chart[] };
export type Dashboard = { id: string; name: string; config: Config; revision: number; can_delete: boolean };
export type Library = { project_id: string; can_edit: boolean; dashboards: Dashboard[] };

export type Cell = { value: number | null; samples: number; unpriced?: number };
export type Series = Cell & {
  other: boolean; group: (DimensionRef & { value: string; label: string })[]; points: (Cell & { at: string })[];
};
export type Answer = {
  project_id: string; measure: string; aggregation: string; unit: string; bucket: string;
  buckets: { at: string; partial: boolean }[]; total: Cell;
  groups: { total: number; shown: number; in_other: number }; overlapping: boolean; series: Series[];
};

export const STARTER_ID = "starter";
export const NEW_ID = "new";

const spread = ["p50", "p95", "p99", "avg", "min", "max"];
type Measure = { label: string; of: string; aggregations: string[] };
/** `of` is what one sample is. The first aggregation is the default. */
export const MEASURES: Record<string, Measure> = {
  traces: { label: "Traces", of: "traces", aggregations: ["count"] },
  failure_rate: { label: "Failure rate", of: "traces", aggregations: ["rate"] },
  error_rate: { label: "Error rate", of: "traces", aggregations: ["rate"] },
  latency: { label: "Trace latency", of: "traces", aggregations: spread },
  cost: { label: "Cost", of: "model calls", aggregations: ["sum", ...spread] },
  tokens: { label: "Tokens", of: "model calls", aggregations: ["sum", ...spread] },
  input_tokens: { label: "Input tokens", of: "model calls", aggregations: ["sum", ...spread] },
  output_tokens: { label: "Output tokens", of: "model calls", aggregations: ["sum", ...spread] },
  score: { label: "Evaluator score", of: "grades", aggregations: ["avg", "p50", "p95", "p99", "min", "max"] },
  evaluator_fail_rate: { label: "Evaluator fail rate", of: "grades", aggregations: ["rate"] },
  spans: { label: "Spans", of: "spans", aggregations: ["count"] },
  span_latency: { label: "Span latency", of: "spans", aggregations: spread },
};
export const AGGREGATIONS: Record<string, string> = {
  count: "Count", rate: "Rate", sum: "Total", avg: "Average", min: "Minimum", max: "Maximum",
  p50: "Median", p95: "p95", p99: "p99",
};
export const DIMENSIONS: Record<string, string> = {
  agent: "Agent", model: "Model", environment: "Environment", version: "Version", tool: "Tool",
  span_name: "Span name", user: "User", metadata: "Metadata", evaluator: "Evaluator",
};
export const graded = (measure: string) => MEASURES[measure]?.of === "grades";
export const dimensionLabel = (d: DimensionRef) => d.key ?? DIMENSIONS[d.dimension] ?? d.dimension;

export function filterLabel(f: Filter) {
  const name = dimensionLabel(f);
  if (f.values.length === 1 && f.values[0] === "") return `${name} ${f.op === "is_not" ? "is set" : "is not set"}`;
  return `${name} ${{ is: "is", is_not: "is not", contains: "contains" }[f.op]} ${f.values.map(v => v || "not set").join(" or ")}`;
}

/** Filters on one field and operator are alternatives: "agent is a", then "agent is b", means either. */
export function addFilter(filters: Filter[], f: Filter): Filter[] {
  const i = filters.findIndex(x => x.dimension === f.dimension && x.key === f.key && x.op === f.op);
  if (i < 0) return [...filters, f];
  return filters.map((x, n) => n === i ? { ...x, values: [...new Set([...x.values, ...f.values])].slice(0, 20) } : x);
}

const timed = (q: Query) => (q.bucket ?? "none") !== "none";

/** Drop what the chosen measure and chart type cannot use, so every choice leads to a valid chart. */
export function fit(chart: Chart): Chart {
  const q = { ...chart.query };
  const allowed = MEASURES[q.measure].aggregations;
  if (!q.aggregation || !allowed.includes(q.aggregation)) q.aggregation = allowed[0];
  const usable = (d: DimensionRef) => d.dimension !== "evaluator" || graded(q.measure);
  q.group_by = (q.group_by ?? []).filter(usable);
  q.filters = (q.filters ?? []).filter(usable);
  if (chart.type === "number") q.group_by = [];
  if (chart.type === "number" || chart.type === "table") q.bucket = "none";
  if (chart.type === "line" && !timed(q)) q.bucket = "auto";
  if (chart.type === "table" && !q.group_by.length) q.group_by = [{ dimension: graded(q.measure) ? "evaluator" : "agent" }];
  if (chart.type === "bar" && !timed(q) && !q.group_by.length) q.bucket = "auto";
  const most = timed(q) && q.group_by.length ? 8 : 50;
  q.limit = Math.min(q.limit ?? 5, most);
  return { ...chart, query: q };
}

/** Why this chart would mislead, or null. */
export function problem({ type, query: q }: Chart): string | null {
  const groups = q.group_by ?? [];
  if (groups.some(g => g.dimension === "metadata" && !g.key?.trim())) return "Enter the metadata key to group by.";
  const overlapping = ["traces", "grades"].includes(MEASURES[q.measure].of)
    && groups.some(g => ["model", "tool", "span_name"].includes(g.dimension));
  if (type === "bar" && timed(q) && groups.length && (!["count", "sum"].includes(q.aggregation ?? "") || overlapping))
    return "These groups don’t add up to a total, so their bars can’t stack. Use a line chart, or turn off Over time.";
  return null;
}

export function defaultTitle(q: Query) {
  const m = MEASURES[q.measure];
  const plain = m.aggregations.length === 1 || q.aggregation === "sum";
  const by = (q.group_by ?? []).map(g => dimensionLabel(g).toLowerCase()).join(" and ");
  return (plain ? m.label : `${AGGREGATIONS[q.aggregation ?? ""]} ${m.label.toLowerCase()}`) + (by && ` by ${by}`);
}

/** FastAPI sends a sentence for our own refusals and a list for a failed validation. */
export function errorText(data: unknown, fallback: string): string {
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  const first = Array.isArray(detail) ? (detail[0] as { msg?: string })?.msg : undefined;
  return first?.replace(/^Value error, /, "") ?? fallback;
}

export async function ask(query: Query, range: { start: string; end: string }, project: string, signal?: AbortSignal) {
  const response = await fetch("/api/metrics/query", {
    method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...query, ...range }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(errorText(data, "Couldn’t load this chart."));
  if (data.project_id !== project) throw new Error("Workspace changed. Reload this page.");
  return data as Answer;
}
