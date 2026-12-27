import { notFound } from "next/navigation";
import { AuditDetail } from "@/app/components/AuditDetail";
import { PageHeader } from "@/app/components/PageHeader";
import { getAudit, getAuditCatalog } from "@/app/lib/api";

export default async function AuditPage({ params }: { params: Promise<{ auditId: string }> }) {
  const { auditId } = await params;
  const [audit, catalog] = await Promise.all([getAudit(auditId), getAuditCatalog()]);
  if (!audit) notFound();

  return (
    <div className="space-y-6">
      <PageHeader title={audit.name} docs="/product/audits" description={audit.behavior} />
      <AuditDetail audit={audit} catalog={catalog} />
    </div>
  );
}
