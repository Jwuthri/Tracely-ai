"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { Me } from "@/app/lib/auth/types";
import { IconChevron, IconSearch } from "./icons";
import { OnboardingQuest } from "./OnboardingQuest";
import { MobileNavigation } from "./Sidebar";
import { ThemePicker } from "./ThemePicker";

const sections: Record<string, string> = {
  traces: "Traces", cases: "Regression cases", gates: "CI gates",
  clusters: "Failure clusters", audits: "Audits",
};

// Only link to real pages. In particular /settings, /sessions and /audits/:id/runs
// are route prefixes, not destinations.
function Breadcrumbs() {
  const [section, id, child, run] = usePathname().split("/").slice(1);
  if (!id) return null;
  const sessions = section === "sessions";
  const alerts = section === "settings" && id === "alerts" && child;
  const label = alerts ? "Alerts" : sessions ? "Traces" : sections[section];
  if (!label) return null;
  const href = alerts ? "/settings/alerts" : sessions ? "/traces" : "/" + section;
  const parent = run || (sessions && child);
  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-2 text-[13px] text-fg-muted">
      <Link href={href} className="shrink-0 hover:text-fg">{label}</Link>
      <IconChevron className="h-3 w-3 shrink-0" />
      {parent && (
        <>
          <Link href={`/${section}/${id}`} className="truncate hover:text-fg">{sessions ? "Conversation" : "Audit"}</Link>
          <IconChevron className="h-3 w-3 shrink-0" />
        </>
      )}
      <span aria-current="page" className="max-w-40 truncate font-mono text-xs text-fg">{run || child || id}</span>
    </nav>
  );
}

export function Topbar({ me }: { me: Me | null }) {
  return (
    <header className="group/header sticky top-0 z-20 flex h-14 items-center gap-2 border-b border-line bg-ink/95 px-3 sm:gap-4 sm:px-6 lg:px-8">
      <MobileNavigation me={me} />
      <Breadcrumbs />
      <button
        aria-label="Search workspace"
        aria-keyshortcuts="Meta+K Control+K"
        onClick={() => window.dispatchEvent(new Event("tracely:cmdk"))}
        className="flex h-9 shrink-0 items-center gap-2 rounded-md px-2 text-[13px] text-fg-muted transition-colors hover:bg-ink-700 hover:text-fg group-has-[nav]/header:ml-auto"
      >
        <IconSearch className="h-4 w-4" />
        <span className="max-lg:group-has-[nav]/header:hidden">Search workspace</span>
        <kbd className="hidden rounded border border-line-bright px-1.5 py-0.5 font-mono text-[10px] sm:inline">⌘K</kbd>
      </button>
      <div className="ml-auto flex shrink-0 items-center gap-2 group-has-[nav]/header:ml-0">
        <OnboardingQuest />
        <ThemePicker />
      </div>
    </header>
  );
}
