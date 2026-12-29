"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { chapters, stops, useTour } from "@/app/lib/tour";
import { DocLink } from "./DocLink";
import { IconX } from "./icons";
import { Badge } from "./ui";

/** The guided tour, docked under the page it is explaining. It sits in the page flow and sticks to
 *  the bottom of the window, so the end of a page can always be scrolled clear of it. */
export function TourBar({ user }: { user?: string | null }) {
  const tour = useTour(user);
  const router = useRouter();
  const path = usePathname();
  const query = useSearchParams();
  const index = stops.findIndex((s) => s.id === tour.at);
  if (index < 0) return null;

  const stop = stops[index];
  const chapter = chapters.findIndex((c) => c.stops.includes(stop));
  const { title, stops: siblings } = chapters[chapter];
  const previous = stops[index - 1];
  const next = stops[index + 1];
  const skip = siblings.at(-1) !== stop && chapters[chapter + 1];
  const target = new URL(stop.href, "http://tour");
  const here = path === target.pathname && [...target.searchParams].every(([k, v]) => query.get(k) === v);

  return (
    <section aria-label="Product tour" className="sticky bottom-0 z-20 border-t border-signal/40 bg-ink-900 shadow-2xl">
      <progress aria-label="Tour progress" max={stops.length} value={index + 1}
        className="block h-1 w-full appearance-none bg-line [&::-moz-progress-bar]:bg-signal [&::-webkit-progress-bar]:bg-line [&::-webkit-progress-value]:bg-signal" />
      <div className="mx-auto max-h-[45dvh] w-full max-w-[1240px] overflow-y-auto py-3 pl-4 pr-[84px] sm:pl-6 lg:pl-8">
        <div aria-live="polite">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h2 className="font-display text-base font-semibold">{stop.title}</h2>
            {target.searchParams.get("demo") === "1" && <Badge variant="info">Sample data</Badge>}
            <DocLink path={stop.docs} />
            <span className="text-xs text-fg-muted">
              {title} · {siblings.indexOf(stop) + 1} of {siblings.length}
            </span>
          </div>
          <p className="mt-1 max-w-4xl text-[13px] leading-relaxed text-fg-muted">{stop.what}</p>
          <p className="mt-1 max-w-4xl text-[13px] leading-relaxed"><strong className="text-signal">Try it:</strong> {stop.tryIt}</p>
        </div>
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          {previous && <Link href={previous.href} onClick={() => tour.open(previous.id)} className="btn-ghost">← Back</Link>}
          {!here && <Link href={stop.href} className="btn-ghost">Return to {stop.title}</Link>}
          {next ? (
            <Link href={next.href} onClick={() => tour.open(next.id)} className="btn-primary">
              Next<span className="max-sm:sr-only">: {next.title}</span> →
            </Link>
          ) : (
            <button className="btn-primary" onClick={() => { tour.exit(); router.push("/tour"); }}>Finish tour</button>
          )}
          {skip && (
            <Link href={skip.stops[0].href} onClick={() => tour.open(skip.stops[0].id)} className="btn-ghost max-sm:hidden">
              Skip chapter
            </Link>
          )}
          <Link href="/tour" className="btn-ghost max-sm:hidden">All features</Link>
          <button onClick={tour.exit} className="btn-ghost"><IconX aria-hidden className="h-3.5 w-3.5" /> Exit<span className="max-sm:sr-only"> tour</span></button>
        </div>
      </div>
    </section>
  );
}
