import { getMe } from "@/app/lib/auth";
import { getAgents, getSessions, getSessionsCount } from "@/app/lib/api";
import { TracesExplorer } from "@/app/components/TracesExplorer";
import { queryFromView, viewFromParams } from "@/app/lib/tracesView";

// First page is rendered server-side for fast first paint; TracesExplorer pages/filters from there.
// The URL carries the view (range/agent/sort/filter/q), so a shared link renders the same list.
const PAGE = 50;

export default async function TracesPage({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  const view = viewFromParams(await searchParams);
  const query = queryFromView(view);
  const [threads, agents, total, me] = await Promise.all([
    getSessions({ ...query, limit: PAGE }),
    getAgents(),
    getSessionsCount(query),
    getMe(),
  ]);
  return (
    <TracesExplorer initial={threads} initialTotal={total} initialView={view}
      searchScope={me?.project_id ? JSON.stringify([me.project_id, me.user_id]) : undefined}
      pageSize={PAGE} hasMore={threads.length === PAGE && total > PAGE} agents={agents} />
  );
}
