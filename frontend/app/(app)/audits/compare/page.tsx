import { getAudits } from "@/app/lib/api";
import { AuditComparison } from "@/app/components/AuditComparison";

export default async function Compare({ searchParams }: { searchParams: Promise<{ runs?: string }> }) {
  const { runs } = await searchParams;
  const ids = typeof runs === "string" ? runs.split(",").filter(id => /^[a-f0-9-]{36}$/i.test(id)) : [];
  const audits = (await getAudits()).map(({id,name}) => ({ id, name }));
  return <AuditComparison audits={audits} ids={[...new Set(ids)].slice(0, 18)} />;
}
