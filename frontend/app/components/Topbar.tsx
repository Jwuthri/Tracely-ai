"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import type { Me } from "@/app/lib/auth/types";
import { IconBolt, IconBook, IconChevron, IconSearch } from "./icons";
import { MobileNavigation } from "./Sidebar";
import { ThemePicker } from "./ThemePicker";
import { currentDestination, type Destination } from "./workspaceNavigation";

const views: Record<string, string> = { evals: "Evaluations", replay: "Replay", fleet: "Fleet" };

function Breadcrumbs({ path, page }: { path: string; page: Destination }) {
  // Keep the encoded id in links. Only conversations and audits have an intermediate page.
  const [, section, id, child, run] = path.split("/");
  const conversation = section === "sessions" && child;
  const audit = section === "audits" && child === "runs" && run;
  const parent = conversation ? "Conversation" : audit ? "Audit" : null;
  const current = conversation ? views[child] : path === "/settings/alerts/new" ? "New alert" : run || child || id;
  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-2 text-[13px] text-fg-muted">
      <Link href={page.href} className={clsx("max-w-[70%] shrink-0 truncate py-3 hover:text-fg", parent && "max-sm:hidden")}>{page.label}</Link>
      {parent && (
        <>
          <IconChevron aria-hidden className="hidden h-3 w-3 shrink-0 sm:block" />
          <Link href={`/${section}/${id}`} className="max-w-[70%] shrink-0 truncate py-3 hover:text-fg">{parent}</Link>
        </>
      )}
      <IconChevron aria-hidden className="h-3 w-3 shrink-0" />
      <span aria-current="page" className="min-w-0 max-w-40 truncate text-fg">{current}</span>
    </nav>
  );
}

export function Topbar({ me }: { me: Me | null }) {
  const path = usePathname();
  const page = currentDestination(path);
  const detail = page && path !== page.href;
  const [shortcut, setShortcut] = useState("Ctrl K");
  useEffect(() => {
    if (/Mac|iPhone|iPad/.test(navigator.platform)) setShortcut("⌘K");
  }, []);

  return (
    <header className="sticky top-0 z-20 flex h-14 items-center gap-1 border-b border-line bg-ink/95 px-2 sm:gap-3 sm:px-6 lg:px-8">
      <MobileNavigation me={me} />
      {detail ? (
        <Breadcrumbs path={path} page={page} />
      ) : (
        <span className="truncate text-sm font-medium md:hidden">{page?.label ?? "Tracely"}</span>
      )}
      <button
        aria-label="Search workspace"
        aria-haspopup="dialog"
        aria-keyshortcuts="Meta+K Control+K"
        onClick={() => window.dispatchEvent(new Event("tracely:cmdk"))}
        className={clsx(
          "ml-auto flex h-11 min-w-11 shrink-0 items-center justify-center md:min-w-0 gap-2 rounded-lg px-3 text-[13px] text-fg-muted transition-colors hover:bg-ink-700 hover:text-fg md:h-9",
          !detail && "md:ml-0 md:w-64 md:border md:border-line md:bg-ink-900",
        )}
      >
        <IconSearch aria-hidden className="h-4 w-4" />
        <span className={detail ? "hidden lg:inline" : "hidden md:inline"}>Search workspace</span>
        <kbd className={clsx("ml-auto hidden rounded border border-line-bright px-1.5 py-0.5 font-mono text-[10px]", detail ? "lg:inline" : "md:inline")}>
          {shortcut}
        </kbd>
      </button>
      <div className={clsx("flex shrink-0 items-center gap-2", !detail && "md:ml-auto")}>
        {path !== "/tour" && (
          <Link href="/tour"
            className="hidden min-h-9 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium text-fg-muted transition-colors hover:bg-ink-700 hover:text-fg md:inline-flex">
            <IconBook aria-hidden className="h-4 w-4" />
            Tour
          </Link>
        )}
        {path !== "/setup" && (
          <Link href="/setup"
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2.5 text-[13px] font-medium text-fg-muted transition-colors hover:bg-ink-700 hover:text-fg md:min-h-9">
            <IconBolt aria-hidden className="hidden h-4 w-4 sm:block" />
            Setup
          </Link>
        )}
        <ThemePicker />
      </div>
    </header>
  );
}
