import { WatchLink } from "@/app/components/WatchLink";
import Link from "next/link";
import { ReleaseGuardian } from "@/app/components/ReleaseGuardian";
import { ReleaseReadiness } from "@/app/components/ReleaseReadiness";
import { DocLink } from "@/app/components/DocLink";
import {
  getAgents,
  getGateCases,
  getGates,
  getScenarios,
  PAGE_SIZE,
  type GateRun,
} from "@/app/lib/api";
import { Badge } from "@/app/components/ui";
import { Pager, pageParam } from "@/app/components/Pager";
import { RowLink } from "@/app/components/RowLink";
import { RunGateButton } from "@/app/components/RunGateButton";
import { TimeAgo } from "@/app/components/TimeAgo";
import { IconChevron } from "@/app/components/icons";

function gateVariant(s: string): "ok" | "fail" | "warn" | "info" | "neutral" {
  if (s === "PASS") return "ok";
  if (s === "FAIL") return "fail";
  if (s === "NO_COVERAGE" || s === "INCOMPLETE" || s === "INCONCLUSIVE") return "warn"; // blocking non-pass, not green
  if (s === "RUNNING") return "info";
  return "neutral";
}

function Counts({ g }: { g: GateRun }) {
  return (
    <span className="flex items-center gap-2.5 font-mono text-[11.5px]">
      <span className="text-ok">{g.passed}✓</span>
      <span className={g.failed ? "text-fail" : "text-fg-faint"}>{g.failed}✗</span>
      <span className="text-fg-faint">{g.skipped}–</span>
    </span>
  );
}

export default async function GatesPage({
  searchParams,
}: {
  searchParams: Promise<{ page?: string; demo?: string; guardian?: string }>;
}) {
  const query = await searchParams;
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
      <header className="reveal flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-3"><h1 className="font-display text-[26px] font-extrabold tracking-tight">CI gates</h1><DocLink path="/product/gates" /><WatchLink /></div>
          <p className="mt-1.5 max-w-2xl text-[14px] text-fg-muted">
            A PR is gated on the agent&apos;s regression suite — every promoted production failure
            must <span className="text-fg">not</span> recur. Runs in CI via the GitHub Action.
          </p>
        </div>
        <RunGateButton
          agents={ranked}
          caseCounts={caseCounts}
          cases={cases}
          scenarios={runnableScenarios}
        />
      </header>

      <div className="card flex flex-wrap items-center gap-3 p-4 text-sm">
        <div className="mr-auto">
          <h2 className="font-semibold">Release Guardian</h2>
          <p className="text-fg-muted">Check a commit against regression, Petri and workflow evidence.</p>
        </div>
        <Link href="/gates?demo=1" className="btn-ghost">Explore demo</Link>
        <Link href="/gates?guardian=1" className="btn-ghost">Check commit →</Link>
      </div>

      <ReleaseReadiness
        key={JSON.stringify([agents.map(a => a.id), gates[0]?.id, gates[0]?.status])}
        agents={agents.map(({id, slug}) => ({id, slug}))}
        gates={gates.map(({agent, git_ref}) => ({agent, git_ref}))}
      />

      <div className="reveal card overflow-hidden" style={{ animationDelay: "80ms" }}>
        <div className="grid grid-cols-[122px_1fr_150px_120px_28px] items-center gap-3 border-b border-line bg-ink-900/50 px-4 py-2.5 font-mono text-[10.5px] uppercase tracking-wider text-fg-faint">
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
              className="group grid grid-cols-[122px_1fr_150px_120px_28px] items-center gap-3 border-b border-line/50 px-4 py-3 transition-colors last:border-0 hover:bg-hilite/[0.025]"
            >
              <Badge variant={gateVariant(g.status)} dot>
                {g.status}
              </Badge>
              <span className="flex min-w-0 items-center gap-2 font-mono text-[12.5px]">
                <span className="text-fg">{g.agent}</span>
                <span className="rounded bg-ink-700 px-1.5 py-0.5 text-[10.5px] text-fg-faint">{g.env}</span>
                {g.git_ref && <span className="truncate text-fg-faint">{g.git_ref.slice(0, 8)}</span>}
              </span>
              <Counts g={g} />
              <TimeAgo ts={g.created_at} className="text-right font-mono text-[11.5px] text-fg-faint" />
              <IconChevron className="h-4 w-4 justify-self-end text-fg-faint transition-colors group-hover:text-signal" />
            </RowLink>
          ))
        )}
      </div>

      <Pager
        page={page}
        pageSize={PAGE_SIZE}
        total={total}
        label="gate runs"
        href={(p) => `/gates?page=${p}`}
      />
    </div>
  );
}
