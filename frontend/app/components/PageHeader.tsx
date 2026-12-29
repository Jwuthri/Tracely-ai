import type { ReactNode } from "react";
import { PageHelp } from "./PageHelp";
import { WatchLink } from "./WatchLink";

export function PageHeader({ title, docs, description, children }: {
  title: string;
  docs: string;
  description?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-1.5">
          <h1 className="font-display text-2xl font-bold tracking-tight [overflow-wrap:anywhere] sm:text-[28px]">{title}</h1>
          <PageHelp docs={docs} />
          <WatchLink />
        </div>
        {description && <p className="mt-1 max-w-prose text-sm leading-relaxed text-fg-muted [overflow-wrap:anywhere]">{description}</p>}
      </div>
      {children}
    </header>
  );
}
