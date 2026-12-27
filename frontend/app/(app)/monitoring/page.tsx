import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { ProductionScenarios } from "@/app/components/ProductionScenarios";
import { ReleaseComparison } from "@/app/components/ReleaseComparison";

export default function MonitoringPage() {
  return (
    <div className="space-y-5">
      <PageHeader
        title="Monitoring"
        docs="/product"
        description="Review production signals and decide what needs attention."
      />
      <div className="grid gap-3 sm:grid-cols-2">
        {[
          ["Incidents", "Review open alerts and recent failures.", "/incidents"],
          ["CI gates", "Check release verdicts and regression evidence.", "/gates"],
          ["Alerts", "Configure checks and notifications.", "/settings/alerts"],
          ["Scheduled audits", "Retest on a schedule or after deployment.", "/audits?tab=automation"],
          ["Trends", "Track cost and performance over time.", "/trends"],
          ["Assurance", "Inspect coverage, policies and release readiness.", "/assurance"],
        ].map(([title, body, href]) => (
          <Link href={href} className="card p-4 hover:border-signal" key={href}>
            <h2 className="font-semibold">
              {title} <span className="text-signal">→</span>
            </h2>
            <p className="mt-1 text-sm text-fg-muted">{body}</p>
          </Link>
        ))}
      </div>
      <ProductionScenarios monitor />
      <ReleaseComparison />
    </div>
  );
}
