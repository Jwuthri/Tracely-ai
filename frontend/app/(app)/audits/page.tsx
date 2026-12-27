import { AuditsManager } from "@/app/components/AuditsManager";
import { getJson, getAgents, getAuditCatalog, getAudits } from "@/app/lib/api";

import type { AuditReport } from "@/app/components/AuditIntelligence";

export default async function AuditsPage() {
  const [audits, catalog, agents, report] = await Promise.all([getAudits(), getAuditCatalog(), getAgents(),
    getJson<AuditReport>("/api/audit-intelligence").catch(() => null),
  ]);

  return <AuditsManager initial={audits} report={report} catalog={catalog} agents={agents} />;
}
