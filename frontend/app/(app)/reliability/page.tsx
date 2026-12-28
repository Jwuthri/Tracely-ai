import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { ReliabilityCenter } from "@/app/components/ReliabilityCenter";

export const metadata = { title: "Agent reliability" };

export default async function Reliability({searchParams}: {
  searchParams: Promise<{demo?:string; agent?:string; tab?:string}>;
}) {
  const {demo,agent,tab} = await searchParams;
  const example = demo==="1";
  return <div className="min-w-0 space-y-5">
    <PageHeader title="Agent reliability" docs="/product/reliability"
      description={example ? "Demo · Three fictional agents. No workspace changes or model calls." : "Review production behaviour, test coverage and release evidence for one agent."}>
      <Link className="btn-ghost" href={example ? "/reliability" : "/reliability?demo=1"}>
        {example ? "View workspace" : "Explore demo"}
      </Link>
    </PageHeader>
    <ReliabilityCenter key={JSON.stringify([example,agent,tab])} demo={example} agent={agent} workspace={tab??"overview"}/>
  </div>;
}
