import Link from "next/link";
import {notFound} from "next/navigation";
import {PageHeader} from "@/app/components/PageHeader";
import {PetriStudy} from "@/app/components/PetriStudy";

export default async function StudyPage({params,searchParams}:{
  params: Promise<{study:string}>;
  searchParams: Promise<{agent?:string;demo?:string}>;
}) {
  const {study}=await params;
  if(study!=="chaos" && study!=="metamorphic") notFound();
  const {agent,demo}=await searchParams;
  const back=new URLSearchParams({tab:"test"});
  if(agent) back.set("agent",agent);
  if(demo==="1") back.set("demo","1");
  return <div className="min-w-0 space-y-5">
    <PageHeader title={study==="chaos"?"Chaos engineering":"Metamorphic testing"} docs={"/product/"+study}
      description={study==="chaos"?"Compare how two policies handle the same 100 simulated payments.":"Compare 20 refund requests against 200 variations. Check consistency and approval rules separately."}>
      <Link className="btn-ghost" href={"/reliability?"+back}>← Agent tests</Link>
    </PageHeader>
    <PetriStudy key={JSON.stringify([study,agent,demo])} kind={study} agent={demo==="1"?undefined:agent}/>
  </div>;
}
