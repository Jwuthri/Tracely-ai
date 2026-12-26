"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import type { Me } from "@/app/lib/auth/types";
import { DOCS_URL } from "@/app/lib/site";
import { AccountMenu } from "./AccountMenu";
import {
  IconActivity, IconBell, IconBolt, IconBook, IconCard, IconCheck, IconChevron,
  IconDatabase, IconGate, IconKey, IconLayers, IconScale, IconSearch, IconSettings,
  IconShield, IconTrend, IconUsers, IconX,
} from "./icons";

type NavItem = { href: string; label: string; Icon: typeof IconActivity };
type Props = { me: Me | null };

const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Monitor",
    items: [
      { href: "/trends", label: "Trends", Icon: IconTrend },
      { href: "/traces", label: "Traces", Icon: IconActivity },
      { href: "/clusters", label: "Failure clusters", Icon: IconLayers },
      { href: "/settings/alerts", label: "Alerts", Icon: IconBell },
    ],
  },
  {
    group: "Evaluate",
    items: [
      { href: "/evaluators", label: "Evaluators", Icon: IconCheck },
      { href: "/calibration", label: "Judge calibration", Icon: IconScale },
      { href: "/audits", label: "Audits", Icon: IconSearch },
    ],
  },
  {
    group: "Test & release",
    items: [
      { href: "/cases", label: "Regression cases", Icon: IconShield },
      { href: "/scenarios", label: "Scenarios", Icon: IconBolt },
      { href: "/gates", label: "CI gates", Icon: IconGate },
    ],
  },
];

const SETTINGS: NavItem[] = [
  { href: "/settings/api-keys", label: "API keys", Icon: IconKey },
  { href: "/settings/data", label: "Data", Icon: IconDatabase },
  { href: "/settings/team", label: "Team", Icon: IconUsers },
  { href: "/settings/billing", label: "Usage & billing", Icon: IconCard },
];

const row = "flex min-h-10 items-center gap-3 rounded-lg px-3 text-[14px] transition-colors md:min-h-9";
const idle = "text-fg-muted hover:bg-hilite/[0.05] hover:text-fg";

function Navigation({ me, close }: Props & { close?: () => void }) {
  const path = usePathname();
  const active = ({ href }: NavItem) =>
    path === href || path.startsWith(href + "/") || (href === "/traces" && path.startsWith("/sessions/"));

  function item(link: NavItem) {
    const { href, label, Icon } = link;
    const current = active(link);
    return (
      <Link key={href} href={href} onNavigate={close} aria-current={current ? "page" : undefined}
        className={clsx(row, current ? "bg-signal/10 font-semibold text-fg" : idle)}>
        <Icon className={clsx("h-4 w-4", current && "text-signal")} />
        {label}
      </Link>
    );
  }

  return (
    <>
      <div className="flex h-14 shrink-0 items-center justify-between px-5">
        <a href="/" className="flex items-center gap-2.5 font-display text-[20px] font-extrabold tracking-tight text-fg transition-opacity hover:opacity-80">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" className="text-signal" aria-hidden>
            <path d="M12 2 22 12 12 22 2 12Z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
            <circle cx="12" cy="12" r="2.7" fill="currentColor" />
          </svg>
          Tracely
        </a>
        {close && <button onClick={close} aria-label="Close navigation" className="rounded-md p-2 text-fg-muted hover:text-fg"><IconX className="h-5 w-5" /></button>}
      </div>
      <nav aria-label="Workspace" className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto overscroll-contain px-3 pb-3 pt-4">
        {NAV.map(({ group, items }) => (
          <div key={group}>
            <h2 className="mb-1 px-3 text-[11px] font-semibold uppercase tracking-[0.12em] text-fg-muted">{group}</h2>
            {items.map(item)}
          </div>
        ))}
        <div className="mt-auto">
          <details open={SETTINGS.some(active)} className="group">
            <summary className={clsx(row, idle, "cursor-pointer list-none [&::-webkit-details-marker]:hidden")}>
              <IconSettings className="h-4 w-4" /> Settings
              <IconChevron className="ml-auto h-3.5 w-3.5 transition-transform group-open:rotate-90" />
            </summary>
            <div className="pl-3">{SETTINGS.map(item)}</div>
          </details>
          <a href={`${DOCS_URL}/product`} target="_blank" rel="noreferrer" className={clsx(row, idle)}>
            <IconBook className="h-4 w-4" /> Documentation <span className="ml-auto" aria-hidden>↗</span>
          </a>
        </div>
      </nav>
      <div className="shrink-0 border-t border-line p-3">
        <AccountMenu me={me} />
      </div>
    </>
  );
}

export function Sidebar({ me }: Props) {
  return (
    <aside className="sticky top-0 hidden h-dvh w-[244px] shrink-0 flex-col border-r border-line bg-ink-900 md:flex">
      <Navigation me={me} />
    </aside>
  );
}

export function MobileNavigation({ me }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const path = usePathname();

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 768px)");
    const close = () => dialog.current?.close();
    close();
    desktop.addEventListener("change", close);
    return () => desktop.removeEventListener("change", close);
  }, [path]);

  return (
    <>
      <button className="rounded-md p-2 text-fg md:hidden" aria-label="Open navigation" aria-haspopup="dialog"
        onClick={() => { setOpen(true); dialog.current?.showModal(); }}>
        <svg width="20" height="20" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" aria-hidden>
          <path d="M2 4h16M2 10h16M2 16h16" />
        </svg>
      </button>
      <dialog ref={dialog} aria-label="Navigation" onClose={() => setOpen(false)}
        onClick={(e) => { if (e.target === e.currentTarget) dialog.current?.close(); }}
        className="m-0 h-dvh max-h-none w-72 max-w-[90vw] bg-ink-900 p-0 text-fg backdrop:bg-black/60">
        <div className="flex h-full flex-col">
          {open && <Navigation me={me} close={() => dialog.current?.close()} />}
        </div>
      </dialog>
    </>
  );
}
