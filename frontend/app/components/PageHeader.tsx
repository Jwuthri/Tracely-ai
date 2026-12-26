import type { ReactNode } from "react";
import { DocLink } from "./DocLink";

export function PageHeader({ title, docs, description, children }: {
  title: string;
  docs: string;
  description?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3">
          <h1 className="font-display text-2xl font-bold tracking-tight [overflow-wrap:anywhere] sm:text-[28px]">{title}</h1>
          <DocLink path={docs} />
        </div>
        {description && <p className="mt-1 max-w-3xl text-sm text-fg-muted [overflow-wrap:anywhere]">{description}</p>}
      </div>
      {children}
    </header>
  );
}
