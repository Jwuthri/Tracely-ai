import { PageHeader } from "@/app/components/PageHeader";

import { ReleaseGuardian } from "@/app/components/ReleaseGuardian";
import { ReleaseConfidence, ReleaseDemo, GateHistory } from "@/app/components/ReleaseConfidence";
import {
  getAgents,
  getGateCases,
  getGates,
  getScenarios,
  PAGE_SIZE,
  type GateRun,
} from "@/app/lib/api";
import { GateBadge } from "@/app/components/GateResult";
import { Pager, pageParam } from "@/app/components/Pager";
import { RowLink } from "@/app/components/RowLink";
import { RunGateButton } from "@/app/components/RunGateButton";
import { TimeAgo } from "@/app/components/TimeAgo";
import { IconChevron } from "@/app/components/icons";

function Counts({ g }: { g: GateRun }) {
  return (
    <span className="flex items-center gap-2.5 text-xs tabular-nums flex-wrap">
      <span className={g.passed ? "text-ok" : "text-fg-muted"}>{g.passed} passed</span>
      <span className={g.failed ? "text-fail" : "text-fg-faint"}>{g.failed} failed</span>
      <span className="text-fg-faint">{g.skipped} skipped</span>
    </span>
  );
}

export default async function GatesPage({
  searchParams,
}: {
  searchParams: Promise<{ page?: string; demo?: string; guardian?: string; confidence?: string; agent?: string }>;
}) {
  const query = await searchParams;
  if (query.demo === "1" && query.confidence === "1") return <ReleaseDemo />;
  if (query.demo === "1" || query.guardian === "1") {
    return <ReleaseGuardian key={query.demo} demo={query.demo === "1"}/>;
  }
  const page = pageParam(query.page);
  const [{ items: gates, total }, agents, cases, scenarios] = await Promise.all([
    getGates(PAGE_SIZE, (page - 1) * PAGE_SIZE),
    getAgents(),
    getGateCases(),
    getScenarios(),
  ]);
  const caseCounts: Record<string, number> = {};
  for (const c of cases) caseCounts[c.agent_id] = (caseCounts[c.agent_id] ?? 0) + 1;
  const runnableScenarios = scenarios
    .filter((s) => s.enabled)
    .map((s) => ({ id: s.id, agent_id: s.agent_id, title: s.title, kind: s.kind }));
  const ranked = [...agents].sort((a, b) => (caseCounts[b.id] ?? 0) - (caseCounts[a.id] ?? 0));

  return (
    <div className="space-y-6">
      <PageHeader title="Releases" docs="/product/gates" description="Can this build ship? Review the evidence before you deploy." />
      <ReleaseConfidence
        key={JSON.stringify([query.agent, agents.map(a => a.id), gates[0]?.id, gates[0]?.status])}
        agents={agents.map(({id, slug}) => ({id, slug}))}
        initialAgent={query.agent ?? gates[0]?.agent ?? agents[0]?.slug ?? ""}
      />
      <GateHistory page={page}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">All workspace gates</h2>
        <RunGateButton
          agents={ranked}
          caseCounts={caseCounts}
          cases={cases}
          scenarios={runnableScenarios}
        />
      </div>
      <div className="overflow-x-auto">
      <div className="min-w-[760px]">
      <div className="reveal card overflow-hidden" style={{ animationDelay: "80ms" }}>
        <div className="grid grid-cols-[122px_1fr_220px_120px_28px] items-center gap-3 border-b border-line bg-ink-900/50 px-4 py-2.5 text-xs font-medium text-fg-muted">
          <span>Result</span>
          <span>Agent / ref</span>
          <span>Cases</span>
          <span className="text-right">When</span>
          <span />
        </div>
        {gates.length === 0 ? (
          <div className="px-4 py-14 text-center text-[13px] text-fg-faint">
            No gate runs yet — click <span className="text-fg-muted">Run gate</span>, or wire the
            GitHub Action (<code className="text-fg-muted">.github/workflows/tracely-gate.yml</code>).
          </div>
        ) : (
          gates.map((g) => (
            <RowLink
              key={g.id}
              href={`/gates/${g.id}`}
              className="group grid grid-cols-[122px_1fr_220px_120px_28px] items-center gap-3 border-b border-line/50 px-4 py-3 transition-colors last:border-0 hover:bg-hilite/[0.025]"
            >
              <GateBadge status={g.status} />
              <span className="flex min-w-0 items-center gap-2 text-sm">
                <span className="text-fg">{g.agent}</span>
                <span className="rounded bg-ink-700 px-1.5 py-0.5 text-xs text-fg-muted">{g.env}</span>
                {g.git_ref && <span className="truncate text-fg-muted">{g.git_ref}</span>}
              </span>
              <Counts g={g} />
              <TimeAgo ts={g.created_at} className="text-right text-xs tabular-nums text-fg-faint" />
              <IconChevron className="h-4 w-4 justify-self-end text-fg-faint transition-colors group-hover:text-signal" />
            </RowLink>
          ))
        )}
      </div>

      </div>
      </div>
      <Pager
        page={page}
        pageSize={PAGE_SIZE}
        total={total}
        label="gate runs"
        href={(p) => `/gates?page=${p}${query.agent ? "&agent="+encodeURIComponent(query.agent) : ""}`}
      />
      </GateHistory>
    </div>
  );
}
