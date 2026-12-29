import { WatchLink } from "@/app/components/WatchLink";
import { ReplayStorage } from "@/app/components/ReplayStorage";
import { DocLink } from "@/app/components/DocLink";
import { getStats } from "@/app/lib/api";
import { DeleteWorkspacePanel } from "@/app/components/DeleteWorkspacePanel";
import Link from "next/link";
import { SeedDataPanel } from "@/app/components/SeedDataPanel";
import { WipeDataPanel } from "@/app/components/WipeDataPanel";
import { PruneAgentsPanel } from "@/app/components/PruneAgentsPanel";
import { getMe } from "@/app/lib/auth";

export default async function DataSettingsPage() {
  const [stats, me] = await Promise.all([getStats(), getMe()]);
  // Deleting the workspace is an owner/admin action; the backend enforces it too, this just
  // keeps the button out of a member's way.
  const canDelete = me?.role === "OWNER" || me?.role === "ADMIN";
  const siblings = (me?.projects ?? []).filter(
    (p) => p.organization_id === me?.organization_id && p.id !== me?.project_id,
  );

  return (
    <div className="space-y-7">
      <header className="reveal">
        <div className="flex items-center gap-3"><h1 className="font-display text-[24px] font-extrabold tracking-tight">Data</h1><DocLink path="/product/settings#data" /><WatchLink /></div>
        <p className="mt-1.5 text-[14px] text-fg-muted">
          Review this project’s data and manage what you keep.
        </p>
      </header>

      <section className="reveal card grid grid-cols-2 divide-x divide-line/60 sm:grid-cols-4">
        <Stat k="Traces" v={stats.traces} />
        <Stat k="Spans" v={stats.spans} />
        <Stat k="Agents" v={stats.agents} />
        <Stat k="Regression cases" v={stats.cases} />
      </section>

      <ReplayStorage admin={canDelete} />

      <section className="card flex flex-wrap items-center justify-between gap-4 p-5">
        <div>
          <h2 className="text-[15px] font-semibold">Sample workspace</h2>
          <p className="mt-1 text-[13px] text-fg-muted">
            Explore sample conversations and a failed tool call without adding data to this project.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href="/demo" className="btn-primary">Open demo</Link>
          <Link href="/setup" className="btn-ghost">Set up an agent</Link>
        </div>
      </section>

      <details>
        <summary className="cursor-pointer py-2 text-sm font-medium text-fg-muted transition-colors hover:text-fg">
          Add sample data to this workspace
        </summary>
        <SeedDataPanel empty={stats.traces === 0} />
      </details>

      <PruneAgentsPanel />

      <WipeDataPanel />

      {canDelete && (
        <DeleteWorkspacePanel
          name={me?.project_name ?? "this workspace"}
          onlyWorkspace={siblings.length === 0}
        />
      )}
    </div>
  );
}

function Stat({ k, v }: { k: string; v: number }) {
  return (
    <div className="px-4 py-3.5">
      <div className="font-mono text-[10.5px] uppercase tracking-wider text-fg-faint">{k}</div>
      <div className="mt-1 font-display text-[20px] font-bold tabular-nums">
        {v.toLocaleString()}
      </div>
    </div>
  );
}
