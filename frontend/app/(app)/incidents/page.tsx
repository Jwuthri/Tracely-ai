import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { getJson } from "@/app/lib/api";
import { Rows } from "./Rows";
import { views, type Inbox, type View } from "./types";

export const metadata = { title: "Incidents" };
const size = 25;
const href = (view: View, page = 1) => `/incidents?view=${view}&page=${page}`;
const none: Record<View, string> = {
  open: "No open incidents",
  acknowledged: "No acknowledged incidents",
  snoozed: "No snoozed incidents",
  resolved: "No resolved incidents yet",
};

export default async function IncidentsPage({ searchParams }: {
  searchParams: Promise<{ view?: string; page?: string; focus?: string }>;
}) {
  const query = await searchParams;
  const view = views.find(v => v === query.view) ?? "open";
  const n = Number(query.page);
  const page = Number.isSafeInteger(n) && n > 0 && n <= 85_899_346 ? n : 1;
  const offset = (page - 1) * size;
  const data = await getJson<Inbox>(`/api/incidents?view=${view}&limit=${size}&offset=${offset}`);
  const total = data.counts[view];
  const any = Object.values(data.counts).some(Boolean);

  return (
    <div className="space-y-5">
      <PageHeader title="Incidents" docs="/product/alerts#incident-inbox">
        <Link className="btn-ghost text-sm" href="/settings/alerts">Manage alert rules →</Link>
      </PageHeader>
      <nav aria-label="Incident status" className="flex flex-wrap gap-x-5 gap-y-1 border-b border-line text-sm font-medium">
        {views.map(v => (
          <Link key={v} prefetch={false} href={href(v)} aria-current={v === view ? "page" : undefined}
            className={`-mb-px flex min-h-10 items-center gap-2 border-b-2 capitalize ${v === view ? "border-signal text-fg" : "border-transparent text-fg-muted hover:text-fg"}`}>
            {v} <span className="font-mono text-xs text-fg-muted">{data.counts[v]}</span>
          </Link>
        ))}
      </nav>
      {!data.items.length && <section className="card px-6 py-12 text-center">
        <h2 className="font-display text-lg font-semibold">{page > 1 ? "No more incidents" : none[view]}</h2>
        {page > 1 ? <Link className="text-sm text-signal hover:underline" href={href(view)}>Back to first page</Link>
          : !any ? <p className="mt-2 text-sm text-fg-muted">Incidents appear here when an enabled alert rule fires.{" "}
            <Link href="/settings/alerts" className="text-signal hover:underline">Choose a rule →</Link>
          </p> : view === "open" && <p className="mt-2 text-sm text-fg-muted">Nothing new needs attention.</p>}
      </section>}
      <Rows data={data} focus={query.focus} key={data.project_id + view + page} />
      {(page > 1 || total > offset + size) && <nav aria-label="Pagination" className="flex items-center justify-between gap-3 text-sm">
        {page > 1 && <Link prefetch={false} href={href(view, page - 1)} className="btn-ghost">← Previous</Link>}
        {data.items.length > 0 && <span className="text-fg-muted">{offset + 1}–{offset + data.items.length} of {total}</span>}
        {total > offset + size && <Link prefetch={false} href={href(view, page + 1)} className="btn-ghost">Next →</Link>}
      </nav>}
    </div>
  );
}
