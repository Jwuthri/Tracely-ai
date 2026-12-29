import type { ReactNode } from "react";

/** Use a single heading and action. Secondary tools belong in a disclosure. */
export function WorkflowPanel({title, description, action, children, className = ""}: {
  title: string;
  description?: string;
  action?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card min-w-0 p-4 sm:p-5 ${className}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 basis-56 [overflow-wrap:anywhere]">
          <h2 className="font-display text-base font-semibold tracking-tight">{title}</h2>
          {description && <p className="mt-1 max-w-prose text-sm leading-relaxed text-fg-muted">{description}</p>}
        </div>
        {action}
      </div>
      {children != null && <div className="mt-4 min-w-0">{children}</div>}
    </section>
  );
}
