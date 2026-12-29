import { WatchLink } from "@/app/components/WatchLink";
import Link from "next/link";
import { IconPlay } from "@/app/components/icons";
import { getMe } from "@/app/lib/auth";
import { Setup } from "./Setup";

export const metadata = { title: "Setup" };

export default async function SetupPage() {
  const me = await getMe();
  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-3"><h1 className="font-display text-2xl font-bold tracking-tight sm:text-[28px]">Set up tracing</h1><WatchLink /></div>
          <p className="mt-1 text-sm text-fg-muted [overflow-wrap:anywhere]">
            Follow a request from your agent to {me?.project_name || "this workspace"}.
          </p>
        </div>
        <div>
          <Link href="/demo" className="btn-primary"><IconPlay aria-hidden className="h-4 w-4" /> Explore demo</Link>
          <p className="mt-1.5 text-xs text-fg-muted">Separate, read-only sample workspace</p>
        </div>
      </header>
      <section className="card flex flex-wrap items-center justify-between gap-4 p-4 sm:px-6">
        <div>
          <h2 className="text-base font-semibold">New to Tracely?</h2>
          <p className="mt-1 text-sm text-fg-muted">
            The tour opens each screen, says what it is for and gives you one thing to try. You don’t need an agent yet.
          </p>
        </div>
        <Link href="/tour" className="btn-primary">Take the tour →</Link>
      </section>
      <Link href="/settings/agents" className="inline-flex min-h-11 items-center text-sm text-signal hover:underline">Using a coding assistant? Connect MCP &amp; skills →</Link>
      <Setup key={me?.project_id} projectId={me?.project_id} ingestKey={me?.ingest_keys?.[0]} />
    </div>
  );
}
