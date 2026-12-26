import { PageHeader } from "@/app/components/PageHeader";
import { CalibrationView } from "@/app/components/CalibrationView";

export const metadata = { title: "Judge calibration · Tracely" };

export default function CalibrationPage() {
  return (
    <div className="space-y-6">
      <PageHeader title="Judge calibration" docs="/product/calibration"
        description="Grade a sample of runs, then compare your verdicts with the judge’s to find missed failures and false alarms." />
      <CalibrationView />
    </div>
  );
}
