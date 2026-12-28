import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { ConcurrentAgents } from "@/app/components/ConcurrentAgents";

export default async function ConcurrencyPage({searchParams}:{searchParams:Promise<{demo?:string}>}){
  const demo=(await searchParams).demo==="1";
  return <div className="space-y-5">
    <PageHeader title="Concurrent agents" docs="/product/concurrency"
      description="Stress test shared records with simulated agents. Runs locally with fictional data and no external calls.">
      <Link className="btn-ghost" href={"/assurance?tab=world&demo="+Number(demo)}>World simulator</Link>
      <Link className="btn-primary" href={"/assurance/concurrency?demo="+Number(!demo)}>{demo?"Custom study":"Explore demo"}</Link>
    </PageHeader>
    <ConcurrentAgents demo={demo} key={String(demo)}/>
  </div>;
}
