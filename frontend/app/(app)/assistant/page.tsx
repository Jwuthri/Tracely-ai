import Link from "next/link";

export const metadata = { title: "Assistant" };

// The shared layout owns the conversation so navigating to a result keeps it available.
export default function AssistantPage() {
  return (
    <nav aria-label="Getting started" className="flex flex-wrap items-center justify-center gap-x-5 pb-3 text-[13px] text-fg-muted">
      <Link className="inline-flex min-h-11 items-center hover:text-signal" href="/setup">Set up tracing</Link>
      <Link className="inline-flex min-h-11 items-center font-medium text-signal hover:underline" href="/settings/agents">Connect MCP &amp; skills</Link>
      <Link className="inline-flex min-h-11 items-center hover:text-signal" href="/home">View priorities</Link>
    </nav>
  );
}
