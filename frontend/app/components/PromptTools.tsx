"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { errorDetail } from "@/app/lib/apiError";
import { promptHref } from "@/app/lib/prompts";

/** Where the labels point, and the controls that move them. A move changes what applications
 *  fetch, so it asks first. */
export function PromptLabels({ name, version, labels }: {
  name: string;
  version: number;
  labels: Record<string, number>;
}) {
  const router = useRouter();
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function send(target: string, method: "PUT" | "DELETE") {
    const from = labels[target];
    const question =
      method === "DELETE"
        ? `Remove "${target}"? Applications that fetch ${name} by this label will get an error.`
        : from
        ? `Move "${target}" from v${from} to v${version}? Applications will use v${version} within about a minute.`
        : "";
    if (question && !window.confirm(question)) return;
    setBusy(true);
    setError("");
    try {
      const res = await fetch(`/api/prompts/${encodeURIComponent(name)}/labels/${encodeURIComponent(target)}`, {
        method,
        ...(method === "PUT" ? { body: JSON.stringify({ version }) } : {}),
      });
      if (!res.ok) throw new Error(errorDetail(await res.json().catch(() => null), "The label was not changed."));
      setLabel("");
      router.refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The label was not changed.");
    } finally {
      setBusy(false);
    }
  }

  const here = Object.keys(labels).filter((l) => labels[l] === version);
  const elsewhere = Object.keys(labels).filter((l) => labels[l] !== version);
  return (
    <div className="flex flex-wrap items-center gap-2 p-4">
      <span className="text-fg-muted">Labels</span>
      {here.map((l) => (
        <span key={l} className="inline-flex items-center gap-1.5 rounded-md bg-signal/10 px-2.5 py-1 text-signal">
          {l}
          <button aria-label={`Remove ${l}`} disabled={busy} onClick={() => send(l, "DELETE")} className="hover:text-fg">
            ×
          </button>
        </span>
      ))}
      {elsewhere.map((l) => (
        <button key={l} className="btn-ghost" disabled={busy} onClick={() => send(l, "PUT")}>
          Move {l} here from v{labels[l]}
        </button>
      ))}
      {!labels.production && (
        <button className="btn-ghost" disabled={busy} onClick={() => send("production", "PUT")}>
          Label as production
        </button>
      )}
      <form
        className="flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void send(label, "PUT");
        }}
      >
        <input
          className="input !w-36 py-1.5"
          aria-label="New label"
          placeholder="Another label"
          pattern="[a-z0-9][a-z0-9_\-]*"
          title="Lowercase letters, digits, - and _"
          maxLength={40}
          required
          value={label}
          onChange={(e) => setLabel(e.target.value)}
        />
        <button className="btn-ghost" disabled={busy || !label}>
          Add
        </button>
      </form>
      {error && <p role="alert" className="w-full text-fail">{error}</p>}
    </div>
  );
}

export function VersionPicker({ name, version, against, newest }: {
  name: string;
  version: number;
  against: number;
  newest: number;
}) {
  const router = useRouter();
  return (
    <select
      className="input !w-auto py-1.5"
      aria-label="Compare with"
      value={against && against !== version ? against : ""}
      onChange={(e) =>
        router.push(promptHref(name, version) + (e.target.value ? "&against=" + e.target.value : ""))
      }
    >
      <option value="">No other version</option>
      {Array.from({ length: newest }, (_, i) => newest - i)
        .filter((v) => v !== version)
        .map((v) => (
          <option key={v} value={v}>
            v{v}
          </option>
        ))}
    </select>
  );
}
