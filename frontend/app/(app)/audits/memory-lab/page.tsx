import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { MemoryLab } from "@/app/components/MemoryLab";

export default async function MemoryLabPage({searchParams}:{searchParams: Promise<{demo?:string}>}) {
  const demo=(await searchParams).demo==="1";
  return <div className="space-y-5">
    <PageHeader title="Memory lab" docs="/product/memory-lab">
      <Link className="btn-ghost" href={"/audits?tab=memory"+(demo?"&demo=1":"")}>Memory tests</Link>
      <Link className="btn-primary" href={"/audits/memory-lab"+(demo?"":"?demo=1")}>{demo?"View workspace":"Explore demo"}</Link>
    </PageHeader>
    <MemoryLab key={String(demo)} demo={demo}/>
  </div>;
}
