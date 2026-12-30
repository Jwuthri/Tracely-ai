"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { DOCS_URL } from "@/app/lib/site";
import { focusHref, useFocusAgent } from "@/app/lib/focusAgent";
import { FocusPanel } from "./FocusPanel";
import { currentDestination, secondary } from "./workspaceNavigation";
import { IconChevron } from "./icons";

type Area = (typeof secondary)[number];

export function AreaTools({area, path, onNavigate, children, className}: {
  area: Area; path: string; onNavigate?: () => void; children: ReactNode; className: string;
}) {
  const [open, setOpen] = useState(false);
  const active = currentDestination(path);
  const agent = useFocusAgent();
  const title = area.footer ? area.label : area.label + " tools";
  const links = area.kinds
    ? area.kinds.map(kind => ({...kind, href: kind.items[0].href, current: !!active && kind.items.includes(active)}))
    : area.items.filter(item => !item.advanced || item === active).map(item => ({...item, current: item === active}));
  const row = "flex min-h-12 items-center gap-3 rounded-lg px-3 text-sm hover:bg-ink-700 aria-current:bg-signal/10 aria-current:text-signal";
  return <>
    <button type="button" className={className} aria-haspopup="dialog" aria-expanded={open}
      onClick={() => setOpen(true)}>{children}</button>
    {open && <FocusPanel title={title} close={() => setOpen(false)}>
      <nav aria-label={title} className="space-y-1">
        {links.map(({href,label,Icon,current}) =>
          <Link key={href} href={focusHref(href,agent)} aria-current={current?"page":undefined}
            onNavigate={() => {setOpen(false); onNavigate?.();}} className={row}>
            <Icon className="size-4" aria-hidden/>{label}<IconChevron className="ml-auto size-4" aria-hidden/>
          </Link>)}
        {area.label === "Help" && <a className={row} href={DOCS_URL+"/product"} target="_blank" rel="noreferrer">
          Documentation <span aria-hidden>↗</span>
        </a>}
      </nav>
    </FocusPanel>}
  </>;
}
