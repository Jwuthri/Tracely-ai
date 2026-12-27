import { AuditsManager, type AuditTab } from "@/app/components/AuditsManager";
import { getJson, getAgents, getAuditCatalog, getAudits } from "@/app/lib/api";
import type { AuditReport } from "@/app/components/AuditIntelligence";
import type { InboxItem } from "@/app/components/AuditFindingsInbox";
import type { ScheduleSummary } from "@/app/components/AuditAutomation";
import type { Audit } from "@/app/lib/audits";

type Preview = { audits: Audit[]; report: AuditReport; findings: InboxItem[]; schedules: ScheduleSummary[] };
type Params = { tab?: string; demo?: string; new?: string; run?: string };

export default async function AuditsPage({ searchParams }: { searchParams: Promise<Params> }) {
  const query = await searchParams;
  const composing = query.new === "1";
  const tab: AuditTab = composing || query.tab === "audits" ? "audits"
    : query.tab === "findings" || query.tab === "automation" ? query.tab : "overview";
  const [audits, catalog, agents, report] = await Promise.all([
    getAudits(), getAuditCatalog(), getAgents(),
    tab === "overview" && query.demo !== "1" ? getJson<AuditReport>("/api/audit-intelligence").catch(() => null) : null,
  ]);
  const empty = tab === "overview" && report?.runs.length === 0 && audits.every(a => !a.last_run && a.name.startsWith("Demo · "));
  const demo = !composing && (query.demo === "1" || (query.demo === undefined && empty));
  const preview = demo ? await getJson<Preview>("/api/audit-demo") : null;
  const findings = !demo && tab === "findings" ? await getJson<InboxItem[]>("/api/audit-inbox").catch(() => null) : null;
  const schedules = !demo && tab === "automation" ? await getJson<ScheduleSummary[]>("/api/audit-schedules").catch(() => null) : null;
  return <AuditsManager key={JSON.stringify([tab,demo,query.run])} tab={tab} demo={demo} composing={composing}
    initial={preview?.audits ?? audits} report={preview?.report ?? report} catalog={catalog} agents={agents}
    findings={preview?.findings ?? findings} schedules={preview?.schedules ?? schedules}
    run={demo && typeof query.run === "string" ? query.run : undefined} />;
}
