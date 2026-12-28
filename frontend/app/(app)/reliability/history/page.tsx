import Link from "next/link";
import {PageHeader} from "@/app/components/PageHeader";
import {StudyHistory} from "@/app/components/StudyHistory";

export default async function HistoryPage({searchParams}:{searchParams:Promise<{agent?:string;demo?:string;source?:string}>}){
  const {agent="",demo,source}=await searchParams;
  const sample=demo==="1";
  const query=new URLSearchParams({agent,tab:"overview"});
  if(sample)query.set("demo","1");
  return <div className="min-w-0 space-y-5">
    <PageHeader title="Continuous testing" docs="/product/study-history"
      description={sample?"Demo · 30 days of simulated measurements. Changes stay on this page.":"Review agent versions, save SDK evidence and schedule Petri studies. Owners and admins only."}>
      <Link className="btn-ghost" href={"/reliability?"+query}>Agent overview</Link>
      <Link className="btn-primary" href={sample?"/reliability/history":"/reliability/history?demo=1"}>{sample?"View workspace":"Explore demo"}</Link>
    </PageHeader>
    <StudyHistory key={JSON.stringify([sample,agent])} demo={sample} agent={agent} source={source}/>
  </div>;
}
