import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { CalibrationView } from "@/app/components/CalibrationView";
import { PetriCalibration } from "@/app/components/PetriCalibration";
import { JudgeBenchmark } from "@/app/components/JudgeBenchmark";
import { JudgeMonitor } from "@/app/components/JudgeMonitor";
import { JudgeReliability } from "@/app/components/JudgeReliability";

export const metadata = { title: "Judge calibration · Tracely" };
const tabs = [
  ["evaluators", "Evaluators", "/calibration"],
  ["petri", "Petri audits", "/calibration?view=petri"],
  ["monitor", "Judge monitoring", "/calibration?view=monitor"],
  ["benchmark", "Benchmark lab", "/calibration?view=benchmark"],
  ["consensus", "Reliability", "/calibration?view=consensus"],
];

export default async function CalibrationPage({
  searchParams,
}: {
  searchParams: Promise<{ view?: string; demo?: string }>;
}) {
  const query = await searchParams;
  const active =
    tabs.find(([view]) => query.view === view)?.[0] ?? "evaluators";
  const demo = query.demo === "1";
  const monitor = active === "monitor";
  const benchmark = active === "benchmark";
  const hasDemo = monitor || benchmark || active === "consensus";
  return (
    <div className="space-y-6">
      <PageHeader
        title="Judge calibration"
        docs={hasDemo ? "/product/consensus" : "/product/calibration"}
        description="Grade a sample of runs, then compare your verdicts with the judge’s to find missed failures and false alarms."
      >
        <Link
          className="btn-ghost"
          href={
            "/calibration?view=" +
            (hasDemo ? active : "consensus") +
            "&demo=" +
            (hasDemo && demo ? "0" : "1")
          }
        >
          {hasDemo && demo
            ? "View workspace"
            : benchmark
              ? "Try benchmark demo"
              : monitor
                ? "Try monitoring demo"
                : "Try reliability demo"}
        </Link>
      </PageHeader>
      <nav
        aria-label="Calibration source"
        className="flex flex-wrap gap-x-6 gap-y-2 border-b border-line text-sm"
      >
        {tabs.map(([view, label, url]) => (
          <Link
            key={view}
            href={
              url +
              (demo &&
              (view === "benchmark" ||
                view === "monitor" ||
                view === "consensus")
                ? "&demo=1"
                : "")
            }
            aria-current={active === view ? "page" : undefined}
            className={`-mb-px border-b-2 pb-3 font-medium transition-colors ${active === view ? "border-signal text-fg" : "border-transparent text-fg-muted hover:text-fg"}`}
          >
            {label}
          </Link>
        ))}
      </nav>
      {benchmark ? (
        <JudgeBenchmark key={String(demo)} demo={demo} />
      ) : monitor ? (
        <JudgeMonitor key={String(demo)} demo={demo} />
      ) : active === "consensus" ? (
        <JudgeReliability key={String(demo)} demo={demo} />
      ) : active === "petri" ? (
        <PetriCalibration />
      ) : (
        <CalibrationView />
      )}
    </div>
  );
}
