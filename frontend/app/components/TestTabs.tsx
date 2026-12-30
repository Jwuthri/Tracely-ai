"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAdvancedMode } from "@/app/lib/advancedMode";
import { focusHref, useFocusAgent } from "@/app/lib/focusAgent";
import { currentDestination, testKinds } from "./workspaceNavigation";

const pill = "inline-flex min-h-9 shrink-0 items-center rounded-lg px-3 text-[13px] text-fg-muted transition-colors hover:bg-ink-700 hover:text-fg";

/** Offline or online, then the pages of that kind. Detail pages have breadcrumbs instead. */
export function TestTabs() {
  const path = usePathname();
  const agent = useFocusAgent();
  const [advanced] = useAdvancedMode();
  const page = currentDestination(path);
  const kind = testKinds.find(({ items }) => items.some((item) => item === page));
  if (!kind || path !== page?.href) return null;
  return (
    <div className="mb-5 flex flex-wrap items-center gap-x-4 gap-y-2">
      <nav aria-label="Kind of test" className="flex rounded-lg border border-line bg-ink-900 p-1">
        {testKinds.map(({ label, items }) => (
          <Link key={label} href={focusHref(items[0].href, agent)} aria-current={kind.label === label ? "true" : undefined}
            className={`${pill} aria-[current=true]:bg-ink-700 aria-[current=true]:font-semibold aria-[current=true]:text-fg`}>
            {label}
          </Link>
        ))}
      </nav>
      <nav aria-label={kind.label} className="flex min-w-0 flex-wrap gap-1">
        {kind.items.filter((item) => advanced || !item.advanced || item === page).map((item) => (
          <Link key={item.href} href={focusHref(item.href, agent)} aria-current={item === page ? "page" : undefined}
            className={`${pill} aria-[current=page]:bg-signal/10 aria-[current=page]:font-semibold aria-[current=page]:text-signal`}>
            {item.label}
          </Link>
        ))}
      </nav>
    </div>
  );
}
