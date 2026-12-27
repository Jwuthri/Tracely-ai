"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { metrics, severity, sortHref, type ClusterQuery, type ClusterRow } from "../lib/clusterPriority";
import styles from "./ClusterList.module.css";
import { IconChevron } from "./icons";
import { SelectBox } from "./SelectBox";
import { TimeAgo } from "./TimeAgo";
import { Badge } from "./ui";
import { compactCount } from "./ClusterMeter";
import { IgnoreCluster } from "./IgnoreCluster";

const countFormat = new Intl.NumberFormat("en");
const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });

function Impact({ cluster }: { cluster: ClusterRow }) {
  const { impact, count, agentTotal } = cluster;
  if (impact === null) return <span><span aria-hidden>—</span><span className="sr-only">Unavailable</span></span>;
  const share = impact > 0 && impact < 0.001 ? "<0.1%"
    : impact < 1 && impact > 0.999 ? ">99.9%" : percent.format(impact);
  const explanation = `${countFormat.format(count)} of ${countFormat.format(agentTotal)} occurrences for ${cluster.agent}`;
  return (
    <span className="inline-flex max-w-full flex-col items-end gap-1.5" title={explanation}>
      <span>{share}<span className="sr-only">, {explanation}</span></span>
      <span aria-hidden className="h-1 w-14 overflow-hidden rounded-full bg-hilite/10 group-has-[details[open]]/metrics:hidden">
        <span className="block h-full rounded-full bg-signal" style={{ width: `${impact * 100}%` }} />
      </span>
      <span aria-hidden className="hidden text-[11px] text-fg-muted [overflow-wrap:anywhere] group-has-[details[open]]/metrics:block">
        {countFormat.format(count)} of {countFormat.format(agentTotal)}
      </span>
    </span>
  );
}

function Severity({ value }: { value?: string }) {
  const level = severity(value);
  const color = level === "high" ? "text-fail" : level === "medium" ? "text-warn" : "text-fg-muted";
  return (
    <span className={`inline-flex items-center gap-1.5 font-medium ${color}`}>
      {level && (
        <svg aria-hidden width="12" height="12" viewBox="0 0 12 12" fill="currentColor">
          <rect x="0" y="7" width="3" height="5" rx="1" />
          <rect x="4.5" y="4" width="3" height="8" rx="1" opacity={level === "low" ? 0.2 : 1} />
          <rect x="9" y="0" width="3" height="12" rx="1" opacity={level === "high" ? 1 : 0.2} />
        </svg>
      )}
      {level ? level[0].toUpperCase() + level.slice(1) : "Unrated"}
    </span>
  );
}

function clusterVariant(s: string): "warn" | "ok" | "neutral" {
  if (s === "OPEN") return "warn";
  if (s === "PROMOTED") return "ok";
  return "neutral";
}

/** The failure-cluster rows + multi-select delete. Clusters are derived from traces, so this is
 * pruning: noise, and issues left orphaned when their traces were deleted. */
