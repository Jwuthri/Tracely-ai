"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { PageHeader } from "@/app/components/PageHeader";
import { IconCheck } from "@/app/components/icons";
import { Badge } from "@/app/components/ui";
import { chapters, stops, useTour } from "@/app/lib/tour";

export function FeatureGuide({ user }: { user?: string | null }) {
  const tour = useTour(user);
  const router = useRouter();
  const upNext = stops.find((s) => !tour.seen.includes(s.id));

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeader title="Product tour" docs="/product"
        description="Every feature, what it is for and one thing to try. The tour opens each screen and explains it there. Take it from the start or pick a feature below.">
        <div className="flex flex-wrap items-center gap-2">
          {upNext && (
            <Link href={upNext.href} onClick={() => tour.open(upNext.id)} className="btn-primary">
              {tour.seen.length ? `Continue: ${upNext.title}` : "Start the tour"} →
            </Link>
          )}
          {!!tour.seen.length && (
            <button onClick={() => { tour.restart(); router.push(stops[0].href); }} className={upNext ? "btn-ghost" : "btn-primary"}>
              Restart tour
            </button>
          )}
        </div>
      </PageHeader>

      <p role="status" className="text-sm text-fg-muted">
        {upNext ? `${tour.seen.length} of ${stops.length} features seen.` : `You’ve seen all ${stops.length} features.`}{" "}
        Screens marked <Badge variant="info">Sample data</Badge> work without an agent. The others show your workspace.
        If it is empty, <Link href="/demo" className="text-signal hover:underline">open the sample conversations</Link> or{" "}
        <Link href="/settings/data" className="text-signal hover:underline">add sample data</Link>.
      </p>

      {chapters.map((chapter) => {
        const seen = chapter.stops.filter((s) => tour.seen.includes(s.id)).length;
        return (
          <section key={chapter.title} aria-label={chapter.title} className="card">
            <div className="hairline flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-4 sm:px-6">
              <div>
                <h2 className="font-display text-lg font-semibold tracking-tight">{chapter.title}</h2>
                <p className="mt-0.5 text-[13px] text-fg-muted">{chapter.intro}</p>
              </div>
              <span className="text-xs tabular-nums text-fg-muted">{seen} of {chapter.stops.length} seen</span>
            </div>
            <ul className="divide-y divide-line">
              {chapter.stops.map((stop) => (
                <li key={stop.id} className="px-4 py-4 sm:px-6">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <h3 className="text-sm font-semibold">
                      <Link href={stop.href} prefetch={false} onClick={() => tour.open(stop.id)} className="text-signal hover:underline">{stop.title}</Link>
                    </h3>
                    {stop.href.includes("demo=1") && <Badge variant="info">Sample data</Badge>}
                    {tour.seen.includes(stop.id) && (
                      <span className="inline-flex items-center gap-1 text-xs text-ok"><IconCheck aria-hidden className="h-3.5 w-3.5" /> Seen</span>
                    )}
                  </div>
                  <p className="mt-1 text-[13px] leading-relaxed text-fg-muted">{stop.what}</p>
                  <p className="mt-1 text-[13px] leading-relaxed"><strong className="font-medium">Try it:</strong> {stop.tryIt}</p>
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
