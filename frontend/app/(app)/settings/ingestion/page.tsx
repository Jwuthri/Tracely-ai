import { WatchLink } from "@/app/components/WatchLink";
import { getJson } from "@/app/lib/api";
import { IngestionPanel, type Snapshot } from "./IngestionPanel";

export const metadata = { title: "Ingestion health" };

export default async function IngestionPage() {
  const initial = await getJson<Snapshot>("/api/project/ingestion");
  return (
    <div className="space-y-6">
      <header className="reveal">
        <div className="flex flex-wrap items-center gap-x-3"><h1 className="font-display text-[24px] font-extrabold tracking-tight">Ingestion health</h1><WatchLink /></div>
        <p className="mt-1.5 text-[14px] text-fg-muted">
          See when traces reach this project and diagnose gaps in delivery.
        </p>
      </header>
      <IngestionPanel key={initial.project_id} initial={initial} />
    </div>
  );
}
