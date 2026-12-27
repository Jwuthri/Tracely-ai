import Link from "next/link";
import { unstable_rethrow } from "next/navigation";
import { compactCount } from "@/app/components/ClusterMeter";
import { IconActivity, IconBell, IconCheck, IconChevron, IconGate, IconLayers, IconTrend } from "@/app/components/icons";
import { TimeAgo } from "@/app/components/TimeAgo";
import { type Attention } from "../incidents/types";
import type { Snapshot } from "../settings/ingestion/IngestionPanel";
import { getJson, getOps, getGates, getTrends, type Trends } from "@/app/lib/api";
import { getMe } from "@/app/lib/auth";
import type { Inbox } from "../issues/types";
import { SinceVisit } from "./SinceVisit";
import { actions, period, type Action } from "./actions";
import { calendar, count, dateLabel, percent, tracesLink } from "../trends/series";

export const metadata = { title: "Overview" };

const icons = { Incident: IconBell, Issue: IconLayers, "CI gate": IconGate, Anomaly: IconTrend, Evaluation: IconActivity };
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
  const [trends, issues, gates, ingestion, incidents, ops, me] = await Promise.all([
    getTrends(period).catch(unavailable),
    getJson<Inbox>("/api/issues?status=open&sort=priority&limit=3").catch(unavailable),
    getGates(1).catch(unavailable),
    getJson<Snapshot>("/api/project/ingestion").catch(unavailable),
    getJson<Attention>("/api/incidents?compact=true&limit=3").catch(unavailable),
    getOps(period).catch(unavailable),
    getMe().catch(unavailable),
  ]);
  const missing = [!trends && "trace activity", !issues && "issues", !gates && "CI gates", !incidents && "incidents", !ops && "performance"]
    .filter((name): name is string => !!name);
  // Show seven calendar days and compare only the last two complete days.
  const days = calendar(now, 7).slice(1).map(date =>
    trends?.daily.find(d => d.date === date) ?? { date, traces: 0, failures: 0 });
  const active = !!trends?.summary.total_traces;
  const latest = gates?.items[0];
  const rows = actions(now, incidents, issues, latest, trends, ops);
  const today = days[6];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <div>
          <h1 className="font-display text-2xl font-bold tracking-tight sm:text-[28px]">Overview</h1>
          {me?.user_id && issues && incidents && gates && me.project_id === incidents.project_id && (
            <SinceVisit key={JSON.stringify([me.user_id, me.project_id])} user={me.user_id} project={me.project_id}
              current={{ at: now, issues: issues.total, incidents: incidents.counts.open, gate: latest?.status ?? null }} />
          )}
        </div>
        <Link prefetch={false} href="/settings/ingestion" className={link}><IngestionStatus data={ingestion} /> <IconChevron aria-hidden className="h-3.5 w-3.5" /></Link>
      </header>

      {!!missing.length && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/30 bg-warn/5 px-4 py-2 text-sm">
          <span>Couldn’t load {new Intl.ListFormat("en").format(missing)}.</span>
          <a className={link} href="/overview">Try again</a>
        </div>
      )}

      {rows.length > 0 ? (
        <section aria-labelledby="attention" className="card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 px-4 py-3 sm:px-6">
            <h2 id="attention" className={heading}>Needs attention</h2>
            <div className="flex flex-wrap gap-x-5">
              {!!incidents?.counts.open && <Link prefetch={false} href="/incidents" className={link}>
                {count(incidents.counts.open)} open {incidents.counts.open === 1 ? "incident" : "incidents"} →
              </Link>}
              {!!issues?.total && <Link prefetch={false} href="/issues" className={link}>
                {count(issues.total)} open {issues.total === 1 ? "issue" : "issues"} →
              </Link>}
            </div>
          </div>
          <ActionList rows={rows.slice(0, 4)} />
          {rows.length > 4 && (
            <details className="border-t border-line">
              <summary className="cursor-pointer px-4 py-3 text-sm text-fg-muted hover:text-signal sm:px-6">
                More to review ({rows.length - 4})
              </summary>
              <ActionList rows={rows.slice(4)} />
            </details>
          )}
        </section>
      ) : active && !missing.length && (
        <div className="flex items-center gap-3 py-3">
          <IconCheck aria-hidden className="h-5 w-5 text-ok" />
          <h2 className={heading}>No pending reviews</h2>
        </div>
      )}

      {trends && (active ? (
        <details className="card group/activity">
          <summary className="flex cursor-pointer flex-wrap items-center gap-x-4 gap-y-1 px-4 py-4 sm:px-6">
            <IconChevron aria-hidden className="h-4 w-4 text-fg-muted group-open/activity:rotate-90" />
            <span className="text-sm font-medium">Trace activity</span>
            <span className="text-[13px] tabular-nums text-fg-muted">
              {traceCount(today.traces)} today · {count(today.failures)} failed
            </span>
            <span className="ml-auto text-xs text-fg-muted">UTC</span>
          </summary>
          <div className="grid gap-6 border-t border-line p-4 sm:p-6 lg:grid-cols-[1.3fr_1fr]">
            <Activity trends={trends} days={days} now={now} />
            <Changes before={days[4]} yesterday={days[5]} now={now} />
          </div>
        </details>
      ) : (
        <section className="card p-6 sm:p-8">
          <h2 className={heading}>No traces in the last 14 days</h2>
          <p className="mt-1 text-sm text-fg-muted">Connect an agent or check where it sends traces.</p>
          <div className="mt-5 flex flex-wrap items-center gap-5">
            <Link prefetch={false} className="btn-primary" href="/setup">Set up tracing →</Link>
            <Link prefetch={false} className={link} href="/traces">All traces</Link>
          </div>
        </section>
      ))}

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
  const href = tracesLink(now, period, today.traces ? today.date : undefined, !!failures);
  return (
    <section className="grid min-w-0 gap-5">
      <div className="min-w-0">
        <p className="text-[13px] font-medium text-fg-muted">Today so far · {dateLabel(today.date)} UTC</p>
        <h2 className="mt-2 font-display text-3xl font-semibold tracking-tight tabular-nums [overflow-wrap:anywhere] sm:text-4xl">
          {today.traces ? traceCount(today.traces) : "No traces yet today"}
        </h2>
        <p className="mt-2 text-sm text-fg-muted">
          {today.traces ? (
            failures ? <><strong className="font-medium text-fail">{count(failures)} failed evaluation</strong> ({percent(failures * 100 / today.traces)})</>
              : "No evaluation failures recorded"
          ) : `${count(failures)} of ${traceCount(trends.summary.total_traces)} failed evaluation in the last 14 days.`}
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

function ActionList({ rows }: { rows: Action[] }) {
  return (
    <ul>
      {rows.map(row => {
        const Icon = icons[row.kind];
        const tone = row.priority <= 1 ? "bg-fail/10 text-fail" : row.priority <= 4 ? "bg-warn/10 text-warn" : "bg-hilite/5 text-fg-muted";
        return (
          <li key={row.href} className="border-t border-line">
            <Link prefetch={false} href={row.href}
              className="group grid grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 gap-y-1 px-4 py-4 transition-colors hover:bg-hilite/[.04] sm:grid-cols-[auto_minmax(0,1fr)_auto] sm:gap-x-4 sm:px-6">
              <span className={`flex h-9 w-9 items-center justify-center rounded-lg ${tone}`}>
                <Icon aria-hidden className="h-5 w-5" />
              </span>
              <span className="min-w-0 [overflow-wrap:anywhere]">
                <span className="line-clamp-2 text-sm font-medium group-hover:text-signal">{row.title}</span>
                <span className="mt-1 block text-xs leading-5 text-fg-muted">
                  {row.kind}{row.detail && ` · ${row.detail}`}{row.ts && <> · <TimeAgo ts={row.ts} /></>}
                </span>
              </span>
              <span className="col-start-2 inline-flex items-center gap-1 text-[13px] font-medium text-signal group-hover:underline sm:col-start-3">
                {row.next} <IconChevron aria-hidden className="h-3.5 w-3.5" />
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}
