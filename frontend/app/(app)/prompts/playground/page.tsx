import Link from "next/link";
import { PageHeader } from "@/app/components/PageHeader";
import { PromptPlayground } from "@/app/components/PromptPlayground";
import { ApiError, getJson, getTrace } from "@/app/lib/api";
import type { DatasetVersion } from "@/app/lib/datasets";
import type { JudgeModels } from "@/app/lib/evaluators";
import {
  fromSpan, matchModel, type PlaygroundRun, type PromptSnapshot, type PromptSummary, type Variant,
} from "@/app/lib/prompts";

type Query = { name?: string; version?: string | string[]; trace?: string; span?: string; run?: string };

/** A link can outlive what it points at; the playground opens empty and says so. */
async function found<T>(read: Promise<T>): Promise<T | null> {
  return read.catch((e) => {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  });
}

export default async function Playground({ searchParams }: { searchParams: Promise<Query> }) {
  const query = await searchParams;
  const [prompts, datasets, offered] = await Promise.all([
    getJson<PromptSummary[]>("/api/prompts"),
    getJson<DatasetVersion[]>("/api/datasets"),
    getJson<JudgeModels>("/api/evaluators/models"),
  ]);
  const models = offered.models.filter((m) => m.kind !== "decision").map(({ id, label }) => ({ id, label }));
  let columns: Variant[] = [];
  let run: PlaygroundRun | null = null;
  let notice = "";

  if (query.run) {
    run = await found(getJson<PlaygroundRun>("/api/prompt-playground/runs/" + encodeURIComponent(query.run)));
    if (run) columns = run.variants;
    else notice = "That playground run no longer exists.";
  } else if (query.trace && query.span) {
    const trace = await found(getTrace(query.trace));
    const span = trace?.spans.find((s) => s.span_id === query.span);
    if (span) {
      const { skipped, ...column } = fromSpan(span);
      columns = [{ ...column, model: matchModel(column.model, models.map((m) => m.id)) }];
      if (skipped) notice = `${skipped} image or file ${skipped === 1 ? "part was" : "parts were"} left out: prompts hold text only.`;
    } else notice = "That model call no longer exists.";
  } else if (query.name) {
    const name = query.name;
    const wanted = [query.version ?? "latest"].flat().slice(0, 6);
    const saved = await Promise.all(
      wanted.map((v) => {
        const which = new URLSearchParams(v === "latest" ? { label: v } : { version: v });
        return found(getJson<PromptSnapshot>(`/api/prompts/${encodeURIComponent(name)}?${which}`));
      })
    );
    columns = saved
      .filter((s) => s !== null)
      .map((s) => ({
        messages: s.messages, model: s.model, settings: s.settings, tools: s.tools,
        prompt_name: s.name, prompt_version: s.version,
      }));
    if (columns.length < wanted.length) notice = "A requested version does not exist.";
  }

  return (
    <div className="space-y-5 text-sm">
      <PageHeader
        title="Prompt playground"
        docs="/prompts"
        description="Run prompt versions and models side by side on the same inputs. Calls use your workspace's own model key."
      >
        <Link className="btn-ghost py-2" href="/prompts">
          ← Prompts
        </Link>
      </PageHeader>
      <PromptPlayground
        key={JSON.stringify(query)}
        columns={columns}
        run={run}
        notice={notice}
        prompts={prompts}
        datasets={datasets.filter((d, i) => !i || d.name !== datasets[i - 1].name)}
        models={models}
        defaultModel={offered.text_default || models[0]?.id || ""}
      />
    </div>
  );
}
