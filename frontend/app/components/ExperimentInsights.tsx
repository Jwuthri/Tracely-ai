import Link from "next/link";

type Bucket = { passed: number; failed: number; ungraded: number };
export type Metrics = {
  total: number;
  pass_rate: number | null;
  cost_usd: number | null;
  mean_cost_usd: number | null;
  cost_samples: number;
  latency_ms: number | null;
  p95_ms: number | null;
  retries: number;
  summary: string;
  clusters: { category: string; checks: string[]; count: number; examples: number[] }[];
  categories: Record<string, Bucket>;
};
export type Evidence = {
  attempts?: number;
  category?: string;
  latency_ms?: number | null;
  cost_usd?: number | null;
  messages?: unknown[];
  tool_calls?: unknown[];
  position?: number;
};
export const money = (amount: number) => "$" + amount.toFixed(5);
const ms = (n: number) => n.toFixed(1) + " ms";
const pct = (r: number) => (r * 100).toFixed(1) + "%";
function rate(b?: Bucket) {
  return b && b.passed + b.failed ? b.passed / (b.passed + b.failed) : null;
}
function Event({ value }: { value: unknown }) {
  const item = value as { role?: string; content?: unknown; name?: string; args?: unknown } | null;
  if (typeof item?.role === "string" && typeof item.content === "string" && Object.keys(item).length === 2) {
    return (
      <div className="mt-2 rounded-md border border-line p-3 text-xs">
        <strong className="text-signal">{item.role}</strong>
        <p className="mt-1 whitespace-pre-wrap break-words">{item.content}</p>
      </div>
    );
  }
  return (
    <pre className="mt-2 whitespace-pre-wrap break-words rounded-md border border-line p-3 text-xs">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}
export function Events({ row }: { row: Evidence }) {
  return (
    <>
      <p className="mt-1 break-words text-xs text-fg-muted">
        {[
          row.category,
          row.latency_ms != null && ms(row.latency_ms),
          row.cost_usd != null && money(row.cost_usd),
          row.attempts && row.attempts > 1 && row.attempts + " attempts",
        ]
          .filter(Boolean)
          .join(" · ")}
      </p>
      {(
        [
          ["Conversation", row.messages],
          ["Tool calls", row.tool_calls],
        ] as const
      ).map(([title, events]) =>
        events?.length ? (
          <details className="mt-2" key={title}>
            <summary className="cursor-pointer text-signal">
              {title} · {events.length}
            </summary>
            {events.map((event, i) => (
              <Event key={i} value={event} />
            ))}
          </details>
        ) : null
      )}
    </>
  );
}
export function Insights({
  data,
  baseline,
  url,
  summary,
}: {
  data: Metrics;
  baseline?: Metrics;
  url: string;
  summary?: string;
}) {
  const categories = Array.from(
    new Set([...Object.keys(data.categories), ...Object.keys(baseline?.categories || {})])
  );
  const measures = [
    { label: "Pass rate", format: pct, metric: "pass_rate" },
    { label: "Mean cost", format: money, metric: "mean_cost_usd" },
    { label: "Mean latency", format: ms, metric: "latency_ms" },
    { label: "P95 latency", format: ms, metric: "p95_ms" },
  ] as const;
  return (
    <section className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {measures.map(({ label, format, metric }) => {
          const scale =
            metric === "pass_rate" ? 1 : Math.max(baseline?.[metric] ?? 0, data[metric] ?? 0) || 1;
          return (
            <div className="rounded-lg border border-line p-3" key={label}>
              <h3 className="text-xs font-medium text-fg-muted">{label}</h3>
              {(baseline ? [baseline, data] : [data]).map((m, i) => {
                const value = m[metric];
                return (
                  <div className="mt-2" key={i}>
                    <div className="flex justify-between gap-2 text-xs tabular-nums">
                      <span>{baseline ? (i ? "Candidate" : "Baseline") : "Run"}</span>
                      <span>{value == null ? "—" : format(value)}</span>
                    </div>
                    <div className="mt-1 h-1.5 rounded bg-ink-900">
                      <div
                        className={"h-full rounded " + (baseline && !i ? "bg-fg-muted" : "bg-signal")}
                        style={{ width: pct((value ?? 0) / scale) }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          );
        })}
      </div>
      <p className="text-xs text-fg-muted">
        Cost reported for {data.cost_samples} of {data.total} examples
        {baseline && " · baseline " + baseline.cost_samples + " of " + baseline.total}. {data.retries}{" "}
        retries.
      </p>
      <p className="break-words">{data.summary}</p>
      {summary && (
        <div className="rounded-md border-l-2 border-signal bg-ink-900 p-3">
          <h3 className="mb-1 text-xs text-signal">Generated summary</h3>
          <p className="whitespace-pre-wrap break-words">{summary}</p>
        </div>
      )}
      {categories.length > 0 && (
        <details open={(categories.length > 1 && categories.length <= 6) || undefined}>
          <summary className="cursor-pointer text-signal">
            Performance by category · {categories.length}
          </summary>
          <div className="overflow-auto">
            <table className="mt-2 w-full text-left text-xs tabular-nums">
              <thead className="text-fg-muted">
                <tr>
                  <th>Category</th>
                  {baseline && <th>Baseline</th>}
                  <th>Pass rate</th>
                  <th>Failed</th>
                  <th>Ungraded</th>
                </tr>
              </thead>
              <tbody>
                {categories.map((name) => {
                  const bucket = data.categories[name],
                    a = rate(baseline?.categories[name]),
                    b = rate(bucket);
                  return (
                    <tr key={name} className="border-t border-line">
                      <td className="py-2 pr-3">{name}</td>
                      {baseline && <td>{a == null ? "—" : pct(a)}</td>}
                      <td
                        className={a != null && b != null && a !== b ? (b < a ? "text-fail" : "text-ok") : ""}
                      >
                        {b == null ? "—" : pct(b)}
                      </td>
                      <td>{bucket?.failed ?? "—"}</td>
                      <td>{bucket?.ungraded ?? "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </details>
      )}
      {!!data.clusters.length && (
        <details>
          <summary className="cursor-pointer text-signal">Failure groups · {data.clusters.length}</summary>
          {data.clusters.map((g, i) => (
            <div key={i} className="mt-2 flex flex-wrap gap-2 border-t border-line py-2 text-xs">
              <span className="break-words">
                {g.count} × {g.category} · {g.checks.join(" + ") || "Flagged"}
              </span>
              {g.examples.map((n) => (
                <Link
                  className="text-signal"
                  key={n}
                  href={url + "?page=" + Math.ceil(n / 100) + "#example-" + n}
                >
                  #{n}
                </Link>
              ))}
            </div>
          ))}
        </details>
      )}
    </section>
  );
}
