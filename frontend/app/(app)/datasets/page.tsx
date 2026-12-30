import { DatasetEditor, DatasetVersions } from "@/app/components/DatasetEditor";
import Link from "next/link";
import { getJson } from "@/app/lib/api";
import { show, type DatasetVersion, type Example } from "@/app/lib/datasets";
import { PageHeader } from "@/app/components/PageHeader";
import { PythonCode } from "@/app/components/ExperimentTools";

type Snapshot = DatasetVersion & { pending?: number; rows: Example[] };
const PAGE = 20;
function url(v: DatasetVersion, extra: Record<string, string> = {}) {
  return "/datasets?" + new URLSearchParams({ name: v.name, version: String(v.version), ...extra });
}
function snapshot(v: DatasetVersion, range: Record<string, string> = {}) {
  return getJson<Snapshot>(
    "/api/datasets/snapshot?" + new URLSearchParams({ name: v.name, version: String(v.version), ...range })
  );
}
export default async function Datasets({
  searchParams,
}: {
  searchParams: Promise<{ name?: string; version?: string; page?: string; new?: string; edit?: string }>;
}) {
  const query = await searchParams;
  const versions = await getJson<DatasetVersion[]>("/api/datasets");
  const names = versions.filter((v, i) => !i || v.name !== versions[i - 1].name);
  const selected =
    versions.find((v) => v.name === query.name && (!query.version || String(v.version) === query.version)) ||
    versions[0];
  const creating = !selected || !!query.new;
  const latest = names.find((v) => v.name === selected?.name);
  const editing = !creating && !!query.edit && selected === latest;
  return (
    <div className="space-y-5 text-sm">
      <PageHeader
        title={creating && selected ? "New dataset" : editing ? "Edit dataset" : "Datasets"}
        docs="/experiments"
        description="Saved examples to test every model, prompt or agent change against."
      >
        {!creating && !editing && (
          <div className="flex flex-wrap items-center gap-2">
            <Link className="btn-ghost py-2" href="/experiments">
              Experiments →
            </Link>
            <Link className="btn-primary" href="/datasets?new=1">
              + New dataset
            </Link>
          </div>
        )}
      </PageHeader>
      {creating ? (
        <>
          <DatasetEditor key="new" cancel={selected && "/datasets"} />
          <details className="text-fg-muted">
            <summary className="cursor-pointer hover:text-fg">Or save one from Python</summary>
            <p className="my-3">Use a workspace key with Read and Publish.</p>
            <PythonCode
              code={`import tracely_sdk as tr

data = tr.dataset("support", [{"input": " Refund ", "expected": "refund"}])
# Or use tr.dataset("support.csv") or tr.dataset("support.jsonl")
saved = data.save()
print(saved.version)`}
            />
          </details>
        </>
      ) : editing ? (
        <DatasetEditor
          key={selected.digest}
          source={selected.name}
          version={selected.version}
          initial={(await snapshot(selected)).rows}
          cancel={url(selected)}
        />
      ) : (
        <Saved names={names} selected={selected} latest={latest!} page={parseInt(query.page || "1") || 1} />
      )}
    </div>
  );
}

async function Saved({
  names,
  selected,
  latest,
  page: wanted,
}: {
  names: DatasetVersion[];
  selected: DatasetVersion;
  latest: DatasetVersion;
  page: number;
}) {
  const page = Math.max(1, Math.min(Math.ceil(selected.size / PAGE), wanted));
  const { rows, pending } = await snapshot(selected, {
    offset: String((page - 1) * PAGE),
    limit: String(PAGE),
  });
  return (
    <div className="grid items-start gap-4 md:grid-cols-[230px_minmax(0,1fr)]">
      <nav aria-label="Saved datasets" className="card divide-y divide-line">
        {names.map((v) => (
          <Link
            key={v.name}
            href={url(v)}
            aria-current={v.name === selected.name ? "page" : undefined}
            className={"block break-words p-4 " + (v.name === selected.name ? "text-signal" : "hover:text-signal")}
          >
            {v.name}
            <span className="mt-1 block text-xs text-fg-muted">
              {v.size} {v.size === 1 ? "example" : "examples"}
            </span>
          </Link>
        ))}
      </nav>
      <section className="card min-w-0 divide-y divide-line">
        <header className="flex flex-wrap items-center gap-2 p-4">
          <div className="mr-auto min-w-0">
            <h2 className="break-words text-lg font-semibold">{selected.name}</h2>
            <p className="text-xs text-fg-muted" title={"Digest " + selected.digest}>
              v{selected.version} · saved {selected.created_at.slice(0, 10)}
              {pending ? ` · ${pending} pending review` : ""}
            </p>
          </div>
          <DatasetVersions
            key={selected.name + selected.version}
            name={selected.name}
            version={selected.version}
            latest={latest.version}
          />
          {selected === latest ? (
            <Link className="btn-primary" href={url(selected, { edit: "1" })}>
              Edit
            </Link>
          ) : (
            <Link className="btn-ghost py-2" href={url(latest)}>
              Go to latest to edit
            </Link>
          )}
        </header>
        <div className="hidden gap-3 px-4 py-2 pl-12 text-xs text-fg-muted sm:grid sm:grid-cols-2">
          <span>Input</span>
          <span>Expected answer</span>
        </div>
        {rows.map((row, i) => {
          const tags = [row.category, row.split, row.review, row.note].filter(Boolean).join(" · ");
          return (
            <div key={i} className="flex gap-3 p-4">
              <span className="w-5 shrink-0 text-right text-xs leading-5 text-fg-faint">
                {(page - 1) * PAGE + i + 1}
              </span>
              <div className="grid min-w-0 flex-1 gap-3 sm:grid-cols-2">
                <p className="min-w-0 whitespace-pre-wrap break-words">{show(row.input)}</p>
                <p className="min-w-0 whitespace-pre-wrap break-words text-fg-muted">
                  {row.expected === null ? "—" : show(row.expected)}
                </p>
                {tags && <p className="break-words text-xs text-fg-faint sm:col-span-2">{tags}</p>}
              </div>
            </div>
          );
        })}
        {selected.size > PAGE && (
          <footer className="flex gap-4 p-4 text-signal">
            {page > 1 && <Link href={url(selected, { page: String(page - 1) })}>← Previous</Link>}
            {page * PAGE < selected.size && <Link href={url(selected, { page: String(page + 1) })}>Next →</Link>}
          </footer>
        )}
        <details className="p-4">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">Use in Python</summary>
          <div className="mt-3">
            <PythonCode
              code={`import tracely_sdk as tr\ndata = tr.dataset(${JSON.stringify(
                selected.name
              )}, version=${selected.version})
# Use data.ready() to exclude pending and rejected rows`}
            />
          </div>
        </details>
      </section>
    </div>
  );
}
