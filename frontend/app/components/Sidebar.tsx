"use client";

import { focusHref, useFocusAgent, useRememberAgent } from "@/app/lib/focusAgent";
import { AreaTools } from "./AreaTools";
import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import type { Me } from "@/app/lib/auth/types";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { DOCS_URL } from "@/app/lib/site";
import { AccountMenu } from "./AccountMenu";
import { IconChevron, IconX } from "./icons";
import { currentDestination, primary, secondary, type Destination } from "./workspaceNavigation";

type Props = { me: Me | null };

const row = "flex min-h-11 items-center gap-3 rounded-lg px-3 transition-colors motion-reduce:transition-none md:min-h-10";
const idle = "text-fg-muted hover:bg-hilite/[0.05] hover:text-fg";
const selected = "bg-signal/10 font-semibold text-fg";

function Navigation({ me, close }: Props & { close?: () => void }) {
  const path = usePathname();
  const destination = currentDestination(path);
  const agent = useFocusAgent();
  const remember = useRememberAgent();
  const accordion = useId();
  const [advanced, setAdvanced] = useAdvancedMode();

  function item(link: Destination, nested = false, current = destination === link) {
    const { href, label, Icon } = link;
    return (
      <Link key={href} href={focusHref(href,agent)} onNavigate={close} aria-current={current ? "page" : undefined}
        className={clsx(row, nested ? "text-[13px]" : "text-sm", current ? selected : idle)}>
        {!nested && <Icon aria-hidden className={clsx("h-4 w-4", current && "text-signal")} />}
        {label}
      </Link>
    );
  }

  return (
    <>
      <div className="flex h-14 shrink-0 items-center justify-between px-5">
        <Link href="/assistant" onNavigate={close} className="flex items-center gap-2.5 font-display text-[20px] font-extrabold tracking-tight text-fg transition-opacity hover:opacity-80">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" className="text-signal" aria-hidden>
            <path d="M12 2 22 12 12 22 2 12Z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
            <circle cx="12" cy="12" r="2.7" fill="currentColor" />
          </svg>
          Tracely
        </Link>
        {close && <button onClick={close} aria-label="Close navigation" className="rounded-md p-3 text-fg-muted hover:bg-ink-700 hover:text-fg"><IconX className="h-5 w-5" /></button>}
      </div>
      <nav aria-label="Workspace" className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto overscroll-contain px-3 pb-3 pt-4">
        {agent && <div className="mb-3 flex items-center gap-2 rounded-lg border border-line px-3 py-1 text-sm">
          <span className="min-w-0 flex-1 truncate" title={agent.slug}>
            <span className="block text-xs text-fg-muted">Open pages for</span>{agent.slug}
          </span>
          <button aria-label="Forget selected agent" title="Forget selected agent" className="rounded p-2 text-fg-muted hover:text-fg" onClick={()=>remember(null)}>
            <IconX className="size-4" aria-hidden/>
          </button>
        </div>}
        <div className="space-y-0.5">{primary.map(link => item(link))}</div>
        <div key={path} className="flex flex-1 flex-col gap-0.5">
          {secondary.map(area => {
            const { label, Icon, items, footer } = area;
            const current = destination && items.includes(destination);
            if (!advanced) {
              const style = clsx(row, "text-sm", current ? selected : idle, label==="Settings" && "mt-auto");
              const title = <><Icon aria-hidden className={clsx("size-4",current && "text-signal")}/>{label}</>;
              return footer
                ? <AreaTools key={label} area={area} path={path} onNavigate={close} className={style}>{title}</AreaTools>
                : <Link key={label} className={style} href={focusHref(items[0].href,agent)}
                    onNavigate={close} aria-current={current?"page":undefined}>{title}</Link>;
            }
            return (
              <details name={accordion} key={label} open={current} className={clsx("group", footer && label==="Settings" && "mt-auto border-t border-line pt-2")}>
                <summary className={clsx(row, idle, "text-sm cursor-pointer list-none [&::-webkit-details-marker]:hidden",
                  current && "font-medium text-fg group-[:not([open])]:bg-signal/10")}>
                  <Icon aria-hidden className={clsx("h-4 w-4", current && "text-signal")} />
                  {label}
                  <IconChevron aria-hidden className="ml-auto h-3.5 w-3.5 transition-transform group-open:rotate-90 motion-reduce:transition-none" />
                </summary>
                <div className="my-1 ml-5 border-l border-line pl-1">
                  {area.kinds
                    ? area.kinds.map(kind => item({ ...kind, href: kind.items[0].href }, true,
                      !!destination && kind.items.includes(destination)))
                    : items.map(link => item(link, true))}
                  {label === "Help" && (
                    <a href={`${DOCS_URL}/product`} target="_blank" rel="noreferrer" className={clsx(row, idle, "text-[13px]")}>
                      Documentation <span aria-hidden>↗</span>
                    </a>
                  )}
                </div>
              </details>
            );
          })}
        </div>
        <div role="group" aria-label="Interface mode" className="mt-2 flex rounded-lg border border-line bg-ink p-1">
          {["Simple", "Advanced"].map((mode,i) => <button type="button" key={mode}
            onClick={() => setAdvanced(i===1)} aria-pressed={advanced===(i===1)}
            className="min-h-10 flex-1 rounded-md text-xs font-medium text-fg-muted hover:text-fg aria-pressed:bg-ink-700 aria-pressed:text-fg md:min-h-8">
            {mode}
          </button>)}
        </div>
      </nav>
      <div className="shrink-0 border-t border-line p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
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
    if (open) dialog.current?.showModal();
  }, [open]);

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 768px)");
    const close = () => dialog.current?.close();
    close();
    desktop.addEventListener("change", close);
    return () => desktop.removeEventListener("change", close);
  }, [path]);

  return (
    <>
      <button className="rounded-md p-3 text-fg hover:bg-ink-700 md:hidden" aria-label="Open navigation" aria-haspopup="dialog" aria-expanded={open}
        onClick={() => setOpen(true)}>
        <svg width="20" height="20" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" aria-hidden>
          <path d="M2 4h16M2 10h16M2 16h16" />
        </svg>
      </button>
      <dialog ref={dialog} aria-label="Navigation" onClose={() => setOpen(false)}
        onKeyDown={(e) => { if (e.key === "Escape") e.stopPropagation(); }}
        onClick={(e) => { if (e.target === e.currentTarget) dialog.current?.close(); }}
        className="m-0 h-dvh max-h-none w-72 max-w-[90vw] bg-ink-900 p-0 text-fg backdrop:bg-black/60">
        <div className="flex h-full flex-col">
          {open && <Navigation me={me} close={() => dialog.current?.close()} />}
        </div>
      </dialog>
    </>
  );
}
