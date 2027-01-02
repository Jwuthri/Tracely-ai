import { WatchLink } from "@/app/components/WatchLink";
import Link from "next/link";
import { IconPlay } from "@/app/components/icons";
import { getCase } from "@/app/lib/api";
import { getMe } from "@/app/lib/auth";
import { Setup } from "./Setup";

export const metadata = { title: "Setup" };

export default async function SetupPage({ searchParams }: { searchParams?: Promise<{ caseId?: string }> } = {}) {
  const caseId = (await searchParams)?.caseId;
  const [me, selected] = await Promise.all([
    getMe(), caseId && /^[a-zA-Z0-9_-]+$/.test(caseId) ? getCase(caseId) : null,
  ]);
  const linked = selected?.status === "PROMOTED" && selected.agent ? { id: selected.id, agent: selected.agent } : undefined;
  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-3"><h1 className="font-display text-2xl font-bold tracking-tight sm:text-[28px]">Set up regression testing</h1><WatchLink /></div>
          <p className="mt-1 text-sm text-fg-muted [overflow-wrap:anywhere]">
            Connect your agent to {me?.project_name || "this workspace"} and check your first fix on a pull request.
          </p>
        </div>
        <div>
          <Link href="/demo" className="btn-primary"><IconPlay aria-hidden className="h-4 w-4" /> Explore demo</Link>
          <p className="mt-1.5 text-xs text-fg-muted">Separate, read-only sample workspace</p>
        </div>
      </header>
      {caseId && !linked && <p role="alert" className="text-sm text-warn">That case is unavailable. Showing workspace setup.</p>}
      <Setup key={JSON.stringify([me?.project_id, linked?.id])} linked={linked} userId={me?.user_id} projectId={me?.project_id} canCreateKey={!!me?.user_id && (me.role === "OWNER" || me.role === "ADMIN")} />
      <nav aria-label="Setup help" className="flex flex-wrap justify-between gap-3 text-sm text-signal">
        <Link className="hover:underline" href="/tour">Take the product tour →</Link>
        <Link className="hover:underline" href="/settings/agents">Connect MCP &amp; skills →</Link>
      </nav>
    </div>
  );
}
