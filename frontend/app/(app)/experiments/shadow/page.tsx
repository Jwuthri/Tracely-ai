import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { Shadow } from "@/app/components/Shadow";

export default async function ShadowPage({searchParams}:{searchParams: Promise<{demo?:string}>}) {
  const demo=(await searchParams).demo==="1";
  return <div className="space-y-5">
    <PageHeader title="Shadow testing" docs="/product/shadow">
      <Link className="btn-ghost" href="/experiments">Experiments</Link>
      <Link className="btn-primary" href={"/experiments/shadow?demo="+Number(!demo)}>{demo?"View workspace":"Explore demo"}</Link>
    </PageHeader>
    <Shadow key={String(demo)} demo={demo}/>
  </div>;
}
