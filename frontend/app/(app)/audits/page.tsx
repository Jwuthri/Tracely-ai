import { AuditsManager } from "@/app/components/AuditsManager";
import { getAgents, getAuditCatalog, getAudits } from "@/app/lib/api";

export default async function AuditsPage() {
  const [audits, catalog, agents] = await Promise.all([getAudits(), getAuditCatalog(), getAgents()]);

  return <AuditsManager initial={audits} catalog={catalog} agents={agents} />;
}
