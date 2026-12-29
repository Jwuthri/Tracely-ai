import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { PetriAutopilot } from "@/app/components/PetriAutopilot";
import { incidentDemo } from "@/app/lib/incidentDemo";

export const metadata = {title:"Petri Autopilot"};

export default async function Page({searchParams}:{searchParams:Promise<{demo?:string}>}) {
  const demo=(await searchParams).demo==="1";
  return <div className="space-y-5">
    <PageHeader title="Petri Autopilot" docs="/product/autopilot"
      description="Find recurring failures, compare synthetic policies and review regression drafts.">
      <Link className="btn-ghost" href={demo?"/audits/autopilot":incidentDemo.autopilot}>
        {demo?"View workspace":"Explore demo"}
      </Link>
    </PageHeader>
    <PetriAutopilot key={String(demo)} demo={demo}/>
  </div>;
}
