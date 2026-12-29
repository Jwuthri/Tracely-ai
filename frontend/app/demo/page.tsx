import { WatchLink } from "@/app/components/WatchLink";
import { IconArrowLeft } from "@/app/components/icons";
import { Badge } from "@/app/components/ui";
import { requireSession } from "@/app/lib/auth";
import { SampleWorkspace } from "./SampleWorkspace";

export const metadata = { title: "Sample workspace", robots: { index: false, follow: false } };

// Deliberately outside (app): no project switch, live search, assistant, data or actions.
// Leave via a plain link so Next does not prefetch the real workspace during the demo.
export default async function DemoPage() {
  await requireSession();
  return (
    <main className="workspace-shell mx-auto max-w-[1320px] px-4 py-5 sm:px-8 sm:py-8">
      <header className="mb-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="font-display text-2xl font-bold tracking-tight sm:text-[28px]">Sample workspace</h1><WatchLink />
            <Badge variant="signal">Read only</Badge>
          </div>
          <a href="/setup" className="btn-ghost min-h-11">
            <IconArrowLeft aria-hidden className="h-4 w-4" /> Exit demo
          </a>
        </div>
        <p className="mt-2 text-sm text-fg-muted">
          Explore Northstar’s support conversations. These examples stay separate from your data and setup progress.
        </p>
      </header>
      <SampleWorkspace />
    </main>
  );
}
