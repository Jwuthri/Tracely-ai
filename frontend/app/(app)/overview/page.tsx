import Link from "next/link";
import { unstable_rethrow } from "next/navigation";
import { compactCount } from "@/app/components/ClusterMeter";
import { IconActivity, IconChevron, IconGate, IconLayers } from "@/app/components/icons";
import { TimeAgo } from "@/app/components/TimeAgo";
import { severityTone, type Attention } from "../incidents/types";
import type { Snapshot } from "../settings/ingestion/IngestionPanel";
import { getJson, getClusters, getGates, getTrends, type GateRun, type Trends } from "@/app/lib/api";
import { clusterHref, severity, type ClusterQuery } from "@/app/lib/clusterPriority";
import { calendar, count, dateLabel, percent, tracesLink } from "../trends/series";

export const metadata = { title: "Overview" };

const priority: ClusterQuery = { openOnly: true, sort: "severity", direction: "desc" };
const link = "inline-flex min-h-8 items-center gap-1 text-[13px] font-medium text-fg-muted transition-colors hover:text-signal";
const traceCount = (n: number) => `${count(n)} ${n === 1 ? "trace" : "traces"}`;
const heading = "font-display text-lg font-semibold tracking-tight";
type Day = Trends["daily"][number];

// Each section can survive an unavailable peer. Preserve the API client's sign-in redirect.
function unavailable(error: unknown) {
  unstable_rethrow(error);
  return null;
}

export default async function OverviewPage() {
  const now = new Date().toISOString();
  const [trends, clusters, gates, ingestion, incidents] = await Promise.all([
    getTrends(7).catch(unavailable),
    getClusters(undefined, 3, 0, priority).catch(unavailable),
    getGates(1).catch(unavailable),
    getJson<Snapshot>("/api/project/ingestion").catch(unavailable),
    getJson<Attention>("/api/incidents?compact=true&limit=3").catch(unavailable),
  ]);
  const missing = [!trends && "trace activity", !clusters && "failure clusters", !gates && "CI gates", !incidents && "incidents"]
    .filter((name): name is string => !!name);
  // The rolling seven-day query includes part of an eighth UTC date. Leave that
  // leading fragment out of the daily chart and never compare today to a full day.
  const days = calendar(now, 7).slice(1).map(date =>
    trends?.daily.find(d => d.date === date) ?? { date, traces: 0, failures: 0 });
  const active = !!trends?.summary.total_traces;
  const latest = gates?.items[0];
  const blocking = latest && ["FAIL", "INCOMPLETE", "INCONCLUSIVE", "NO_COVERAGE"].includes(latest.status) ? latest : null;
  const open = clusters?.items.filter(c => c.status === "OPEN") ?? [];
  const showInvestigations = active || !!blocking || !!clusters?.open;
  const hasRows = !!blocking || open.length > 0 || !!trends?.summary.total_failures;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <h1 className="font-display text-2xl font-bold tracking-tight sm:text-[28px]">Overview</h1>
        <Link prefetch={false} href="/settings/ingestion" className={link}><IngestionStatus data={ingestion} /> <IconChevron aria-hidden className="h-3.5 w-3.5" /></Link>
      </header>

      {!!missing.length && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/30 bg-warn/5 px-4 py-2 text-sm">
          <span>Couldn’t load {new Intl.ListFormat("en").format(missing)}.</span>
          <a className={link} href="/overview">Try again</a>
        </div>
      )}

      {incidents && incidents.counts.open > 0 && (
        <section className="card px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-x-4">
            <h2 className={heading}>Needs attention</h2>
            <Link prefetch={false} href="/incidents" className={link}>{count(incidents.counts.open)} open {incidents.counts.open === 1 ? "incident" : "incidents"} →</Link>
          </div>
          {incidents.items.map(i => (
            <Link key={i.id} prefetch={false} href={`/incidents?focus=${i.id}#${i.id}`}
              className="flex min-h-10 items-center gap-3 border-t border-line text-[13px] hover:text-signal">
              <span className={`w-14 shrink-0 text-xs font-semibold capitalize ${severityTone[i.severity]}`}>{i.severity}</span>
              <span className="min-w-0 truncate">{i.name}{i.agent && <span className="text-fg-muted"> · {i.agent}</span>}</span>
              <TimeAgo ts={i.opened_at} className="ml-auto shrink-0 text-xs text-fg-muted" />
            </Link>
          ))}
        </section>
      )}

      {trends && (active ? <Activity trends={trends} days={days} now={now} /> : (
        <section className="card p-6 sm:p-8">
          <h2 className={heading}>No traces in the last 7 days</h2>
          <p className="mt-1 text-sm text-fg-muted">Connect an agent or check where it sends traces.</p>
          <div className="mt-5 flex flex-wrap items-center gap-5">
            <Link prefetch={false} className="btn-primary" href="/setup">Set up tracing →</Link>
            <Link prefetch={false} className={link} href="/traces">All traces</Link>
          </div>
        </section>
      ))}

      {showInvestigations && (
        <div className="grid gap-8 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:gap-12">
          <section className="min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-x-3 border-b border-line pb-2">
              <h2 className={heading}>Investigate</h2>
              {clusters && <Link prefetch={false} href={clusterHref(priority)} className={link}>
                {clusters.open ? `${count(clusters.open)} open ${clusters.open === 1 ? "cluster" : "clusters"}` : "Open clusters"} →
              </Link>}
            </div>
            <ul className="divide-y divide-line">
              {blocking && <BlockingGate gate={blocking} />}
              {open.map(c => {
                const level = severity(c.severity);
                return (
                  <Investigation key={c.id} href={`/clusters/${encodeURIComponent(c.id)}`}
                    title={c.label || c.taxonomy || "Failure cluster"} Icon={IconLayers} ts={c.last_seen_at}
                    detail={<>
                      {level && <span className={level === "high" ? "text-fail" : level === "medium" ? "text-warn" : ""}>{level[0].toUpperCase() + level.slice(1)} severity · </span>}
                      {traceCount(c.count)}{c.agent && ` · ${c.agent}`}
                    </>}
                  />
                );
              })}
              {!open.length && !!trends?.summary.total_failures && (
                <Investigation href={tracesLink(now, 7, undefined, true)} Icon={IconActivity}
                  title="Review failing traces" detail={`${count(trends.summary.total_failures)} in the last 7 days`} />
              )}
            </ul>
            {!hasRows && (
              <p className="py-4 text-sm leading-6 text-fg-muted">
                {clusters?.open === 0 && "No open clusters. "}
                {trends?.summary.total_failures === 0 && "No evaluation failures in the last 7 days."}
                {!!clusters?.open && "Open the cluster list to see all issues."}
              </p>
            )}
          </section>
          {active && <Changes before={days[4]} yesterday={days[5]} now={now} />}
        </div>
      )}
    </div>
  );
}

