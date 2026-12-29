import { WorkflowCoverage } from "@/app/components/WorkflowCoverage";
import { MutationTesting } from "@/app/components/MutationTesting";
import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { PolicyStudio } from "@/app/components/PolicyStudio";
import { WorldSimulator } from "@/app/components/WorldSimulator";
import { IntelligentAdaptive } from "@/app/components/IntelligentAdaptive";
import { ReliabilityCenter } from "@/app/components/ReliabilityCenter";

export const metadata = { title: "Assurance" };
const tabs = [
  { id: "reliability", name: "Command center", docs: "assurance", Content: ReliabilityCenter },
  { id: "coverage", name: "Coverage", docs: "workflow-coverage", Content: WorkflowCoverage },
  { id: "quality", name: "Test quality", docs: "mutations", Content: MutationTesting },
  { id: "adaptive", name: "Adaptive testing", docs: "intelligent-adaptive", Content: IntelligentAdaptive },
  { id: "world", name: "World simulator", docs: "world", Content: WorldSimulator },
  { id: "policy", name: "Policy studio", docs: "policy-studio", Content: PolicyStudio },
];

export default async function Assurance({searchParams}: {searchParams: Promise<{tab?: string; demo?: string; studio?: string; recordings?: string; recording?: string}>}) {
  const params = await searchParams;
  const selected = tabs.find(t => t.id === params.tab) ?? tabs[0];
  const demo = params.demo === "1";
  const studio = selected.id === "world" && params.studio === "1";
  const recordings = selected.id === "world" && !studio && params.recordings === "1";
  const recording = recordings && !demo && typeof params.recording==="string" ? params.recording : "";
  const url = (id: string, preview = demo) => "/assurance?tab=" + id + "&demo=" + Number(preview) + (id === "world" && studio ? "&studio=1" : id === "world" && recordings ? "&recordings=1" : "");
  return <div className="min-w-0 space-y-5">
    <PageHeader title="Assurance" description="Check which workflows your tests cover and simulate failures before release." docs={"/product/" + (recordings ? "recordings" : studio ? "custom-world" : selected.docs)}>
      <Link className="btn-ghost" href={"/audits?demo=" + Number(demo)}>Audits</Link>
      <Link className="btn-primary" href={url(selected.id, !demo)}>{demo ? "View workspace" : "Explore demo"}</Link>
    </PageHeader>
    <nav aria-label="Assurance tools" className="workspace-tabs">
      {tabs.map(t => <Link key={t.id} href={url(t.id)} aria-current={selected === t ? "page" : undefined}>{t.name}</Link>)}
    </nav>
    {demo && <aside className="rounded-xl border border-signal/25 bg-signal/5 px-4 py-3 text-[13px]">
      <strong className="mr-2 text-signal">Demo</strong>Fictional data. Changes stay here and reset when you leave. No model calls or charges.
    </aside>}
    {selected.id === "world" && <div className="flex flex-wrap gap-2">
      <Link className="btn-ghost" href={"/assurance/concurrency?demo="+Number(demo)}>Concurrent agents</Link>
      <Link className="btn-ghost" href={"/assurance/minimize?demo="+Number(demo)}>Minimize a failure</Link>
    </div>}
    {recordings ? <WorldSimulator key={"recordings"+Number(demo)+recording} recordings recording={recording} demo={demo}/> :
     studio ? <WorldSimulator key={"studio"+Number(demo)} studio demo={demo}/> :
      <selected.Content key={selected.id + Number(demo)} demo={demo} />}
  </div>;
}
