import { PageHeader } from "@/app/components/PageHeader";
import { EvaluatorsManager } from "@/app/components/EvaluatorsManager";

export const metadata = { title: "Evaluators · Tracely" };

/** Every evaluator in one place. They are still the columns of the traces table — this is the
 *  same editor, reachable without first finding the "Add Column" button on a grid. */
export default function EvaluatorsPage() {
  return (
    <div className="space-y-6">
      <PageHeader title="Evaluators" docs="/product/evaluators"
        description="Grade runs with rules or model judges. Each evaluator adds a score column to Traces." />
      <EvaluatorsManager />
    </div>
  );
}
