import Link from "next/link";
import type { Trends } from "@/app/lib/api";
import { IconChevron, IconLayers, IconShield } from "@/app/components/icons";
import { count, dateLabel, percent } from "./series";

export function Workspace({ summary: s }: { summary: Trends["summary"] }) {
  const rows = [
    { link: "/clusters", Icon: IconLayers, label: "Open issues", value: s.open_clusters, detail: count(s.resolved_clusters) + " resolved" },
    { link: "/cases", Icon: IconShield, label: "Regression tests", value: s.cases, detail: s.mttr_hours != null ? s.mttr_hours + "h from failure to test on average" : "" },
  ];
  return (
    <section className="card px-5 pt-5">
      <h2 className="mb-2 flex items-center justify-between text-[15px] font-semibold">
        Workspace <span className="text-xs font-normal text-fg-muted">Current totals</span>
      </h2>
      {rows.map(({ Icon, label, detail, value, link }) => (
        <Link key={link} href={link} className="group flex items-center gap-3 border-b border-line py-4 last:border-0">
          <Icon className="h-4 w-4 shrink-0 text-fg-muted" aria-hidden />
          <span className="mr-auto text-sm transition-colors group-hover:text-signal">
            {label}{detail && <span className="block text-xs text-fg-muted">{detail}</span>}
          </span>
          <strong className="font-display text-xl font-semibold">{count(value)}</strong>
          <IconChevron className="h-4 w-4 text-fg-muted transition-colors group-hover:text-signal" aria-hidden />
        </Link>
      ))}
    </section>
  );
}

export function GateSummary({ trends, dates }: { trends: Trends; dates: string[] }) {
  const runs = trends.summary.gate_runs;
  const map = new Map(trends.gates_daily.map(g => [g.date, g]));
  const passed = trends.gates_daily.reduce((sum, g) => sum + g.passed, 0);
  const failed = trends.gates_daily.reduce((sum, g) => sum + g.failed, 0);
  const max = Math.max(1, ...trends.gates_daily.map(g => g.passed + g.failed));
  return (
    <section className="card min-w-0 p-5">
      <h2 className="flex items-center justify-between text-[15px] font-semibold">CI gates
        {!!runs && <Link href="/gates" className="text-[13px] font-medium text-fg-muted transition-colors hover:text-signal">View runs →</Link>}
      </h2>
      {!runs ? (
        <div className="mt-6">
          <h3 className="text-sm font-medium">No runs in the last {trends.days} days</h3>
          <p className="mt-1 text-[13px] text-fg-muted">Run a gate to check your regression tests and track pass rates.</p>
          <Link href="/gates" className="mt-3 inline-block text-[13px] font-medium text-signal hover:underline">Open CI gates →</Link>
        </div>
      ) : (
        <>
          <div className="my-3 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs text-fg-muted">
            <span><b className="mr-1 font-display text-2xl font-semibold text-fg">{percent(passed * 100 / runs)}</b>pass rate</span>
            <span><i className="mr-1 inline-block h-2 w-2 rounded-sm bg-ok" />{count(passed)} passed</span>
            <span><i className="mr-1 inline-block h-2 w-2 rounded-sm bg-fail" />{count(failed)} failed</span>
            {runs > passed + failed && <span>{count(runs - passed - failed)} other</span>}
          </div>
          <div className="flex h-14 items-end gap-px sm:gap-[2px] border-b border-line-bright">
            {dates.map(date => {
              const g = map.get(date);
              return (
                <div key={date} className="flex h-full min-w-0 flex-1 flex-col justify-end"
                  title={`${date} · ${g?.passed ?? 0} passed, ${g?.failed ?? 0} failed`}>
                  <span className="sr-only">{date} · {g?.passed ?? 0} passed, {g?.failed ?? 0} failed</span>
                  <div className="rounded-t-sm bg-fail" style={{ height: (g?.failed ?? 0) / max * 100 + "%" }} />
                  <div className="rounded-t-sm bg-ok/75" style={{ height: (g?.passed ?? 0) / max * 100 + "%" }} />
                </div>
              );
            })}
          </div>
          <div className="mt-2 flex justify-between text-xs text-fg-muted"><span>{dateLabel(dates[0])}</span>{dateLabel(dates[dates.length - 1])}</div>
        </>
      )}
    </section>
  );
}
