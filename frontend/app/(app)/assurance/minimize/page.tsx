import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { FailureMinimizer } from "@/app/components/FailureMinimizer";

export default async function MinimizePage({searchParams}:{searchParams:Promise<{demo?:string;recording?:string}>}) {
  const params = await searchParams;
  const demo = params.demo === "1";
  return <div className="space-y-5">
    <PageHeader title="Failure minimization" docs="/product/minimize"
      description="Find the shortest path to the same blocked action. Replay uses fixed decisions and makes no model calls.">
      <Link className="btn-ghost" href={"/assurance?tab=world&demo="+Number(demo)}>World simulator</Link>
      <Link className="btn-primary" href={"/assurance/minimize?demo="+Number(!demo)}>{demo?"Use a recording":"Explore demo"}</Link>
    </PageHeader>
    <FailureMinimizer demo={demo} recording={params.recording} key={String(demo)+params.recording}/>
  </div>;
}
