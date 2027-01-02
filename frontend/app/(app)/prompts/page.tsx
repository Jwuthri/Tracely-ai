import Link from "next/link";
import { PythonCode } from "@/app/components/ExperimentTools";
import { PageHeader } from "@/app/components/PageHeader";
import { PromptLabels, VersionPicker } from "@/app/components/PromptTools";
import { TimeAgo } from "@/app/components/TimeAgo";
import { getJson } from "@/app/lib/api";
import {
  playgroundHref, promptHref, type PromptInfo, type PromptSnapshot, type PromptSummary,
} from "@/app/lib/prompts";

type Query = { name?: string; version?: string; against?: string };

export default async function Prompts({ searchParams }: { searchParams: Promise<Query> }) {
  const query = await searchParams;
  const prompts = await getJson<PromptSummary[]>("/api/prompts");
  const selected = prompts.find((p) => p.name === query.name) ?? prompts[0];
  return (
    <div className="space-y-5 text-sm">
      <PageHeader
        title="Prompts"
        docs="/prompts"
        description="Every version of the prompts your application fetches, and the label that decides which one is live."
      >
        <Link className="btn-primary" href="/prompts/playground">
          + New prompt
        </Link>
      </PageHeader>
      {selected ? (
        <div className="grid items-start gap-4 md:grid-cols-[230px_minmax(0,1fr)]">
          <nav aria-label="Prompts" className="card divide-y divide-line">
            {prompts.map((p) => (
              <Link
                key={p.name}
                href={promptHref(p.name)}
                aria-current={p === selected ? "page" : undefined}
                className={"block break-words p-4 " + (p === selected ? "text-signal" : "hover:text-signal")}
              >
                {p.name}
                <span className="mt-1 block text-xs text-fg-muted">
                  {p.labels.production ? `v${p.labels.production} in production` : "Not in production"} · latest v
                  {p.version}
                </span>
              </Link>
            ))}
          </nav>
          <Version prompt={selected} query={query.name === selected.name ? query : {}} />
        </div>
      ) : (
        <div className="card space-y-2 p-8 text-center">
          <h2 className="text-base font-semibold">No prompts yet</h2>
          <p className="text-fg-muted">
            Write one in the playground, or open a model call from a trace and save its messages.
          </p>
        </div>
      )}
    </div>
  );
}

/** A version number from the URL, or `fallback` when it names none that exists. */
function pick(value: string | undefined, newest: number, fallback: number) {
  const n = Number(value);
  return Number.isInteger(n) && n >= 1 && n <= newest ? n : fallback;
}

