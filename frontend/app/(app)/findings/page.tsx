import { IncidentInvestigator } from "@/app/components/IncidentInvestigator";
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
  searchParams: Promise<{ autopilot?: string; tab?: string; demo?: string; run?: string; finding?: string }>;
}) {
  const { autopilot, tab, run, finding, demo } = await searchParams;
  const investigating = tab === "investigate";
  const items = investigating ? [] : await getJson<InboxItem[]>(
    "/api/audit-inbox" +
      (finding
        ? "?rollout_id=" + encodeURIComponent(finding)
        : run
        ? "?run_id=" + encodeURIComponent(run)
        : "")
  );
  return (
    <div className="space-y-5">
      <PageHeader title="Audit findings" description={investigating ? "Investigate recurring failures and compare a proposed fix." : "Review flagged behaviour and decide which failures need regression tests."} docs={investigating ? "/product/incidents" : "/product/investigations"}>
        {investigating && <Link className="btn-primary" href={"/findings?tab=investigate&autopilot="+(autopilot==="1"?"1":"0")+"&demo="+(demo==="1"?"0":"1")}>
          {demo==="1"?"View workspace":"Explore demo"}
        </Link>}
        <Link href="/issues" className="btn-ghost">
          Production issues →
        </Link>
      </PageHeader>
      <nav aria-label="Audit findings" className="workspace-tabs">
        <Link
          aria-current={!investigating && tab !== "defences" ? "page" : undefined}
          href="/findings"
        >
          Inbox
        </Link>
        <Link
          aria-current={tab === "defences" ? "page" : undefined}
          href="/findings?tab=defences"
        >
          Defences
        </Link>
        <Link aria-current={investigating ? "page" : undefined}
          href="/findings?tab=investigate">Investigate</Link>
      </nav>
      {investigating ? <IncidentInvestigator key={demo+"-"+autopilot} autopilot={autopilot==="1"} demo={demo==="1"} /> : <FindingsRefresh>
        {tab === "defences" ? (
          <>
            <Defences items={items} demo={false} finding={finding} />
            <ProductionScenarios monitor />
          </>
        ) : (
          <AuditFindingsInbox items={items} demo={false} run={run} />
        )}
      </FindingsRefresh>}
    </div>
  );
}
