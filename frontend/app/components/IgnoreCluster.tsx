"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { IconX } from "./icons";

/** The issue stays in the full list and disappears from the Open only view. */
export function IgnoreCluster({ clusterId, label }: { clusterId: string; label: string }) {
  const router = useRouter();
  const [state, setState] = useState<"idle" | "busy" | "failed">("idle");

  async function ignore(e: React.MouseEvent) {
    e.stopPropagation(); // the whole row is a link
    e.preventDefault();
    setState("busy");
    try {
      const r = await fetch("/api/cluster", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ clusterId, action: "ignore" }),
      });
      if (!r.ok) throw new Error();
      router.refresh(); // server component — re-read the list
    } catch {
      setState("failed"); // silent failure here would read as "it worked"
    }
  }

  return (
    <button
      onClick={ignore}
      disabled={state === "busy"}
      title={state === "failed" ? "Couldn't ignore — try again" : "Ignore this cluster"}
      aria-label={state === "failed" ? `Couldn’t ignore ${label}. Retry` : `Ignore ${label}`}
      className={`shrink-0 rounded p-1 opacity-0 transition-all focus:opacity-100 group-hover:opacity-100 ${
        state === "failed" ? "text-fail opacity-100" : "text-fg-muted hover:bg-hilite/[0.06] hover:text-fg"
      }`}
    >
      <IconX className="h-3.5 w-3.5" />
    </button>
  );
}
