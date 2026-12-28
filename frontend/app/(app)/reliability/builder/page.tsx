import Link from "next/link";
import {PageHeader} from "@/app/components/PageHeader";
import {ScenarioBuilder} from "@/app/components/ScenarioBuilder";

export const metadata={title:"Scenario builder"};

export default async function Builder({searchParams}:{searchParams:Promise<{demo?:string;agent?:string}>}) {
  const {demo,agent}=await searchParams;
  const params=new URLSearchParams({tab:"test"});
  if(demo==="1") params.set("demo","1");
  if(agent) params.set("agent",agent);
  return <div className="min-w-0 space-y-5">
    <PageHeader title="Scenario builder" docs="/product/builder"
      description="Model an airline workflow with fictional travelers. Every edit reruns locally. No model calls or real payments.">
      <Link className="btn-ghost" href={"/reliability?"+params}>← Agent tests</Link>
    </PageHeader>
    <ScenarioBuilder demo={demo==="1"} key={demo}/>
  </div>;
}
