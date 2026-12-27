import { NearMisses } from "@/app/components/NearMisses";
import { PageHeader } from "@/app/components/PageHeader";

export const metadata = { title: "Near misses" };

export default function Page() {
  return <div className="min-w-0 space-y-5">
    <PageHeader title="Near misses" docs="/product/near-misses"
      description="See how small changes affect a passing trace. Review simulated differences before adding a regression.">
      <a className="btn-primary" href="/traces?grade=PASS">Choose a passing trace →</a>
    </PageHeader>
    <NearMisses />
  </div>;
}
