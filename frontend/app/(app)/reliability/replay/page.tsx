import { getTrace } from "@/app/lib/api";
import { capture, demoTimeline } from "@/app/lib/productionReplay";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { PageHeader } from "@/app/components/PageHeader";
import { ProductionReplay } from "@/app/components/ProductionReplay";

export default async function ReplayPage({searchParams}:{searchParams:Promise<{demo?:string;trace?:string}>}) {
  const {demo,trace}=await searchParams;
  const sample=demo==="1";
  const id=!sample && typeof trace==="string" && /^[a-zA-Z0-9_-]{1,128}$/.test(trace)?trace:"";
  const events=sample?demoTimeline:id?capture((await getTrace(id)).spans):[];
  return <div className="space-y-5">
    <PageHeader title="Production time travel" docs="/product/traces#branch-from-a-production-trace"
      description="Compare simulated decisions in recorded order. No live tools, writes or model calls.">
      <a className="btn-ghost" href={sample?incidentDemo.investigate:id?"/traces/"+id:"/traces"}>
        ← {sample?"Investigation":id?"Source trace":"Traces"}</a>
      {sample?<a className="btn-primary" href={incidentDemo.benchmark}>Benchmark judges →</a>:
        <a className="btn-primary" href={incidentDemo.replay}>Explore demo</a>}
    </PageHeader>
    {!events.length || events.length>100 ? <p className="card p-5" role="status">
      Choose a trace with 1–100 tool or model calls from <a href="/traces" className="text-signal">Traces</a>.
    </p>:<ProductionReplay key={sample?"demo":"live-"+id} events={events} demo={sample}/>}
  </div>;
}
