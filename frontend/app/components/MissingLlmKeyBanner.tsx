"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

// These pages work without a model key. Trends analysis has a statistics-only fallback.
export function MissingLlmKeyBanner({ configured }: { configured: boolean }) {
  const path = usePathname();
  if (configured || ["/assistant", "/settings/agents", "/home", "/guide", "/audits/playground", "/audits/verify", "/audits/autopilot"].includes(path) || path === "/issues" || path.startsWith("/issues/") || path === "/trends" || path === "/settings/ingestion"
    || path === "/setup" || path.startsWith("/setup/") || path === "/tour" || path === "/demo") return null;
  return (
    <div className="mx-auto w-full max-w-[1240px] px-4 pt-4 sm:px-6 lg:px-8">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl border border-warn/30 bg-warn/10 px-4 py-3 text-[13px] text-warn">
        <span className="font-semibold">No OpenRouter key</span>
        <span className="text-fg-muted">
          LLM evaluators, semantic clustering and model-based analysis need your own key
          before they can run. Tracing and structural checks work without it.
        </span>
        <Link href="/settings/llm" className="font-medium text-warn underline underline-offset-2">
          Add a key
        </Link>
      </div>
    </div>
  );
}
