import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { GuidePicker } from "./GuidePicker";
import { incidentDemo } from "@/app/lib/incidentDemo";

export const metadata = { title: "Guided workflows" };

export default async function GuidePage({searchParams}: {searchParams: Promise<{demo?: string}>}) {
  const demo = (await searchParams).demo === "1";
  return <div className="space-y-5">
    <PageHeader title="Guided workflows" docs="/product/guide"
      description={demo ? "Demo · Follow "+incidentDemo.agent+" through "+incidentDemo.id+", a fictional duplicate refund. No workspace changes."
        : "Choose a task for step-by-step help on your own screens. Guides never start runs or approve changes."}>
      <Link href={demo ? "/guide" : incidentDemo.guide} className="btn-ghost">
        {demo ? "View workspace" : "Try "+incidentDemo.id+" demo"}
      </Link>
    </PageHeader>
    <GuidePicker demo={demo}/>
  </div>;
}
