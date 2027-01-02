import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { EvalCostPanel } from "@/app/components/EvalCostPanel";
import { MetaAnalysisPanel } from "@/app/components/MetaAnalysisPanel";
import { getOps, getTrends } from "@/app/lib/api";
import { DOCS_URL } from "@/app/lib/site";
import { getAgentMetrics, getVersionHistory, getVersionMetrics } from "@/app/lib/trends";
import { Compare, CompareRangeLink } from "./Compare";
import { Explorer } from "./Explorer";
import { getCosts } from "@/app/lib/costs";
import { ModelPrices } from "./ModelPrices";
import { MonthlyBudget } from "./MonthlyBudget";
import { Breakdown } from "./Breakdown";
import { GateSummary, Workspace } from "./Overview";
import { DateRange } from "./DateRange";
import { range, ranges } from "./range";
import type { Selection } from "./selection";
import { SavedViews } from "./SavedViews";
import { Dashboards } from "./Dashboards";
import { getDashboards, pickDashboard } from "@/app/lib/dashboards";
import { ReleaseHealth } from "./ReleaseHealth";
import { getReleases } from "@/app/lib/releases";

export const metadata = { title: "Trends" };
const views = ["Overview", "Performance", "Costs", "Compare", "Dashboards", "Analysis"];


type Query = Selection & { view?: string; days?: string; mode?: string; agent?: string; a?: string; b?: string; board?: string };

export default async function TrendsPage({ searchParams }: {
  searchParams: Promise<Query>;
}) {
  const raw = await searchParams;
  const query: Query = Object.fromEntries(Object.entries(raw).filter(([,v]) => typeof v === "string"));
  const view = views.find(v => v.toLowerCase() === query.view) ?? views[0];
  const chart = view !== "Compare" && view !== "Analysis";
  const clock = Date.now();
  const library = view === "Dashboards" ? await getDashboards() : null;
  const board = library && pickDashboard(library, query.board);
  // A dashboard opens with the range it was saved with, until the reader picks another.
  const selected = range(!chart ? { days: query.days }
    : board ? { ...query, days: query.days ?? String(board.config.days) } : query, clock);
  if (!selected) return <section role="alert" className="card p-6 text-sm">
    Choose a valid UTC range of up to 90 days. <Link href={`/trends?view=${view.toLowerCase()}`} className="text-signal">Reset dates</Link>
  </section>;
  const { days, dates, fixed, now } = selected;
  const RangeLink = view === "Compare" ? CompareRangeLink : Link;
  const link = (v: string, d: number) => `/trends?view=${v.toLowerCase()}${
    board && v === "Dashboards" ? "&board=" + encodeURIComponent(board.id) : ""}&days=${d}`;

  const tab = (v: string) => v === "Dashboards" && !query.days && !fixed ? "/trends?view=dashboards"
    : v === "Compare" || v === "Analysis" ? link(v, ranges.includes(days) ? days : 14)
    : `/trends?view=${v.toLowerCase()}&${selected.params}`;
  return (
    <div className="space-y-5">
      <PageHeader title="Trends" docs="/product/trends" description={fixed
        ? `${dates[0]} – ${dates.at(-1)} UTC${query.asof ? " · Fixed window ending " + now.slice(0, 16).replace("T", " ") + " UTC" : ""}`
        : view === "Overview" ? "Track agent performance, spot failures and check release health." : undefined}>
        {view !== "Analysis" && (
          <nav aria-label="Time range" className="flex flex-wrap rounded-lg border border-line bg-ink-900 p-1 text-[13px] font-medium tabular-nums">
            {ranges.map(d => (
              <RangeLink key={d} prefetch={false} scroll={false} href={link(view, d)} aria-label={`Last ${d} days`}
                aria-current={!fixed && days === d ? "true" : undefined}
                className={`rounded-md px-3 py-1.5 transition-colors ${!fixed && days === d ? "bg-ink-600 text-fg shadow-sm" : "text-fg-muted hover:text-fg"}`}>
                {d}d
              </RangeLink>
            ))}
            {chart && <DateRange key={selected.params} view={view} board={board?.id} today={new Date(clock).toISOString().slice(0,10)}
              start={selected.custom ? dates[0] : dates[1]} end={dates[dates.length - 1]} fixed={fixed} />}
          </nav>
        )}
      </PageHeader>
      <nav className="workspace-tabs" aria-label="Trends views">
        {views.map(v => (
          <Link key={v} prefetch={false} scroll={false} href={tab(v)} aria-current={view === v ? "page" : undefined}>
            {v}
          </Link>
        ))}
      </nav>
      {library && board ? (
        <Dashboards key={library.project_id + board.id + board.revision} library={library} board={board}
          missing={!!query.board && query.board !== board.id} days={fixed ? null : days}
          range={Object.fromEntries(new URLSearchParams(selected.bounds)) as { start: string; end: string }} />
      ) : view === "Analysis" ? <MetaAnalysisPanel /> : (
        <Dashboard query={query} key={view === "Compare" ? view : view + days} view={view} selected={selected} wider={link(view, 90)} />
      )}
    </div>
  );
}

