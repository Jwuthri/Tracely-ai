import Link from "next/link";
import {PageHeader} from "@/app/components/PageHeader";
import {Counterfactuals} from "@/app/components/Counterfactuals";

export default async function CausesPage({searchParams}:{searchParams:Promise<{demo?:string;agent?:string}>}){
  const {demo,agent}=await searchParams;
  const example=demo==="1";
  const params=new URLSearchParams({tab:"investigate"});
  if(agent)params.set("agent",agent);
  if(example)params.set("demo","1");
  return <div className="min-w-0 space-y-5">
    <PageHeader title="Counterfactual analysis" docs="/product/causes"
      description="Change one variable at a time. Check whether the original failure repeats and whether the order can be refunded safely.">
      <Link className="btn-ghost" href={"/reliability?"+params}>← Investigate</Link>
      <Link className="btn-primary" href={"/reliability/causes?demo="+Number(!example)+(agent?"&agent="+encodeURIComponent(agent):"")}>{example?"View workspace":"Explore demo"}</Link>
    </PageHeader>
    <Counterfactuals demo={example} key={String(example)}/>
  </div>;
}
