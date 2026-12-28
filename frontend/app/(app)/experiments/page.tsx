import Link from "next/link";
import { ExperimentList, type Experiment } from "@/app/components/ExperimentTools";
import { PageHeader } from "@/app/components/PageHeader";
import { getJson } from "@/app/lib/api";

export default async function ExperimentsPage() {
  const runs = await getJson<Experiment[]>("/api/experiments");
  return (
    <div className="space-y-5">
      <PageHeader
        title="Experiments"
        docs="/experiments"
        description="Follow Python evaluations, audits and CI gates as they run."
      >
        <div className="flex flex-wrap gap-2">
          <Link href="/experiments/shadow" className="btn-ghost">Shadow</Link>
          <Link href="/datasets" className="btn-ghost">Datasets</Link>
          <Link href="/audits?tab=audits" className="btn-ghost">
            Saved audits
          </Link>
          <Link className="btn-primary" href="/audits?tab=audits&new=1">
            + New audit
          </Link>
        </div>
      </PageHeader>
      <ExperimentList runs={runs} />
    </div>
  );
}