async function Version({ prompt, query }: { prompt: PromptSummary; query: Query }) {
  const { name } = prompt;
  const version = pick(query.version, prompt.version, prompt.labels.production ?? prompt.version);
  const against = pick(query.against, prompt.version, 0);
  const path = "/api/prompts/" + encodeURIComponent(name);
  const [shown, versions, diff] = await Promise.all([
    getJson<PromptSnapshot>(`${path}?version=${version}`),
    getJson<PromptInfo[]>(`${path}/versions`),
    against && against !== version
      ? getJson<{ lines: { kind: string; text: string }[] }>(`${path}/diff?before=${against}&after=${version}`)
      : null,
  ]);
  const settings = Object.entries(shown.settings);
  const traces = new URLSearchParams({ meta_key: "prompt_name", meta_value: name });
  return (
    <div className="min-w-0 space-y-4">
      <section className="card min-w-0 divide-y divide-line">
        <header className="flex flex-wrap items-center gap-2 p-4">
          <div className="mr-auto min-w-0">
            <h2 className="break-words text-lg font-semibold">
              {name} <span className="font-normal text-fg-muted">v{version}</span>
            </h2>
            <p className="break-words text-xs text-fg-muted">
              {shown.author} · <TimeAgo ts={shown.created_at} />
              {shown.note && ` · ${shown.note}`}
            </p>
          </div>
          <Link className="btn-ghost py-2" href={"/traces?" + traces}>
            Traces
          </Link>
          <Link className="btn-primary" href={playgroundHref(name, ...(diff ? [against, version] : [version]))}>
            {diff ? `Test v${against} and v${version}` : "Edit and test"}
          </Link>
        </header>
        <PromptLabels key={name + version} name={name} version={version} labels={prompt.labels} />
        <div className="flex flex-wrap items-center gap-2 p-4">
          <span className="text-fg-muted">Compare with</span>
          <VersionPicker name={name} version={version} against={against} newest={prompt.version} />
        </div>
        {diff ? (
          <pre className="overflow-x-auto p-4 font-mono text-xs leading-6" aria-label={`Changes from v${against} to v${version}`}>
            {diff.lines.map((l, i) => (
              <div
                key={i}
                className={
                  "whitespace-pre-wrap break-words px-2 " +
                  (l.kind === "added" ? "bg-ok/10 text-ok" : l.kind === "removed" ? "bg-fail/10 text-fail" : "text-fg-muted")
                }
              >
                {l.kind === "added" ? "+ " : l.kind === "removed" ? "− " : "  "}
                {l.text}
              </div>
            ))}
          </pre>
        ) : (
          <div className="space-y-4 p-4">
            <p className="text-xs text-fg-muted">
              {[shown.model || "No model saved", ...settings.map(([k, v]) => `${k} ${v}`)].join(" · ")}
              {shown.variables.length > 0 && ` · Variables: ${shown.variables.join(", ")}`}
            </p>
            {shown.messages.map((m, i) => (
              <div key={i} className="min-w-0">
                <p className="mb-1 text-xs text-fg-muted">{m.role}</p>
                <pre className="whitespace-pre-wrap break-words rounded-lg bg-ink-900 p-3 font-sans leading-relaxed">
                  {m.content}
                  {m.tool_calls && JSON.stringify(m.tool_calls, null, 2)}
                </pre>
              </div>
            ))}
            {shown.tools.length > 0 && (
              <details>
                <summary className="cursor-pointer text-fg-muted hover:text-fg">
                  {shown.tools.length} {shown.tools.length === 1 ? "tool" : "tools"}
                </summary>
                <pre className="mt-3 overflow-auto rounded-lg bg-ink-900 p-3 text-xs">
                  {JSON.stringify(shown.tools, null, 2)}
                </pre>
              </details>
            )}
          </div>
        )}
        <details className="p-4">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">Use in Python</summary>
          <div className="mt-3">
            <PythonCode
              code={`import tracely_sdk as tr

prompt = tr.get_prompt(${JSON.stringify(name)})  # the version labelled production
messages = prompt.compile(${shown.variables.map((v) => `${v}="..."`).join(", ")})

with tr.trace(**prompt.metadata):  # links the trace to this version
    ...  # call prompt.model with messages and **prompt.settings`}
            />
          </div>
        </details>
      </section>
      <section className="card divide-y divide-line">
        <h3 className="p-4 font-semibold">Versions</h3>
        {versions.map((v) => (
          <Link
            key={v.version}
            href={promptHref(name, v.version)}
            aria-current={v.version === version ? "true" : undefined}
            className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 hover:bg-ink-700/40 aria-[current=true]:bg-signal/5"
          >
            <span className="w-10 font-semibold tabular-nums">v{v.version}</span>
            <span className="min-w-0 flex-1 basis-48 break-words">
              {v.note || <span className="text-fg-faint">No note</span>}
              {v.labels.map((l) => (
                <span key={l} className="ml-2 rounded-md bg-signal/10 px-2 py-0.5 text-xs text-signal">
                  {l}
                </span>
              ))}
            </span>
            <span className="text-xs text-fg-muted">
              {v.author} · <TimeAgo ts={v.created_at} />
            </span>
          </Link>
        ))}
      </section>
    </div>
  );
}