function IngestionStatus({ data }: { data: Snapshot | null }) {
  if (!data?.agents) return "Ingestion status unavailable";
  const inactive = data.agents.filter(a => a.inactive).length;
  if (inactive) return <span className="text-warn">{inactive} inactive {inactive === 1 ? "agent" : "agents"}</span>;
  if (data.errors?.length) return <span className="text-warn">Ingestion errors in the last 24h</span>;
  const latest = data.agents.reduce<string | null>((last, { last_received_at: at }) =>
    at && (!last || Date.parse(at) > Date.parse(last)) ? at : last, null);
  return latest ? <span>Last live trace <TimeAgo ts={latest} /></span> : "Ingestion diagnostics";
}

function Activity({ trends, days, now }: { trends: Trends; days: Day[]; now: string }) {
  const today = days[6];
  const peak = Math.max(...days.map(d => d.traces));
  const failures = today.traces ? today.failures : trends.summary.total_failures;
  const href = tracesLink(now, 7, today.traces ? today.date : undefined, !!failures);
  return (
    <section className="card grid items-center gap-7 p-5 sm:p-7 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:gap-12">
      <div className="min-w-0">
        <p className="text-[13px] font-medium text-fg-muted">Today so far · {dateLabel(today.date)} UTC</p>
        <h2 className="mt-2 font-display text-3xl font-semibold tracking-tight tabular-nums [overflow-wrap:anywhere] sm:text-4xl">
          {today.traces ? traceCount(today.traces) : "No traces yet today"}
        </h2>
        <p className="mt-2 text-sm text-fg-muted">
          {today.traces ? (
            failures ? <><strong className="font-medium text-fail">{count(failures)} failed evaluation</strong> ({percent(failures * 100 / today.traces)})</>
              : "No evaluation failures recorded"
          ) : `${count(failures)} of ${traceCount(trends.summary.total_traces)} failed evaluation in the last 7 days.`}
        </p>
        <Link href={href} prefetch={false} className="btn-primary mt-5">{failures ? "Review failures" : "View traces"} →</Link>
      </div>
      {peak > 0 && (
        <figure className="min-w-0">
          <figcaption className="mb-3 text-xs font-medium text-fg-muted">Daily traces · UTC</figcaption>
          <div className="flex gap-1.5 sm:gap-3">
            {days.map(d => {
              const label = `${dateLabel(d.date)} · ${traceCount(d.traces)} · ${count(d.failures)} failed evaluation`;
              return (
                <Link key={d.date} prefetch={false} href={tracesLink(now, 7, d.date)} title={label} aria-label={label}
                  className="group flex min-w-0 flex-1 flex-col items-center gap-2 text-xs text-fg-muted transition-colors hover:text-signal">
                  <span className="text-[11px] tabular-nums">{compactCount(d.traces)}</span>
                  <span className="flex h-20 w-full max-w-10 items-end rounded-md bg-hilite/[0.04] group-hover:bg-signal/10">
                    <span className={`w-full rounded-md transition-colors group-hover:bg-signal ${d === today ? "bg-signal" : "bg-signal/40"}`}
                      style={{ height: `${d.traces / peak * 100}%` }} />
                  </span>
                  {d === today ? "Today" : d.date.slice(-2)}
                </Link>
              );
            })}
          </div>
        </figure>
      )}
    </section>
  );
}