export function ClusterList({ clusters, query }: { clusters: ClusterRow[]; query: ClusterQuery }) {
  const router = useRouter();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");

  const selectedIds = clusters.filter((c) => selected.has(c.id)).map((c) => c.id);
  const allSelected = clusters.length > 0 && selectedIds.length === clusters.length;

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }

  async function deleteSelected() {
    const ids = selectedIds;
    if (!ids.length) return;
    if (!window.confirm(`Delete ${ids.length} cluster${ids.length === 1 ? "" : "s"}? Analyze re-forms any issue whose failing traces still exist.`)) return;
    setDeleting(true);
    setError("");
    try {
      const r = await fetch("/api/clusters", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cluster_ids: ids }),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? "delete failed");
      setSelected(new Set());
      router.refresh(); // the page is a Server Component — re-read the list from the server
    } catch (e) {
      setError(e instanceof Error ? e.message : "delete failed");
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div className={`reveal card ${styles.list}`} style={{ animationDelay: "80ms" }}>
      <div className={`${styles.header} rounded-t-xl border-b border-line bg-ink-900/50 font-mono text-[11px] uppercase tracking-wide text-fg-muted`}>
        {clusters.length > 0 ? (
          <SelectBox
            checked={allSelected}
            indeterminate={selectedIds.length > 0 && !allSelected}
            onChange={() => setSelected(allSelected ? new Set() : new Set(clusters.map((c) => c.id)))}
            label={allSelected ? "Clear selection" : "Select all clusters on this page"}
          />
        ) : (
          <span />
        )}
        <span className={styles.wide}>Failure</span>
        {metrics.map((metric) => {
          const active = query.sort === metric;
          const ascending = active && query.direction === "asc";
          const current = ascending ? "ascending" : "descending";
          const next = active && !ascending ? "ascending" : "descending";
          return (
            <a
              key={metric}
              href={sortHref(query, metric)}
              aria-current={active ? "true" : undefined}
              aria-label={`${metric}${active ? `, sorted ${current}` : ""}. Sort ${next}`}
              className={`rounded py-3 text-right transition-colors hover:text-signal ${active ? "text-signal" : ""}`}
            >
              {metric} <span aria-hidden>{active ? (ascending ? "↑" : "↓") : "↕"}</span>
            </a>
          );
        })}
        <span className={styles.wide}>Status</span>
        <span className={`${styles.lastSeen} text-right`}>Last seen</span>
      </div>

      {selectedIds.length > 0 && (
        <div className="flex flex-wrap items-center gap-3 border-b border-line bg-ink-900/30 px-4 py-2">
          <span className="font-mono text-[11px] text-fg-muted">{selectedIds.length} selected</span>
          <button
            onClick={() => void deleteSelected()}
            disabled={deleting}
            className="rounded-lg border border-fail/40 bg-fail/10 px-3 py-1.5 text-xs font-medium text-fail transition-colors hover:bg-fail/20 disabled:opacity-50"
          >
            {deleting ? "Deleting…" : "Delete"}
          </button>
          <button
            onClick={() => setSelected(new Set())}
            className="rounded-lg px-2 py-1.5 text-xs text-fg-muted transition-colors hover:text-fg"
          >
            Clear
          </button>
          {error && <span role="alert" className="break-words text-[12px] text-fail">{error}</span>}
        </div>
      )}

      {clusters.length === 0 ? (
        <div className="px-4 py-14 text-center text-[13px] text-fg-muted">
          {query.openOnly || query.minSize
            ? "No clusters match this view. Try a lower minimum or include all statuses."
            : "No clusters to show. Clusters form as similar failures recur."}
        </div>
      ) : (
        <ul>
          {clusters.map((c) => (
            <li key={c.id} className={`${styles.row} group relative border-b border-line/70 text-[13px] transition-colors last:border-0 hover:bg-hilite/[0.025]`}>
              <div className={styles.select}>
                <SelectBox checked={selected.has(c.id)} onChange={() => toggle(c.id)} label={`Select "${c.label}"`} />
              </div>
              <div className={styles.failure}>
                <a
                  href={`/clusters/${c.id}`}
                  className="block text-sm font-medium text-fg after:absolute after:inset-0 group-hover:text-signal"
                  title={c.label}
                >
                  <span className="line-clamp-2 [overflow-wrap:anywhere]">{c.label}</span>
                </a>
                <div className="mt-1 flex min-w-0 items-center gap-2 text-xs text-fg-muted">
                  {c.agent && <span className="max-w-[55%] truncate font-mono" title={c.agent}>{c.agent}</span>}
                  {c.agent && c.taxonomy && <span aria-hidden>·</span>}
                  {c.taxonomy && <span className="truncate" title={c.taxonomy}>{c.taxonomy}</span>}
                </div>
              </div>
              <div className={styles.metric}>
                <span className={styles.caption}>Severity</span>
                <Severity value={c.severity} />
              </div>
              <div className={`${styles.metric} font-medium`} title={`${countFormat.format(c.count)} traces`}>
                <span className={styles.caption}>Frequency</span>
                <span className="sr-only">{countFormat.format(c.count)} traces</span>
                <span aria-hidden>{c.count >= 1000000 ? compactCount(c.count) : countFormat.format(c.count)}</span>
              </div>
              <div className={styles.metric}>
                <span className={styles.caption}>Impact</span>
                <Impact cluster={c} />
              </div>
              <div className={styles.status}>
                <Badge variant={clusterVariant(c.status)} className="justify-self-start" dot>{c.status}</Badge>
                <span className="text-right font-mono text-[11.5px] text-fg-muted" title={c.last_seen_at ?? undefined}>
                  <span className="sr-only">Last seen </span>
                  {c.last_seen_at ? <TimeAgo ts={c.last_seen_at} /> : "—"}
                </span>
              </div>
              <div className={styles.actions}>
                {c.status === "OPEN" && <IgnoreCluster clusterId={c.id} label={c.label} />}
                <IconChevron className="h-4 w-4 shrink-0 text-fg-muted transition-colors group-hover:text-signal" />
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
