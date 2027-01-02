"use client";

import clsx from "clsx";
import Link from "next/link";
import { useState } from "react";
import { IconCheck, IconCopy } from "@/app/components/icons";
import { DocLink } from "@/app/components/DocLink";
import { NewIngestKey } from "@/app/components/IngestKeys";

const endpoint = (process.env.NEXT_PUBLIC_TRACELY_PUBLIC_API || "http://localhost:8000").replace(/\/+$/, "");
const python = `import os
import tracely_sdk as tracely

tracely.init(
    endpoint=${JSON.stringify(endpoint)},
    api_key=os.environ["TRACELY_KEY"],
    service_name="support-agent",
)
run_agent = tracely.observe(run_agent, as_type="agent")`;

const otlp = `export OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="${endpoint}/v1/traces"
export OTEL_EXPORTER_OTLP_TRACES_HEADERS="Authorization=Bearer%20$TRACELY_KEY"`;

export function Copy({ value, label }: { value: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "error">("idle");
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      setState("error");
    }
  }
  return (
    <button type="button" onClick={copy} onBlur={() => setState("idle")} className="btn-ghost min-h-9" aria-live="polite">
      {state === "copied" ? <IconCheck aria-hidden className="h-3.5 w-3.5 text-ok" /> : <IconCopy aria-hidden className="h-3.5 w-3.5" />}
      {state === "copied" ? "Copied" : state === "error" ? "Copy failed · Retry" : label}
    </button>
  );
}

export function ConnectAgent({ canCreateKey }: { canCreateKey?: boolean }) {
  const [method, setMethod] = useState("Python SDK");
  const sdk = method === "Python SDK";
  const snippet = sdk ? python : otlp;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <p>Save your ingest key as <code className="text-fg">TRACELY_KEY</code> in your agent’s environment.</p>
        {canCreateKey && <NewIngestKey label="Create ingest key" />}
        <Link href="/settings/api-keys" className="text-signal hover:underline">API keys</Link>
      </div>
      <div className="overflow-hidden rounded-lg border border-line bg-ink-900">
        <div className="hairline flex flex-wrap items-center justify-between gap-2 px-3 py-2">
          <div role="group" aria-label="Instrumentation" className="flex gap-1">
            {["Python SDK", "OpenTelemetry"].map((name) => (
              <button type="button" key={name} onClick={() => setMethod(name)} aria-pressed={name === method}
                className={clsx("min-h-9 rounded-md px-2 text-xs font-medium",
                  name === method ? "bg-signal/10 text-signal" : "hover:bg-ink-700 hover:text-fg")}>
                {name}
              </button>
            ))}
          </div>
          <Copy key={method} label="Copy snippet" value={snippet} />
        </div>
        {sdk && (
          <div className="hairline flex flex-wrap items-center justify-between gap-2 px-4 py-2">
            <code className="text-xs text-signal">pip install tracely-ai</code>
            <Copy label="Copy command" value="pip install tracely-ai" />
          </div>
        )}
        <pre tabIndex={0} aria-label={method} className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-fg">
          <code>{snippet}</code>
        </pre>
      </div>
      <p>
        {sdk
          ? "Add this after defining your agent function. Replace both uses of run_agent with its name, then call it as usual."
          : "Use these variables with your existing OTLP exporter, restart your agent and send a request."}
        {" "}<DocLink path={sdk ? "/instrumentation" : "/api-reference"} />
      </p>
    </div>
  );
}
