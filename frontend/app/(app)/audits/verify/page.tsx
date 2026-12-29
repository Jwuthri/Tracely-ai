import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { CandidateVerification } from "@/app/components/CandidateVerification";
import { incidentDemo } from "@/app/lib/incidentDemo";

export const metadata={title:"Candidate verification"};

export default async function VerifyPage({searchParams}:{searchParams:Promise<{demo?:string}>}) {
  const demo=(await searchParams).demo==="1";
  return <div className="space-y-5">
    <PageHeader title="Candidate verification" docs="/product/verify"
      description="Compare two refund policies against identical failures and legitimate requests. Release gates stay unchanged.">
      <Link className="btn-ghost" href={demo?"/audits/verify":incidentDemo.verify}>{demo?"View workspace":"Try demo"}</Link>
    </PageHeader>
    <CandidateVerification demo={demo} key={String(demo)}/>
  </div>;
}
