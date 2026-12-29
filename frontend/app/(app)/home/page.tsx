import { IncidentJourney } from "@/app/components/IncidentJourney";
import Link from "next/link";
import { getOps } from "@/app/lib/api";
import { PageHeader } from "@/app/components/PageHeader";
import { incidentDemo } from "@/app/lib/incidentDemo";
import { Inbox } from "./Inbox";

export const metadata = { title: "Home" };

export default async function Home({searchParams}: {searchParams: Promise<{demo?: string}>}) {
  const demo = (await searchParams).demo === "1";
  const metrics = demo ? {traces:2122, cost:42.18} : await getOps(7).then(({summary}) => ({
    traces: summary.traces, cost: summary.cost,
  })).catch(() => null);
  return <div className="space-y-5">
    <PageHeader title="Home" docs="/product/home" description={demo
      ? "Demo · Fictional data. Inbox changes reset when you leave."
      : "See what needs attention and choose where to start."}>
      <Link className="btn-ghost" href={demo ? "/home" : incidentDemo.home}>{demo ? "View workspace" : "Try demo"}</Link>
    </PageHeader>
    {demo && <IncidentJourney/>}
    <Inbox demo={demo} key={String(demo)} metrics={metrics}/>
  </div>;
}
