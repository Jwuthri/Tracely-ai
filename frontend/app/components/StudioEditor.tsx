import { useState } from "react";
import { key, type Fixture } from "@/app/lib/customWorld";
import {
  environments,
  examplePatterns,
  fromPattern,
  makeTool,
  type Environment,
  type Pattern,
} from "@/app/lib/studioWorlds";

type Rule = Fixture["rules"][string];
type Row = Rule["when"];

export function Starters({ demo, load }: { demo: boolean; load: (environment: Environment) => void }) {
  const [selected, select] = useState<keyof typeof environments>("Travel");
  const [patterns, setPatterns] = useState<Pattern[] | undefined>(demo ? examplePatterns : undefined);
  const [pending, wait] = useState(false);
  const [error, warn] = useState(false);
  async function scan() {
    if (demo || pending) return;
    wait(true);
    warn(false);
    try {
      const res = await fetch("/api/production-scenarios", { cache: "no-store" });
      if (!res.ok) throw Error();
      const data = await res.json();
      setPatterns(data.groups);
    } catch {
      warn(true);
    } finally {
      wait(false);
    }
  }
  return (
    <section className="card p-4">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex flex-wrap items-center gap-2">
          Environment template
          <select
            className="input"
            value={selected}
            onChange={(e) => select(e.target.value as keyof typeof environments)}
          >
            {Object.keys(environments).map((label) => (
              <option key={label}>{label}</option>
            ))}
          </select>
        </label>
        <button className="btn-ghost" onClick={() => load(environments[selected])}>
          Load environment
        </button>
        <p className="text-xs text-fg-muted">Loading a template or a workflow replaces your current edits.</p>
      </div>
      <details className="mt-3 text-xs">
        <summary className="cursor-pointer text-signal">
          Generate from {demo ? "example" : "production"} workflows
        </summary>
        <p className="my-3 text-fg-muted">
          Map failure signals to fictional refund, booking, order or support records. Review the suggested
          tools and instruction before saving.
        </p>
        {!demo && (
          <button className="btn-ghost" disabled={pending} onClick={scan}>
            {pending ? "Scanning…" : "Scan recent workflows"}
          </button>
        )}
        {error && (
          <p role="alert" className="text-warn">
            Could not load workflows. Try again.
          </p>
        )}
        {!error && patterns?.length === 0 && <p>No eligible workflows found in recent traces.</p>}
        {!error && (
          <div className="max-h-56 overflow-auto">
            {patterns?.map((pattern, i) => (
              <div
                key={i}
                className="flex flex-wrap items-center justify-between gap-2 border-t border-line py-2"
              >
                <div>
                  <p>
                    {pattern.title} · {pattern.trace_ids.length}{" "}
                    {pattern.trace_ids.length === 1 ? "trace" : "traces"}
                  </p>
                  <p className="text-fg-muted">{pattern.reasons.join(" · ")}</p>
                </div>
                <button className="btn-ghost" disabled={pending} onClick={() => load(fromPattern(pattern))}>
                  Generate scenario
                </button>
              </div>
            ))}
          </div>
        )}
      </details>
    </section>
  );
}

function without<T>(data: Record<string, T>, name: string) {
  const next = { ...data };
  delete next[name];
  return next;
}

function NewName({ label, existing, add }: { label: string; existing: object; add: (name: string) => void }) {
  const [name, set] = useState("");
  const valid = key(name) && !Object.hasOwn(existing, name);
  return (
    <div>
      <div className="flex items-center gap-2">
        <input
          className="input min-w-0 flex-1"
          aria-label={label}
          placeholder={label}
          maxLength={64}
          value={name}
          onChange={(e) => set(e.target.value)}
        />
        <button
          className="btn-ghost"
          type="button"
          aria-label={"Add " + label}
          disabled={!valid}
          onClick={() => {
            add(name);
            set("");
          }}
        >
          + Add
        </button>
      </div>
      {name && !valid && (
        <p className="text-warn">Use a unique name with letters, numbers, underscores or hyphens.</p>
      )}
    </div>
  );
}

