import Link from "next/link";
import { getCluster } from "@/app/lib/api";
import { ClusterActions } from "@/app/components/ClusterActions";
import { SuggestedEvaluatorCard } from "@/app/components/SuggestedEvaluatorCard";
import { CopyId } from "@/app/components/CopyId";
import { Badge } from "@/app/components/ui";
import { IconArrowLeft } from "@/app/components/icons";
import { TimeAgo } from "@/app/components/TimeAgo";

function clusterVariant(s: string): "warn" | "ok" | "neutral" {
  if (s === "OPEN") return "warn";
  if (s === "PROMOTED") return "ok";
  return "neutral";
}

function fmtMs(ms?: number): string {
  if (!ms) return "";
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(2)}s`;
}

export default async function ClusterPage({ params }: { params: Promise<{ clusterId: string }> }) {
  const { clusterId } = await params;
  const c = await getCluster(clusterId);
  if (!c) {
    return (
      <div className="card p-10 text-center">
        <p className="text-fg-muted">Cluster not found.</p>
        <a href="/clusters" className="mt-3 inline-block text-signal">← failure clusters</a>
      </div>
    );
  }
  const members = c.members ?? [];
  const hist = c.histogram ?? [];
  const histMax = Math.max(1, ...hist.map((b) => b.count));
  const ev = c.suggested_evaluator;
  const versions = c.versions?.rows ?? [];
  const versioned = versions.some((v) => v.version);
  const introduced = c.versions?.introduced_in ?? null;

  return (
    <div className="space-y-6">
      <header className="reveal">
        <a href="/clusters" className="inline-flex items-center gap-1.5 text-[13px] text-fg-muted transition-colors hover:text-signal">
          <IconArrowLeft className="h-4 w-4" /> Failure clusters
        </a>
      </header>

      <div className="reveal card flex flex-wrap items-center justify-between gap-5 border-fail/30 bg-fail/[0.04] p-5">
        <div className="flex items-center gap-4">
          <div className="grid h-12 w-14 place-items-center rounded-xl border border-fail/40 bg-fail/10">
            <span className="font-display text-[24px] font-extrabold tabular-nums text-fail">{c.count}</span>
          </div>
          <div>
            <div className="font-display text-[20px] font-extrabold leading-tight text-fg">{c.label}</div>
            <div className="mt-1 flex flex-wrap items-center gap-2.5 font-mono text-[11.5px] text-fg-faint">
              <span>{c.taxonomy}</span>·<span>{c.agent}</span>·
              <Badge variant={clusterVariant(c.status)} dot>{c.status}</Badge>
              {c.severity && (
                <Badge variant={c.severity === "high" ? "fail" : c.severity === "medium" ? "warn" : "neutral"}>
                  {c.severity}
                </Badge>
              )}
            </div>
          </div>
        </div>
        <ClusterActions clusterId={c.id} status={c.status} />
      </div>

      {c.candidate_case_id && (
        <a
          href={`/cases/${c.candidate_case_id}`}
          className="reveal block rounded-lg border border-ok/30 bg-ok/[0.04] px-4 py-3 text-[13px] text-ok transition-colors hover:bg-ok/[0.08]"
        >
          → Promoted to a regression case
        </a>
      )}

      {hist.length > 0 && (
        <section className="reveal card p-5" style={{ animationDelay: "70ms" }}>
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-[13px] font-semibold text-fg">Occurrences</h2>
            <span className="font-mono text-[10px] uppercase tracking-wider text-fg-faint">over time</span>
          </div>
          <div className="flex h-20 items-end gap-1">
            {hist.map((b, i) => (
              <div
                key={i}
                className="flex-1 rounded-t bg-fail/60"
                style={{ height: `${b.count ? Math.max(8, (b.count / histMax) * 100) : 2}%` }}
                title={`${b.count} occurrence(s) · ${b.t.slice(0, 16).replace("T", " ")}`}
              />
            ))}
          </div>
        </section>
      )}

      {versions.length > 0 && (
        <section className="reveal card overflow-hidden" style={{ animationDelay: "80ms" }}>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-4 py-3">
            <h2 className="mr-auto text-[13px] font-semibold text-fg">By agent version</h2>
            {c.agent_id && versions.filter(v => v.version).length > 1 && (
              <Link prefetch={false} className="py-1 text-[13px] text-signal hover:underline"
                href={`/trends?view=compare&mode=versions&days=90&agent=${encodeURIComponent(c.agent_id)}`}>
                Compare versions →
              </Link>
            )}
            {introduced ? (
              <Badge variant="fail">introduced in {introduced}</Badge>
            ) : (
              <span className="font-mono text-[10px] uppercase tracking-wider text-fg-faint">production runs</span>
            )}
          </div>
          {versioned ? (
            <div className="divide-y divide-line">
              {versions.map((v) => (
                <div key={v.version ?? "—"} className="flex items-center gap-3 px-4 py-2.5 text-[12.5px]">
                  <span className={`w-28 truncate font-mono ${v.version === introduced ? "text-fail" : "text-fg"}`}>
                    {v.version ?? "unversioned"}
                  </span>
                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-700">
                    <div className="h-full bg-fail/70" style={{ width: `${v.runs ? (v.members / v.runs) * 100 : 0}%` }} />
                  </div>
                  <span className="w-40 text-right font-mono text-[11.5px] tabular-nums text-fg-muted">
                    {v.members} of {v.runs} run{v.runs === 1 ? "" : "s"}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <p className="px-4 py-3.5 text-[12.5px] text-fg-muted">
              These runs carry no agent version, so the failure can't be tied to a release. Pass{" "}
              <code className="font-mono text-fg">version=</code> to <code className="font-mono text-fg">tracely.agent(…)</code>{" "}
              (a git sha works) and this shows which release introduced it.
            </p>
          )}
        </section>
      )}

      {c.description && (
        <section className="reveal card overflow-hidden" style={{ animationDelay: "90ms" }}>
          <div className="border-b border-line px-4 py-3 text-[13px] font-semibold text-fg">Analysis</div>
          <p className="px-4 py-3.5 text-[13.5px] leading-relaxed text-fg-muted">{c.description}</p>
        </section>
      )}
      {c.proposed_fix && (
        <section className="reveal card overflow-hidden" style={{ animationDelay: "110ms" }}>
          <div className="border-b border-line px-4 py-3 text-[13px] font-semibold text-signal">Proposed fix</div>
          <p className="px-4 py-3.5 text-[13.5px] leading-relaxed text-fg-muted">{c.proposed_fix}</p>
        </section>
      )}

      {ev && <SuggestedEvaluatorCard ev={ev} />}

      <section className="reveal card overflow-hidden" style={{ animationDelay: "140ms" }}>
        <div className="border-b border-line px-4 py-3 text-[13px] font-semibold text-fg">
          Linked traces{" "}
          <span className="font-mono text-[11px] text-fg-faint">
            {/* the list is capped server-side — say so rather than implying it's all of them */}
            {(c.member_total ?? members.length) > members.length
              ? `(${members.length} of ${c.member_total})`
              : `(${members.length})`}
          </span>
        </div>
        {members.map((m, i) => {
          // What actually distinguishes one member from another. `summary` only exists once a
          // cluster has been LLM-analyzed and a crash trace has no input, so falling through to
          // the raw error / judge reason is what keeps every row saying something.
          const why = m.summary || m.failed?.find((f) => f.reason)?.reason || m.error;
          return (
            <div key={i} className="group border-b border-line/50 px-4 py-3 text-[12.5px] last:border-0 hover:bg-hilite/[0.02]">
              <div className="flex items-baseline justify-between gap-3">
                <span className="flex min-w-0 items-baseline gap-2.5">
                  <a href={`/traces/${m.trace_id}`} className="font-mono text-[12px] text-signal hover:underline">
                    {m.trace_id.slice(0, 12)}…
                  </a>
                  {m.is_medoid && <Badge variant="signal">representative</Badge>}
                  {m.failed?.map((f) => (
                    <span key={f.name} className="shrink-0 rounded border border-fail/25 bg-fail/10 px-1.5 py-0.5 font-mono text-[10px] text-fail">
                      {f.name.replace(/^tracely\.(run|tool|span)\./, "")}
                    </span>
                  ))}
                </span>
                <span className="flex shrink-0 items-baseline gap-2.5 font-mono text-[10.5px] text-fg-faint">
                  {m.latency_ms ? <span>{fmtMs(m.latency_ms)}</span> : null}
                  {m.ts && <TimeAgo ts={m.ts} />}
                  <CopyId value={m.trace_id} label="trace id" />
                </span>
              </div>
              {m.input && (
                <p className="mt-2 flex items-start gap-1.5 text-[12px] text-fg-muted">
                  <span className="shrink-0 select-none font-mono text-[10px] uppercase text-fg-faint">ask</span>
                  <span className="line-clamp-2">{m.input}</span>
                </p>
              )}
              {why && (
                <p className="mt-1.5 flex items-start gap-1.5 text-[12px] leading-relaxed text-fg-muted">
                  <span className="shrink-0 select-none font-mono text-[10px] uppercase text-fail/70">why</span>
                  <span className="line-clamp-3">{why}</span>
                </p>
              )}
              {/* the raw exception, when it isn't already the line above */}
              {m.error && why !== m.error && (
                <p className="mt-1.5 truncate font-mono text-[11px] text-fail/80">{m.error}</p>
              )}
            </div>
          );
        })}
      </section>

      {c.signature && (
        <section className="reveal card overflow-hidden" style={{ animationDelay: "160ms" }}>
          <div className="border-b border-line px-4 py-3 text-[13px] font-semibold text-fg">Signature</div>
          <pre className="overflow-auto px-4 py-3 font-mono text-[11.5px] leading-relaxed text-fg-muted">{c.signature}</pre>
        </section>
      )}
    </div>
  );
}
