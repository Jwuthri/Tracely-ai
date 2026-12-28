import { DatasetEditor } from "@/app/components/DatasetEditor";
import Link from "next/link";
import { getJson } from "@/app/lib/api";
import { PageHeader } from "@/app/components/PageHeader";
import { PythonCode } from "@/app/components/ExperimentTools";

type Version = { name: string; version: number; size: number; created_at: string; digest: string };
type Snapshot = Version & {
  pending?: number;
  rows: {
    input: unknown;
    expected: unknown;
    category?: string;
    split?: string;
    review?: string;
    note?: string;
  }[];
};
function url(v: Version, page = 1) {
  return "/datasets?" + new URLSearchParams({ name: v.name, version: String(v.version), page: String(page) });
}
function show(value: unknown) {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}
export default async function Datasets({
  searchParams,
}: {
  searchParams: Promise<{ name?: string; version?: string; page?: string }>;
}) {
  const query = await searchParams;
  const versions = await getJson<Version[]>("/api/datasets");
  const names = versions.filter((v, i) => !i || v.name !== versions[i - 1].name);
  const selected =
    versions.find((v) => v.name === query.name && (!query.version || String(v.version) === query.version)) ||
    versions[0];
  const page = Math.max(1, Math.min(Math.ceil((selected?.size || 1) / 20), parseInt(query.page || "1") || 1));
  const snapshot = selected
    ? await getJson<Snapshot>(
        "/api/datasets/snapshot?" +
          new URLSearchParams({
            name: selected.name,
            version: String(selected.version),
            offset: String((page - 1) * 20),
            limit: "20",
          })
      )
    : null;
  return (
    <div className="space-y-5 text-sm">
      <PageHeader
        title="Datasets"
        docs="/experiments"
        description="Pin the same examples across model, prompt and agent changes."
      >
        <Link className="btn-ghost" href="/experiments">
          Experiments →
        </Link>
      </PageHeader>
      <DatasetEditor key={selected?.digest || "empty"} />
      <details className="card p-4" open={!selected || undefined}>
        <summary className="cursor-pointer text-signal">Save a dataset from Python</summary>
        <p className="my-3 text-fg-muted">
          Use a workspace key with Read and Publish. Saving uploads the inputs and expected answers. Review
          sensitive text first.
        </p>
        <PythonCode
          code={`import tracely_sdk as tr

data = tr.dataset("support", [{"input": " Refund ", "expected": "refund"}])
# Or use tr.dataset("support.csv") or tr.dataset("support.jsonl")
saved = data.save()
print(saved.version)`}
        />
      </details>
      {snapshot && (
        <div className="grid items-start gap-4 md:grid-cols-[230px_minmax(0,1fr)]">
          <nav aria-label="Saved datasets" className="card divide-y divide-line">
            {names.map((v) => (
              <Link
                key={v.name}
                href={url(v)}
                className={"block break-words p-4 " + (v.name === selected.name ? "text-signal" : "")}
              >
                {v.name}
                <span className="mt-1 block text-xs text-fg-muted">
                  {v.size} examples · v{v.version}
                </span>
              </Link>
            ))}
          </nav>
          <section className="card min-w-0 divide-y divide-line group/editor">
            <header className="space-y-3 p-4">
              <h2 className="break-words text-lg font-semibold">
                {selected.name} · v{selected.version}
              </h2>
              <p className="text-xs text-fg-muted">
                {selected.size} examples{" "}
                {snapshot.pending ? "· " + snapshot.pending + " pending review " : ""}· Saved{" "}
                {selected.created_at.slice(0, 10)} · {selected.digest.slice(0, 12)}
              </p>
              <div className="flex flex-wrap gap-2">
                {versions
                  .filter((v) => v.name === selected.name)
                  .map((v) => (
                    <Link
                      key={v.version}
                      className={v === selected ? "btn-primary" : "btn-ghost"}
                      href={url(v)}
                    >
                      v{v.version}
                    </Link>
                  ))}
              </div>
              <DatasetEditor
                key={selected.name + selected.version}
                source={selected.name}
                version={selected.version}
                latest={names.find((v) => v.name === selected.name)!.version}
              />
              <div className="group-has-[form]/editor:hidden">
                <PythonCode
                  code={`import tracely_sdk as tr\ndata = tr.dataset(${JSON.stringify(
                    selected.name
                  )}, version=${selected.version})
# Use data.ready() to exclude pending and rejected rows`}
                />
              </div>
            </header>
            {snapshot.rows.map((row, i) => (
              <div key={i} className="grid gap-3 p-4 sm:grid-cols-2 group-has-[form]/editor:hidden">
                {(row.category || row.split || row.review || row.note) && (
                  <p className="text-xs text-signal break-words sm:col-span-2">
                    {[row.category, row.split, row.review, row.note].filter(Boolean).join(" · ")}
                  </p>
                )}
                {[row.input, row.expected].map((value, j) => (
                  <div key={j} className="min-w-0">
                    <p className="mb-1 text-xs text-fg-muted">
                      {j ? "Expected" : "#" + ((page - 1) * 20 + i + 1) + " · Input"}
                    </p>
                    <p className="whitespace-pre-wrap break-words">{show(value)}</p>
                  </div>
                ))}
              </div>
            ))}
            <footer className="flex gap-4 p-4 text-signal group-has-[form]/editor:hidden">
              {page > 1 && <Link href={url(selected, page - 1)}>← Previous</Link>}
              {page * 20 < selected.size && <Link href={url(selected, page + 1)}>Next →</Link>}
            </footer>
          </section>
        </div>
      )}
    </div>
  );
}
