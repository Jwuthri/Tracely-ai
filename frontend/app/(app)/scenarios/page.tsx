import { OfflineSuite } from "@/app/components/PairedSuite";
import { PageHeader } from "@/app/components/PageHeader";
import { getAgents, getScenarios } from "@/app/lib/api";
import { ScenariosManager } from "@/app/components/ScenariosManager";

export default async function ScenariosPage({searchParams}: {searchParams: Promise<{scenario?: string}>}) {
  const {scenario} = await searchParams;
  const [agents, scenarios] = await Promise.all([getAgents(), getScenarios()]);
  // Surface agents that already have scenarios first. A project can have dozens of registered
  // agents, and defaulting to whichever came back first lands you on an empty one every time
  // (same reason /gates ranks by promoted-case count).
  const counts: Record<string, number> = {};
  for (const s of scenarios) counts[s.agent_id] = (counts[s.agent_id] ?? 0) + 1;
  const ranked = [...agents].sort((a, b) => (counts[b.id] ?? 0) - (counts[a.id] ?? 0));

  const selected = scenarios.find(s => s.id === scenario);
  if (selected) ranked.sort((a,b) => Number(b.id === selected.agent_id) - Number(a.id === selected.agent_id));

  return (
    <div className="space-y-6">
      <PageHeader title="Scenarios" docs="/product/scenarios"
        description="Write a multi-turn test or import a conversation from Traces. Each run tests your agent endpoint and feeds the CI gate." />

      {agents.length === 0 && <OfflineSuite />}
      {agents.length === 0 ? (
        <div className="reveal card px-4 py-14 text-center text-[13px] text-fg-faint">
          No agents yet — send a trace first, then register the endpoint to drive.
        </div>
      ) : (
        <ScenariosManager key={selected?.id} focus={selected?.id} agents={ranked} counts={counts} initial={scenarios} />
      )}
    </div>
  );
}
