import { WatchLink } from "@/app/components/WatchLink";
import Link from "next/link";
import { AlertsList } from "@/app/components/alerts/AlertsList";
import { DocLink } from "@/app/components/DocLink";
import { getMonitors } from "@/app/lib/api";

export const metadata = { title: "Alerts · Tracely" };

export default async function AlertsPage() {
  const monitors = await getMonitors();
  return (
    <div className="space-y-6">
      <header className="reveal">
        <div className="flex items-center gap-3">
          <h1 className="font-display text-[26px] font-extrabold tracking-tight">Alerts</h1>
          <DocLink path="/product/alerts" /><WatchLink />
        </div>
        <p className="mt-1.5 text-sm text-fg-muted">
          Choose when an incident opens and what happens next.{" "}
          <Link href="/incidents" className="text-signal hover:underline">View incident inbox →</Link>
        </p>
      </header>

      <AlertsList initial={monitors} />
    </div>
  );
}