function Changes({ before, yesterday, now }: { before: Day; yesterday: Day; now: string }) {
  const rows = [
    { label: "Traces", value: (d: Day) => count(d.traces), failing: false },
    { label: "Failed traces", value: (d: Day) => count(d.failures), failing: true },
  ];
  const rate = (d: Day) => d.failures * 100 / d.traces;
  const delta = before.traces && yesterday.traces ? rate(yesterday) - rate(before) : null;
  const points = delta === null ? 0 : Number(Math.abs(delta).toFixed(2));
  if (delta !== null) {
    rows.push({ label: "Failure rate", value: d => percent(rate(d)), failing: true });
  }
  const dates = [before, yesterday];
  return (
    <section className="min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-x-3 border-b border-line pb-2">
        <h2 className={heading}>What changed</h2>
        <Link prefetch={false} href="/trends?days=7" className={link}>Trends →</Link>
      </div>
      {delta !== null && points > 0 && (
        <p className="mt-4 text-[13px] text-fg-muted">
          Yesterday’s failure rate {delta > 0 ? "rose" : "fell"} by{" "}
          <strong className={delta > 0 ? "font-medium text-fail" : "font-medium text-ok"}>
            {count(points)} percentage {points === 1 ? "point" : "points"}
          </strong>.
        </p>
      )}
      {!before.traces && !yesterday.traces ? (
        <p className="py-4 text-sm leading-6 text-fg-muted">No traces on the last two complete UTC days to compare.</p>
      ) : (
        <table className="mt-3 w-full table-fixed text-right text-sm tabular-nums">
          <thead className="text-xs text-fg-muted">
            <tr>
              <th scope="col" className="w-2/5 py-2 text-left font-normal">UTC</th>
              {dates.map(d => <th key={d.date} scope="col" className="font-normal">{dateLabel(d.date)}</th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map(row => (
              <tr key={row.label}>
                <th scope="row" className="py-3 text-left font-normal">{row.label}</th>
                {dates.map(d => (
                  <td key={d.date} className={d === before ? "text-fg-muted" : "font-medium"}>
                    <Link prefetch={false} href={tracesLink(now, 7, d.date, row.failing)}
                      aria-label={`${row.label}, ${dateLabel(d.date)}, ${row.value(d)}`}
                      className="block py-3 transition-colors [overflow-wrap:anywhere] hover:text-signal hover:underline">
                      {row.value(d)}
                    </Link>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function BlockingGate({ gate }: { gate: GateRun }) {
  const title = gate.status === "FAIL" ? "Latest CI gate failed"
    : gate.status === "INCONCLUSIVE" ? "Latest CI gate inconclusive"
    : gate.status === "INCOMPLETE" ? "Latest CI gate incomplete" : "Latest CI gate had no coverage";
  const detail = [gate.agent, gate.pr_number ? `PR #${gate.pr_number}` : gate.git_ref,
    gate.failed ? `${count(gate.failed)} failed ${gate.failed === 1 ? "case" : "cases"}` : gate.env].filter(Boolean).join(" · ");
  return <Investigation Icon={IconGate} title={title} href={`/gates/${encodeURIComponent(gate.id)}`} detail={detail} ts={gate.created_at} />;
}

function Investigation({ href, title, detail, Icon, ts }: {
  href: string; title: string; detail: React.ReactNode; Icon: typeof IconGate; ts?: string | null;
}) {
  return (
    <li>
      <Link prefetch={false} href={href} className="group flex items-center gap-3 py-4">
        <Icon aria-hidden className="h-4 w-4 shrink-0 text-fg-muted transition-colors group-hover:text-signal" />
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
          <span className="line-clamp-2 text-sm font-medium transition-colors group-hover:text-signal">{title}</span>
          <span className="mt-1 block text-xs leading-5 text-fg-muted">{detail}</span>
        </span>
        {ts && <TimeAgo ts={ts} className="shrink-0 text-xs tabular-nums text-fg-muted" />}
        <IconChevron aria-hidden className="h-4 w-4 shrink-0 text-fg-muted transition-colors group-hover:text-signal" />
      </Link>
    </li>
  );
}
