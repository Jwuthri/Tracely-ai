import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { PetriPlayground } from "@/app/components/PetriPlayground";
import { getAgents } from "@/app/lib/api";
import { incidentDemo } from "@/app/lib/incidentDemo";

export const metadata = {title:"Petri Playground"};

export default async function Playground({searchParams}:{
  searchParams:Promise<{demo?:string; agent?:string}>;
}) {
  const {demo,agent}=await searchParams;
  const preview=demo==="1";
  const agents=preview?[incidentDemo.agent]:(await getAgents()).map(a=>a.slug);
  return <div className="space-y-5">
    <PageHeader title="Petri Playground" docs="/product/playground"
      description="Describe a failure, play it back, then test a safeguard on fictional data.">
      <Link href={preview?"/audits/playground":incidentDemo.playground} className="btn-ghost">
        {preview?"View workspace":"Try "+incidentDemo.id+" demo"}
      </Link>
    </PageHeader>
    <PetriPlayground key={JSON.stringify([preview,agent,agents])} demo={preview} agents={agents}
      initialAgent={agents.find(a=>a===agent)??agents[0]??""}/>
  </div>;
}
