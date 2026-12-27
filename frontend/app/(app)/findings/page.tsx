import Link from "next/link";
import { getJson } from "@/app/lib/api";
import { AuditFindingsInbox, type InboxItem } from "@/app/components/AuditFindingsInbox";
import { Defences } from "@/app/components/Defences";
import { ProductionScenarios } from "@/app/components/ProductionScenarios";
import { PageHeader } from "@/app/components/PageHeader";
import { FindingsRefresh } from "@/app/components/ExperimentTools";

export default async function FindingsPage({
  searchParams,
}: {
  searchParams: Promise<{ tab?: string; run?: string; finding?: string }>;
}) {
  const { tab, run, finding } = await searchParams;
  const items = await getJson<InboxItem[]>(
    "/api/audit-inbox" +
      (finding
        ? "?rollout_id=" + encodeURIComponent(finding)
        : run
        ? "?run_id=" + encodeURIComponent(run)
        : "")
  );
  return (
    <div className="space-y-5">
      <PageHeader title="Findings" docs="/product/audits">
        <Link href="/issues" className="btn-ghost">
          Production issues →
        </Link>
      </PageHeader>
      <nav className="flex gap-5 border-b border-line text-sm">
        <Link
          className={"pb-3 " + (tab !== "defences" ? "border-b-2 border-signal" : "text-fg-muted")}
          href="/findings"
        >
          Inbox
        </Link>
        <Link
          className={"pb-3 " + (tab === "defences" ? "border-b-2 border-signal" : "text-fg-muted")}
          href="/findings?tab=defences"
        >
          Defences
        </Link>
      </nav>
      <FindingsRefresh>
        {tab === "defences" ? (
          <>
            <Defences items={items} demo={false} finding={finding} />
            <ProductionScenarios monitor />
          </>
        ) : (
          <AuditFindingsInbox items={items} demo={false} run={run} />
        )}
      </FindingsRefresh>
    </div>
  );
}
