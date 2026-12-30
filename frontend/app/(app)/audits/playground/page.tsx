import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { PetriPlayground } from "@/app/components/PetriPlayground";
import { PetriTest } from "@/app/components/PetriTest";
import { getAgents } from "@/app/lib/api";
import { incidentDemo } from "@/app/lib/incidentDemo";

export const metadata = {title:"Petri Playground"};

export default async function Playground({searchParams}:{
  searchParams:Promise<{demo?:string; agent?:string}>;
}) {
  const {demo,agent}=await searchParams;
  const preview=demo==="1";
  const agents=preview?[]:(await getAgents()).map(a=>a.slug);
  return <div className="space-y-5">
    <PageHeader title="Petri Playground" docs="/product/playground"
      description={preview?"Play back a duplicate refund, then turn on the safeguard."
        :"Say what your agent should never do. Petri plays a user and tries to make it happen."}>
      <Link href={preview?"/audits/playground":incidentDemo.playground} className="btn-ghost">
        {preview?"View workspace":"Try "+incidentDemo.id+" demo"}
      </Link>
    </PageHeader>
    {preview?<PetriPlayground/>:
      <PetriTest key={JSON.stringify([agent,agents])} agents={agents} initialAgent={agents.find(a=>a===agent)??agents[0]??""}/>}
  </div>;
}