async function Dashboard({ query, view, selected, wider }: {
  query: Query; view: string; selected: NonNullable<ReturnType<typeof range>>; wider: string;
}) {
  const { days, dates, now, bounds, fixed } = selected;
  const overview = view === "Overview";
  const costs = view === "Costs";
  if (view === "Compare") {
    const agents = await getAgentMetrics(days);
    const agentId = query.mode === "versions" ? query.agent || agents[0]?.agent_id || "" : undefined;
    const versions = agents.some(a => a.agent_id === agentId) && agentId
      ? await getVersionMetrics(agentId, days) : [];
    return <Compare key={JSON.stringify([days, agentId, query.a, query.b])}
      agents={agents} now={now} days={days} agentId={agentId} versions={versions}
      initialA={query.a} initialB={query.b} />;
  }
  const [trends, ops, history, report, releases] = await Promise.all([
    overview ? getTrends(days, bounds) : null,
    getOps(days, bounds).catch(() => null),
    getVersionHistory(days, bounds).catch(() => null),
    costs ? getCosts(days, bounds).catch(() => null) : null,
    overview ? getReleases(bounds).catch(() => null) : null,
  ]);
  if (query.project && history?.project_id !== query.project) return (
    <p role="alert" className="card p-5 text-sm">This view needs its original workspace. Switch back or{" "}
      <Link className="text-signal hover:underline" href={`/trends?view=${view.toLowerCase()}`}>open Trends for the current workspace</Link>.
    </p>
  );
  const hasData = trends ? trends.summary.total_traces > 0 : !!ops?.summary.traces;
  return (
    <>
      {costs && (report ? (
        <MonthlyBudget key={report.project_id} project_id={report.project_id} can_edit={report.can_edit} month={report.month} />
      ) : <p role="status" className="text-sm text-warn">Spend breakdown and budget couldn’t load. Refresh to try again.</p>)}
      {!ops && <p role="status" className="text-sm text-warn">Performance and usage data couldn’t load. Refresh to try again.</p>}
      {hasData ? (
        <Explorer query={query} key={JSON.stringify([history?.project_id, query])} history={history} dates={dates} now={now} days={days} trends={trends} ops={ops} costs={costs} />
      ) : (trends || ops) && <><SavedViews history={history} /><NoTraces days={days} fixed={fixed} wider={wider} /></>}
      {overview && hasData && <ReleaseHealth report={
        history && releases?.project_id !== history.project_id ? null : releases
      } />}
      {trends && (
        <div className="grid gap-5 lg:grid-cols-[1.25fr_1fr]">
          <GateSummary trends={trends} dates={dates} />
          <Workspace summary={trends.summary} />
        </div>
      )}
      {!overview && !costs && ops && hasData && <Breakdown ops={ops} />}
      {report && report.can_edit && !report.application.calls && (
        <section className="card pt-4"><ModelPrices key={report.project_id} costs={report} /></section>
      )}
      {report && report.application.calls > 0 && <Breakdown ops={ops} costs={report} />}
      {costs && <EvalCostPanel days={days} period={bounds} evaluation={report?.evaluation} />}
    </>
  );
}

function NoTraces({ days, wider, fixed }: { days: number; wider: string; fixed: boolean }) {
  return (
    <section className="card relative isolate overflow-hidden px-6 py-9 sm:px-10 sm:py-16">
      <svg aria-hidden="true" viewBox="0 0 600 300" preserveAspectRatio="xMaxYMid slice"
        className="absolute inset-y-0 right-0 -z-10 h-full w-full text-signal opacity-20 sm:w-[55%] sm:opacity-100">
        <defs>
          <linearGradient id="wave" x1="0" x2="1" y1="0" y2="0">
            <stop stopColor="currentColor" stopOpacity="0" />
            <stop offset=".65" stopColor="currentColor" />
            <stop offset="1" stopColor="rgb(var(--c-t-agent))" />
          </linearGradient>
        </defs>
        {Array.from({ length: 35 }, (_, i) => (
          <path key={i} stroke="url(#wave)" fill="none" strokeOpacity={0.72 - i * .018}
            d={`M0 150 C160 150 190 ${268 - i * 4} 290 ${150 + i * 2} S410 ${-70 + i * 10} 505 ${105 + i * 4} Q555 ${185 + i * 2} 620 150`} />
        ))}
      </svg>
      <h2 className="font-display text-xl font-semibold tracking-tight sm:text-2xl">No traces in {fixed ? "this date range" : `the last ${days} days`}</h2>
      <p className="mt-2 max-w-sm text-sm leading-6 text-fg-muted">
        {days < 90 ? "Try a longer range or connect your agent to see volume, failure rates and latency." : "Connect your agent or check the workspace receiving your traces."}
      </p>
      <div className="mt-6 flex flex-wrap items-center gap-5">
        <Link prefetch={false} className="btn-primary" href={days < 90 ? wider : "/traces"}>{days < 90 ? "Show 90 days" : "All traces"}</Link>
        <a className="text-sm font-medium text-fg transition-colors hover:text-signal" href={DOCS_URL + "/quickstart"} target="_blank" rel="noreferrer">Connect an agent ↗</a>
      </div>
    </section>
  );
}
