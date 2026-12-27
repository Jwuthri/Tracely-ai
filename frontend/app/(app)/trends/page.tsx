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
import { calendar } from "./series";

export const metadata = { title: "Trends" };
const views = ["Overview", "Performance", "Costs", "Compare", "Analysis"];
const ranges = [7, 14, 30, 90];

type Query = { view?: string; days?: string; mode?: string; agent?: string; a?: string; b?: string };

export default async function TrendsPage({ searchParams }: {
  searchParams: Promise<Query>;
}) {
  const query = await searchParams;
  const view = views.find(v => v.toLowerCase() === query.view) ?? views[0];
  const days = ranges.find(d => String(d) === query.days) ?? 14;
  const RangeLink = view === "Compare" ? CompareRangeLink : Link;
  const link = (v: string, d: number) => `/trends?view=${v.toLowerCase()}&days=${d}`;

  return (
    <div className="space-y-5">
      <PageHeader title="Trends" docs="/product/trends">
        {view !== "Analysis" && (
          <nav aria-label="Time range" className="flex rounded-lg border border-line bg-ink-900 p-1 text-[13px] font-medium tabular-nums">
            {ranges.map(d => (
              <RangeLink key={d} prefetch={false} scroll={false} href={link(view, d)} aria-label={`Last ${d} days`}
                aria-current={days === d ? "true" : undefined}
                className={`rounded-md px-3 py-1.5 transition-colors ${days === d ? "bg-ink-600 text-fg shadow-sm" : "text-fg-muted hover:text-fg"}`}>
                {d}d
              </RangeLink>
            ))}
          </nav>
        )}
      </PageHeader>
      <nav className="flex flex-wrap gap-x-4 gap-y-1 border-b border-line text-[13px] sm:justify-start sm:gap-7 sm:text-sm" aria-label="Trends views">
        {views.map(v => (
          <Link key={v} prefetch={false} scroll={false} href={link(v, days)} aria-current={view === v ? "page" : undefined}
            className={`-mb-px border-b-2 pb-3 pt-1 font-medium transition-colors ${v === view ? "border-signal text-fg" : "border-transparent text-fg-muted hover:text-fg"}`}>
            {v}
          </Link>
        ))}
      </nav>
      {view === "Analysis" ? <MetaAnalysisPanel /> : (
        <Dashboard query={query} key={view === "Compare" ? view : view + days} view={view} days={days} wider={link(view, 90)} />
      )}
    </div>
  );
}

async function Dashboard({ query, view, days, wider }: { query: Query; view: string; days: number; wider: string }) {
  const overview = view === "Overview";
  const costs = view === "Costs";
  const now = new Date().toISOString();
  if (view === "Compare") {
    const agents = await getAgentMetrics(days);
    const agentId = query.mode === "versions" ? query.agent || agents[0]?.agent_id || "" : undefined;
    const versions = agents.some(a => a.agent_id === agentId) && agentId
      ? await getVersionMetrics(agentId, days) : [];
    return <Compare key={JSON.stringify([days, agentId, query.a, query.b])}
      agents={agents} now={now} days={days} agentId={agentId} versions={versions}
      initialA={query.a} initialB={query.b} />;
  }
  const [trends, ops, history, report] = await Promise.all([
    overview ? getTrends(days) : null,
    getOps(days).catch(() => null),
    getVersionHistory(days).catch(() => null),
    costs ? getCosts(days).catch(() => null) : null,
  ]);
  const dates = calendar(now, days);
  const hasData = trends ? trends.summary.total_traces > 0 : !!ops?.summary.traces;
  return (
    <>
      {costs && (report ? (
        <MonthlyBudget key={report.project_id} project_id={report.project_id} can_edit={report.can_edit} month={report.month} />
      ) : <p role="status" className="text-sm text-warn">Spend breakdown and budget couldn’t load. Refresh to try again.</p>)}
      {!ops && <p role="status" className="text-sm text-warn">Performance and usage data couldn’t load. Refresh to try again.</p>}
      {hasData ? (
        <Explorer key={history?.project_id ?? now} history={history} dates={dates} now={now} days={days} trends={trends} ops={ops} costs={costs} />
      ) : (trends || ops) && <NoTraces days={days} wider={wider} />}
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
      {costs && <EvalCostPanel days={days} evaluation={report?.evaluation} />}
    </>
  );
}

function NoTraces({ days, wider }: { days: number; wider: string }) {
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
      <h2 className="font-display text-xl font-semibold tracking-tight sm:text-2xl">No traces in the last {days} days</h2>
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
