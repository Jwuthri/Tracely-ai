import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { AgentTwin } from "@/app/components/AgentTwin";

export default async function TwinsPage({searchParams}:{searchParams:Promise<{agent?:string;demo?:string}>}){
  const {agent="",demo}=await searchParams;
  const sample=demo==="1";
  const query=new URLSearchParams({agent,tab:"release"});
  if(sample)query.set("demo","1");
  return <div className="min-w-0 space-y-5">
    <PageHeader title="Agent digital twin" docs="/product/twins"
      description="Replay matched fictional workflows against three configurations. No external tools or model calls.">
      <Link className="btn-ghost" href={"/reliability?"+query}>Release review</Link>
      {!sample&&<Link className="btn-primary" href="/reliability/twins?demo=1">Explore demo</Link>}
    </PageHeader>
    <AgentTwin key={JSON.stringify([agent,sample])} demo={sample} agent={agent}/>
  </div>;
}
