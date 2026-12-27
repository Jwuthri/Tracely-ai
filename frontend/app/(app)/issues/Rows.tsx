"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { TimeAgo } from "@/app/components/TimeAgo";
import type { Issue } from "./types";

const pct = (n: number) => (n > 0 && n < 0.001 ? "<0.1%" : (100 * n).toFixed(1) + "%");
export function Rows({ items, days }: { items: Issue[]; days: number }) {
  const [selected, set] = useState<string[]>([]);
  const [busy, start] = useState(false);
  const [error, report] = useState("");
  const router = useRouter();
  async function apply(id?: string) {
    if (
      !id &&
      !confirm(
        `Delete ${selected.length} issues and their triage history? Traces and regression cases will remain.`
      )
    )
      return;
    start(true);
    report("");
    try {
      const res = await fetch(id ? "/api/issues" : "/api/clusters", {
        method: id ? "POST" : "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(id ? { id, action: "ignore" } : { cluster_ids: selected }),
      });
      if (!res.ok) throw Error();
      set([]);
      router.refresh();
    } catch {
      report("Could not update the selection. Refresh and try again.");
    } finally {
      start(false);
    }
  }
  if (!items.length)
    return (
      <section className="card p-12 text-center">
        <h2>No issues in this view</h2>
        <p className="mt-2 text-fg-muted">
          Try a wider time range or another status. Issues appear automatically when evaluated traces fail.
        </p>
        <a className="ilink mt-4 inline-block" href="/issues?status=all">
          View all issues →
        </a>
      </section>
    );
  return (
    <section className="card overflow-hidden">
      {error && (
        <div role="alert" className="p-3 text-fail">
          {error}
        </div>
      )}
      <div className="irow ihead">
        <input
          type="checkbox"
          aria-label="Select all issues on this page"
          checked={selected.length === items.length}
          onChange={(e) => set(e.target.checked ? items.map((i) => i.id) : [])}
        />
        {selected.length ? (
          <div className="col-span-full flex items-center gap-4 !col-start-2">
            {selected.length} selected{" "}
            <button className="text-fail" disabled={busy} onClick={() => apply()}>
              Delete
            </button>
          </div>
        ) : (
          <>
            <span>Issue · Last seen</span>
            <span>Activity · {days}d</span>
            <span>Events</span>
            <span>24h Δ</span>
            <span>Users</span>
            <span>Reach</span>
          </>
        )}
      </div>
      {items.map((c) => {
        const delta = c.today - c.prior;
        const high = Math.max(1, ...c.buckets);
        const tag = ["ignored", "resolved", "regressed", "new", "trending"].find((t) => c.tags.includes(t));
        return (
          <article key={c.id} className="irow ibody">
            <input
              type="checkbox"
              aria-label={`Select ${c.label}`}
              checked={selected.includes(c.id)}
              onChange={(e) =>
                set(e.target.checked ? [...selected, c.id] : selected.filter((id) => id !== c.id))
              }
            />
            <div className="iname min-w-0">
              <div className="mb-1 flex items-center gap-x-2 gap-y-1 flex-wrap text-xs text-fg-muted">
                <span className={`iseverity ${c.severity.toLowerCase()}`}>{c.severity || "Unrated"}</span>
                {tag && <span className={`itag ${tag}`}>{tag}</span>}
                <span>{c.agent}</span>· <TimeAgo ts={c.last} />
              </div>
              <a href={`/issues/${encodeURIComponent(c.id)}`} className="ititle">
                {c.label}
              </a>
              <div className="mt-1 flex items-center gap-2 text-xs text-fg-muted">
                <span className="truncate">
                  {c.taxonomy}
                  {c.owner && ` · ${c.owner}`}
                </span>
                {!c.tags.includes("ignored") && (
                  <button
                    className="iquiet"
                    disabled={busy}
                    onClick={() => apply(c.id)}
                    aria-label={`Ignore ${c.label}`}
                  >
                    Ignore
                  </button>
                )}
              </div>
            </div>
            <div
              className="ispark"
              role="img"
              aria-label={`Occurrences from oldest to newest: ${c.buckets.join(", ")}`}
            >
              {c.buckets.map((n, i) => (
                <i
                  key={i}
                  title={String(n)}
                  style={{ height: `${Math.max(5, (n * 100) / high)}%`, opacity: n ? 1 : 0.15 }}
                />
              ))}
            </div>
            <div title={`${c.count} of ${c.total} failure occurrences`}>
              <small>Events</small>
              {c.count}
              <em>{pct(c.impact)} share</em>
            </div>
            <div className={delta > 0 ? "text-fail" : delta < 0 ? "text-ok" : ""}>
              <small>24h Δ</small>
              {delta > 0 ? "+" : ""}
              {delta}
              <em>
                {c.today} vs {c.prior}
              </em>
            </div>
            <div>
              <small>Users</small>
              {c.users || "—"}
            </div>
            <div>
              <small>Reach</small>
              {c.reach == null ? "—" : pct(c.reach)}
              {c.reach != null && (
                <em>
                  {c.affected} / {c.population}
                </em>
              )}
            </div>
          </article>
        );
      })}
    </section>
  );
}
