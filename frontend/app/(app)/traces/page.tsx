import { PageHeader } from "@/app/components/PageHeader";
import { getAgents, getSessions, getSessionsCount } from "@/app/lib/api";
import { TracesExplorer } from "@/app/components/TracesExplorer";
import { queryFromView, viewFromParams } from "@/app/lib/tracesView";

// First page is rendered server-side for fast first paint; TracesExplorer pages/filters from there.
// The URL carries the view (range/agent/sort/filter/q), so a shared link renders the same list.
const PAGE = 50;

export default async function TracesPage({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const view = viewFromParams(await searchParams);
  const query = queryFromView(view);
  const [threads, agents, total] = await Promise.all([
    getSessions({ ...query, limit: PAGE }),
    getAgents(),
    getSessionsCount(query),
  ]);
  return (
    <div className="space-y-6">
      <PageHeader title="Traces" docs="/product/traces" />

      <TracesExplorer initial={threads} initialTotal={total} initialView={view} pageSize={PAGE} hasMore={threads.length === PAGE} agents={agents} />
    </div>
  );
}
