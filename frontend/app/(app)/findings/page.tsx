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
      <PageHeader title="Audit findings" docs={investigating ? "/product/incidents" : "/product/audits"}>
        {investigating && <Link className="btn-primary" href={"/findings?tab=investigate&autopilot="+(autopilot==="1"?"1":"0")+"&demo="+(demo==="1"?"0":"1")}>
          {demo==="1"?"View workspace":"Explore demo"}
        </Link>}
        <Link href="/issues" className="btn-ghost">
          Production issues →
        </Link>
      </PageHeader>
      <nav className="flex gap-5 border-b border-line text-sm">
        <Link
          className={"pb-3 " + (!investigating && tab !== "defences" ? "border-b-2 border-signal" : "text-fg-muted")}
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
        <Link className={"pb-3 " + (investigating ? "border-b-2 border-signal" : "text-fg-muted")}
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
