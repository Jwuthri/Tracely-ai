import { PageHeader } from "@/app/components/PageHeader";
import { getClusters, getLlmKeyConfigured, PAGE_SIZE } from "@/app/lib/api";
import { clusterHref, clusterQuery, rankClusters, type ClusterEvidence, type ClusterQuery } from "@/app/lib/clusterPriority";
import { Badge } from "@/app/components/ui";
import { ClusterList } from "@/app/components/ClusterList";
import { Pager, pageParam } from "@/app/components/Pager";
import { RebuildButton } from "@/app/components/RebuildButton";

async function loadClusters(query: ClusterQuery, page: number) {
  const start = (page - 1) * PAGE_SIZE;
  const result = await getClusters(query.minSize, PAGE_SIZE, start, query);
  if (!result.items.length || result.items[0].agent_total !== undefined) {
    const rows = result.items.map(({ id, label, agent, taxonomy, count, status, severity, last_seen_at, agent_total }) => ({
      id, label, agent, taxonomy, count, status, severity, last_seen_at,
      agentTotal: agent_total ?? 0, impact: agent_total ? count / agent_total : null,
    }));
    return { rows, open: result.open, total: result.total };
  }

  // During a rolling deploy the old API ignores sorting and omits agent_total.
  // Only that API needs the entire matching set to rank issues across pages.
  const batch = 250;
  const first = start === 0 ? result : await getClusters(query.minSize, batch, 0);
  const evidence = new Map<string, ClusterEvidence>();
  let items = first.items;
  let offset = 0;
  while (items.length) {
    for (const { id, label, agent, taxonomy, count, status, severity, last_seen_at } of items) {
      // A concurrent update can move a cluster between pages. Count each ID only once.
      evidence.set(id, { id, label, agent, taxonomy, count, status, severity, last_seen_at });
    }
    offset += items.length;
    if (offset >= first.total) break;
    items = (await getClusters(query.minSize, batch, offset)).items;
  }
  const rows = rankClusters([...evidence.values()], query);
  return { rows: rows.slice(start, start + PAGE_SIZE), open: first.open, total: rows.length };
}

export default async function ClustersPage({
  searchParams,
}: {
  searchParams: Promise<{ min_size?: string; page?: string; sort?: string; dir?: string; status?: string }>;
}) {
  const sp = await searchParams;
  const query = clusterQuery(sp);
  const page = pageParam(sp.page);
  const [{ rows: clusters, open, total }, hasLlmKey] = await Promise.all([
    loadClusters(query, page), getLlmKeyConfigured(),
  ]);
  return (
    <div className="space-y-5">
      <PageHeader title="Failure clusters" docs="/product/clusters"
        description="Find recurring failures and turn them into regression tests.">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <Badge variant="warn">{open} open</Badge>
          <RebuildButton hasLlmKey={hasLlmKey} />
        </div>
      </PageHeader>

      <div className="group/metrics space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2 text-xs text-fg-muted sm:text-[13px]">
          <form className="flex flex-wrap items-center gap-x-2 gap-y-2 sm:gap-x-4">
            <input type="hidden" name="sort" value={query.sort} />
            <input type="hidden" name="dir" value={query.direction} />
            <label className="flex items-center gap-2">
              <span className="max-[359px]:sr-only">Min occurrences</span>
              <span className="min-[360px]:hidden" aria-hidden>Min</span>
              <input
                name="min_size" type="number" min={2} step={1}
                defaultValue={query.minSize} placeholder="Auto"
                className="w-16 rounded-md border border-line bg-ink-900 px-2 py-2 tabular-nums text-fg placeholder:text-fg-muted sm:w-[76px]"
              />
            </label>
            <label className="flex cursor-pointer items-center gap-2 py-2">
              <input type="checkbox" name="status" value="open" defaultChecked={query.openOnly} className="h-4 w-4 accent-signal" />
              Open only
            </label>
            <button type="submit" className="btn-ghost px-2 py-2 sm:px-3">Apply</button>
          </form>
          <details className="text-xs leading-5 text-fg-muted open:w-full">
            <summary className="w-fit cursor-pointer rounded py-1 hover:text-fg">How metrics work</summary>
            <div className="max-w-3xl space-y-1 py-2">
              <p><strong>Severity</strong> comes from Analyze failures. Unrated clusters sort last by severity.</p>
              <p><strong>Frequency</strong> counts traces in this cluster. Auto uses the project’s minimum occurrence setting.</p>
              <p>
                <strong>Impact</strong> is this cluster’s share of the agent’s failure occurrences.
                Divide frequency by the total count across this agent’s clusters that meet the minimum,
                including promoted and ignored issues. The list below shows both counts while this guide is open.
              </p>
            </div>
          </details>
        </div>
        <ClusterList key={clusterHref(query, page)} clusters={clusters} query={query} />
      </div>
      <Pager page={page} pageSize={PAGE_SIZE} total={total} label="clusters" href={(p) => clusterHref(query, p)} />
    </div>
  );
}
