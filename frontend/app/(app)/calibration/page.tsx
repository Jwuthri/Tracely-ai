import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { CalibrationView } from "@/app/components/CalibrationView";
import { PetriCalibration } from "@/app/components/PetriCalibration";

export const metadata = { title: "Judge calibration · Tracely" };

export default async function CalibrationPage({searchParams}: {searchParams: Promise<{view?:string}>}) {
  const petri = (await searchParams).view === "petri";
  return (
    <div className="space-y-6">
      <PageHeader title="Judge calibration" docs="/product/calibration"
        description="Grade a sample of runs, then compare your verdicts with the judge’s to find missed failures and false alarms." />
      <nav aria-label="Calibration source" className="flex gap-6 border-b border-line text-sm">
        {["Evaluators", "Petri audits"].map((label, i) =>
          <Link key={label} href={i ? "/calibration?view=petri" : "/calibration"}
            aria-current={petri === !!i ? "page" : undefined}
            className={`-mb-px border-b-2 pb-3 ${petri === !!i ? "border-signal text-fg" : "border-transparent text-fg-muted hover:text-fg"}`}>{label}</Link>)}
      </nav>
      {petri ? <PetriCalibration /> : <CalibrationView />}
    </div>
  );
}
