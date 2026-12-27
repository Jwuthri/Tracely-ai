import { PageHeader } from "@/app/components/PageHeader";
import { RebuildButton } from "@/app/components/RebuildButton";
import { getJson, getLlmKeyConfigured, ApiError } from "@/app/lib/api";
import Legacy from "../clusters/page";
import { Rows } from "./Rows";
import type { Inbox } from "./types";
import "./issues.css";

const statuses = ["open", "new", "regressed", "trending", "resolved", "ignored", "all"];
const sorts = {
  priority: "Priority",
  growth: "24h growth",
  last: "Last seen",
  frequency: "Occurrences",
  reach: "Production reach",
  users: "Users",
  impact: "Failure share",
  severity: "Severity",
};
const options = (values: string[]) => Object.fromEntries(values.map((v) => [v, v]));
export default async function Issues({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const sp = await searchParams;
  const page = Math.max(1, Math.floor(Number(sp.page) || 1));
  const params = new URLSearchParams();
  for (const key of [
    "q",
    "env",
    "agent",
    "model",
    "version",
    "min_size",
    "days",
    "status",
    "sort",
    "direction",
  ]) {
    if (typeof sp[key] === "string" && sp[key]) params.set(key, sp[key]);
  }
  const status = statuses.includes(sp.status) ? sp.status : "open";
  params.set("status", status);
  params.set("direction", sp.direction === "asc" || sp.dir === "asc" ? "asc" : "desc");
  const days = [2, 7, 14, 30, 90, 365].includes(Number(sp.days)) ? Number(sp.days) : 30;
  params.set("days", String(days));
  if (!Object.hasOwn(sorts, sp.sort)) params.delete("sort");
  if (!/^[1-9][0-9]{0,8}$/.test(sp.min_size)) params.delete("min_size");
  const result = await getJson<Inbox>(`/api/issues?${params}&offset=${(page - 1) * 25}`).catch((e) => {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  });
  if (!result) return <Legacy searchParams={searchParams} />;
  const { agents, models, versions, envs, counts, total } = result;
  function href(tab: string, p = 1) {
    const q = new URLSearchParams(params);
    q.set("status", tab);
    if (p > 1) q.set("page", String(p));
    return "/issues?" + q;
  }
  function select(name: string, title: string, entries: Record<string, string>, fallback = "") {
    return (
      <select name={name} aria-label={title} defaultValue={params.get(name) || fallback}>
        {!fallback && <option value="">{title}</option>}
        {params.get(name) && !Object.hasOwn(entries, params.get(name)!) && (
          <option value={params.get(name)!}>{params.get(name)}</option>
        )}
        {Object.entries(entries).map(([k, v]) => (
          <option key={k} value={k}>
            {v}
          </option>
        ))}
      </select>
    );
  }
  const filters = [sp.env, sp.agent, sp.model, sp.version, Number(sp.min_size) > 1].filter(Boolean).length;
  const key = await getLlmKeyConfigured();
  return (
    <div className="issues space-y-5">
      <PageHeader
        title="Issues"
        docs="/product/clusters"
        description="Find recurring failures, investigate a trace and verify the fix."
      >
        {key ? (
          <RebuildButton />
        ) : (
          <a
            className="btn-ghost"
            href="/settings/llm"
            title="Add an OpenRouter key for severity, diagnosis and suggested fixes"
          >
            Enable AI analysis ↗
          </a>
        )}
      </PageHeader>
      <nav aria-label="Issue status" className="itabs">
        {statuses.map((t) => (
          <a key={t} href={href(t)} aria-current={t === status ? "page" : undefined}>
            {t}
            <span>{counts[t] || 0}</span>
          </a>
        ))}
      </nav>
      <form className="ifilters" key={params.toString()}>
        <input type="hidden" name="status" value={status} />
        <input
          className="isearch"
          type="search"
          name="q"
          aria-label="Search issues"
          placeholder="Search issues, tools, reasons or owners"
          defaultValue={sp.q}
        />
        {select(
          "days",
          "Time range",
          {
            "2": "Last 48 hours",
            "7": "Last 7 days",
            "14": "Last 14 days",
            "30": "Last 30 days",
            "90": "Last 90 days",
            "365": "Last year",
          },
          "30"
        )}
        {select("sort", "Sort by", sorts, "priority")}
        {select("direction", "Sort direction", { desc: "Highest first", asc: "Lowest first" }, "desc")}
        <button className="btn-ghost">Apply</button>
        <a className="ilink" href="/issues">
          Reset
        </a>
        <details className="w-full" open={filters > 0}>
          <summary>
            Filters {filters ? `(${filters})` : "· Agent, environment, model, version and minimum"}
          </summary>
          <div className="ifilters">
            {select("agent", "All agents", agents)}
            {select("env", "All environments", options(envs))}
            {select("model", "All models", options(models))}
            {select("version", "All versions", versions)}
            <label className="flex items-center gap-2">
              Min{" "}
              <input
                className="w-16"
                name="min_size"
                min={1}
                type="number"
                aria-label="Minimum occurrences"
                defaultValue={sp.min_size || 1}
              />
            </label>
          </div>
        </details>
      </form>
      <Rows key={href(status, page)} items={result.items} days={days} />
      <div className="flex flex-wrap justify-between gap-3 text-xs text-fg-muted">
        <span>{total ? `${(page - 1) * 25 + 1}–${Math.min(total, page * 25)} of ${total}` : "0"} issues</span>
        <div className="flex gap-5">
          {page > 1 && (
            <a href={href(status, page - 1)} className="ilink">
              ← Previous
            </a>
          )}
          {total > page * 25 && (
            <a className="ilink" href={href(status, page + 1)}>
              Next →
            </a>
          )}
        </div>
      </div>
      <details className="iexplain">
        <summary>How priority and reach work</summary>
        <p>
          Priority weighs severity, recurrence after resolution, production reach, growth, users and volume.
          The 24h column compares the last 24 hours with the previous 24. Trending requires at least three
          recent occurrences and an increase of at least two and 50%. New issues first appeared in the last 24
          hours.
        </p>
        <p>
          Reach counts affected production conversations once per agent, divided by all production
          conversations for the same period, model and version. A trace without a conversation ID counts as
          one conversation. Users counts distinct recorded user IDs. Failure share divides occurrences by all
          qualifying issue occurrences for that agent across statuses. Bars cover the selected period in 14
          equal intervals.
        </p>
      </details>
    </div>
  );
}