function Fields({ label, row, change }: { label: string; row: Row; change: (next: Row) => void }) {
  return (
    <fieldset className="min-w-0 space-y-2">
      <legend className="mb-1 font-medium">{label}</legend>
      {Object.entries(row).map(([field, value]) => (
        <div key={field} className="flex items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2">
            <span className="w-1/3 break-all">{field}</span>
            <input
              className="input min-w-0 flex-1"
              aria-label={label + " " + field}
              maxLength={160}
              value={value}
              onChange={(e) => change({ ...row, [field]: e.target.value })}
            />
          </label>
          <button
            type="button"
            className="btn-ghost"
            aria-label={"Remove " + label + " " + field}
            onClick={() => change(without(row, field))}
          >
            ×
          </button>
        </div>
      ))}
      {Object.keys(row).length < 16 && (
        <NewName label={label + " field"} existing={row} add={(name) => change({ ...row, [name]: "" })} />
      )}
    </fieldset>
  );
}

export function RuleEditor({
  fixture,
  name,
  update,
  apply,
}: {
  fixture: Fixture;
  name: string;
  update: (patch: Partial<Rule>) => void;
  apply: (next: Fixture) => void;
}) {
  const rule = fixture.rules[name];
  const tool = fixture.tools.find((t) => t.name === name)!;
  const ids = Object.entries(tool.parameters.properties).filter(([k, v]) => key(k) && v?.type === "string");
  return (
    <details className="text-xs">
      <summary className="cursor-pointer text-signal">Edit rule · {name}</summary>
      <div className="mt-3 space-y-4 rounded-lg bg-ink-900 p-3">
        <label className="block">
          Lookup parameter
          <select
            className="input mt-1 w-full"
            value={rule.key}
            onChange={(e) => update({ key: e.target.value })}
          >
            {ids.map(([id]) => (
              <option key={id}>{id}</option>
            ))}
          </select>
        </label>
        <p className="text-fg-muted">
          Every requirement must match. Remove all updates to make this a read-only tool.
        </p>
        <Fields label="Require" row={rule.when} change={(when) => update({ when })} />
        <Fields label="Set" row={rule.write} change={(write) => update({ write })} />
        {fixture.tools.length > 1 && (
          <button
            className="btn-ghost text-warn"
            onClick={() =>
              apply({
                ...fixture,
                tools: fixture.tools.filter((t) => t !== tool),
                rules: without(fixture.rules, name),
              })
            }
          >
            Remove {name} and reset replay
          </button>
        )}
      </div>
    </details>
  );
}

export function Records({ fixture, apply }: { fixture: Fixture; apply: (next: Fixture) => void }) {
  const { records, rules, tools } = fixture;
  const count = Object.keys(records).length;
  return (
    <details className="border-t border-line pt-3 text-xs">
      <summary className="cursor-pointer text-signal">
        Manage records and tools · {count} {count === 1 ? "record" : "records"}
      </summary>
      <div className="mt-3 space-y-4">
        {Object.entries(records).map(([id, row]) => (
          <div key={id} className="space-y-2 rounded-lg bg-ink-900 p-3">
            <Fields
              label={"Record " + id}
              row={row}
              change={(next) => apply({ ...fixture, records: { ...records, [id]: next } })}
            />
            {count > 1 && (
              <button
                className="btn-ghost text-warn"
                onClick={() => apply({ ...fixture, records: without(records, id) })}
              >
                Delete record {id}
              </button>
            )}
          </div>
        ))}
        {count < 20 && (
          <NewName
            label="Record ID"
            existing={records}
            add={(id) => apply({ ...fixture, records: { ...records, [id]: {} } })}
          />
        )}
        {tools.length < 12 && (
          <div>
            <p className="mb-2 text-fg-muted">
              New tools start denied and use a string record_id. Open Edit rule to define their behavior.
            </p>
            <NewName
              label="Tool name"
              existing={rules}
              add={(name) =>
                apply({
                  ...fixture,
                  tools: [...tools, makeTool(name, "record_id")],
                  rules: {
                    ...rules,
                    [name]: { key: "record_id", allow: false, when: {}, write: {}, fault: "none" },
                  },
                })
              }
            />
          </div>
        )}
      </div>
    </details>
  );
}
