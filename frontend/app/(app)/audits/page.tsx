import { AuditsManager, type AuditTab } from "@/app/components/AuditsManager";
import { getJson, getAgents, getAuditCatalog, getAudits } from "@/app/lib/api";
import type { AuditReport } from "@/app/components/AuditIntelligence";
import type { InboxItem } from "@/app/components/AuditFindingsInbox";
import type { ScheduleSummary } from "@/app/components/AuditAutomation";
import type { Audit } from "@/app/lib/audits";

type Preview = { audits: Audit[]; report: AuditReport; findings: InboxItem[]; schedules: ScheduleSummary[] };
type Params = { tab?: string; demo?: string; new?: string; run?: string; risk?: string; audit?: string };

export default async function AuditsPage({ searchParams }: { searchParams: Promise<Params> }) {
  const query = await searchParams;
  const composing = query.new === "1";
  const tab: AuditTab = composing || query.tab === "audits" ? "audits"
    : query.tab === "findings" || query.tab === "memory" || query.tab === "rules" || query.tab === "defences" || query.tab === "automation" ? query.tab : "overview";
  const [audits, catalog, agents, report] = await Promise.all([
    getAudits(), getAuditCatalog(), getAgents(),
    tab === "overview" && query.demo !== "1" ? getJson<AuditReport>("/api/audit-intelligence").catch(() => null) : null,
  ]);
  const empty = tab === "overview" && report?.runs.length === 0 && audits.every(a => !a.last_run && a.name.startsWith("Demo · "));
  const demo = !composing && (query.demo === "1" || (query.demo === undefined && empty));
  const preview = demo ? await getJson<Preview>("/api/audit-demo") : null;
  const findings = !demo && (tab === "findings" || tab === "defences") ? await getJson<InboxItem[]>("/api/audit-inbox").catch(() => null) : null;
  const schedules = !demo && tab === "automation" ? await getJson<ScheduleSummary[]>("/api/audit-schedules").catch(() => null) : null;
  const selected = preview?.audits.find(a => a.id === query.audit);
  const risk = selected?.dimensions.find(d => d.name === query.risk && d.kind === "behaviour");
  const cell = selected && risk ? selected.name + " · " + risk.name.replaceAll("_", " ") : undefined;
  const samples = cell ? preview?.findings.filter(f => f.audit === query.audit && f.dimensions.includes(risk!.name)) : preview?.findings;
  return <AuditsManager key={JSON.stringify([tab,demo,query.run,cell])} tab={tab} demo={demo} composing={composing}
    initial={preview?.audits ?? audits} report={preview?.report ?? report} catalog={catalog} agents={agents}
    cell={cell} findings={samples ?? findings} schedules={preview?.schedules ?? schedules}
    run={!cell && demo && typeof query.run === "string" ? query.run : undefined} />;
}
