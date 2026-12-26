import { PageHeader } from "@/app/components/PageHeader";
import { getTrends } from "@/app/lib/api";
import { StatCard } from "@/app/components/ui";
import { Bars, Legend } from "@/app/components/Bars";
import { MetaAnalysisPanel } from "@/app/components/MetaAnalysisPanel";
import { EvalCostPanel } from "@/app/components/EvalCostPanel";
import { OpsPanel } from "@/app/components/OpsPanel";

const pct = (x: number) => `${Math.round(x * 100)}%`;
const mmdd = (d: string) => d.slice(5); // YYYY-MM-DD -> MM-DD

export default async function TrendsPage() {
  const t = await getTrends(14);
  const s = t.summary;

  return (
    <div className="space-y-6">
      <PageHeader title="Trends" docs="/product/trends">
        <span className="text-[13px] text-fg-muted">Last {t.days} days</span>
      </PageHeader>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label="Failure rate" value={pct(s.failure_rate)} accent="text-fail"
          sub={`${s.total_failures} of ${s.total_traces} traces`} delay={40} />
        <StatCard label="Gate pass rate" value={pct(s.gate_pass_rate)} accent="text-ok"
          sub={`${s.gate_runs} gate runs`} delay={70} />
        <StatCard label="Open issues" value={s.open_clusters} accent={s.open_clusters ? "text-warn" : "text-fg"}
          sub={`${s.resolved_clusters} resolved`} delay={100} />
        <StatCard label="Regression tests" value={s.cases} accent="text-signal"
          sub={s.mttr_hours != null ? `~${s.mttr_hours}h failure → test` : "in the test suite"} delay={130} />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="reveal card p-5" style={{ animationDelay: "150ms" }}>
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-[15px] font-semibold text-fg">Traces &amp; failures</h2>
            <span className="text-xs text-fg-muted">per day</span>
          </div>
          <Bars
            color="bg-signal/20"
            subColor="bg-fail/70"
            data={t.daily.map((d) => ({
              label: mmdd(d.date),
              value: d.traces,
              sub: d.failures,
              title: `${d.date}: ${d.failures} failing of ${d.traces} traces`,
            }))}
          />
          <Legend items={[["bg-signal/20", "traces"], ["bg-fail/70", "failing"]]} />
        </section>

        <section className="reveal card p-5" style={{ animationDelay: "170ms" }}>
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-[15px] font-semibold text-fg">Gate runs</h2>
            <span className="text-xs text-fg-muted">per day</span>
          </div>
          <Bars
            color="bg-ok/30"
            subColor="bg-fail/70"
            data={t.gates_daily.map((g) => ({
              label: mmdd(g.date),
              value: g.passed + g.failed,
              sub: g.failed,
              title: `${g.date}: ${g.passed} passed, ${g.failed} failed`,
            }))}
          />
          <Legend items={[["bg-ok/30", "passed"], ["bg-fail/70", "failed"]]} />
        </section>
      </div>

      <OpsPanel days={t.days} />

      <EvalCostPanel days={30} />

      <MetaAnalysisPanel />
    </div>
  );
}
