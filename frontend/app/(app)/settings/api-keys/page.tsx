import { WatchLink } from "@/app/components/WatchLink";
import { ExperimentKeys } from "@/app/components/ExperimentKeys";
import { DocLink } from "@/app/components/DocLink";
import { IngestKeys } from "@/app/components/IngestKeys";
import { ModelProviders } from "@/app/components/ModelProviders";
import { LlmKeyPanel } from "@/app/components/LlmKeyPanel";
import { AssistantModelPanel } from "@/app/components/AssistantModelPanel";
import { ProjectModelsPanel } from "@/app/components/ProjectModelsPanel";
import { getAuthMode, getMe } from "@/app/lib/auth";

export default async function ApiKeysPage() {
  const me = await getMe();

  return (
    <div className="space-y-7">
      <header className="reveal">
        <div className="flex items-center gap-3"><h1 className="font-display text-[24px] font-extrabold tracking-tight">API keys</h1><DocLink path="/product/settings#api-keys" /><WatchLink /></div>
        <p className="mt-1.5 text-[14px] text-fg-muted">
          Manage credentials for traces, Python experiments and AI features. Treat keys like passwords.
        </p>
      </header>

      <IngestKeys key={"ingest-" + me?.project_id} dev={getAuthMode() === "dev"}
        canManage={me?.role === "OWNER" || me?.role === "ADMIN"} />

      <a href="/settings/agents" className="btn-ghost min-h-11">Connect MCP &amp; skills →</a>
      <ExperimentKeys key={me?.project_id} dev={getAuthMode() === "dev"} />
      <ModelProviders key={"providers-"+me?.project_id} />
      <LlmKeyPanel />
      <ProjectModelsPanel />
      <AssistantModelPanel />

      <section className="card p-5">
        <div className="mb-2 text-[13px] font-semibold text-fg">Send your first trace</div>
        <pre className="overflow-x-auto rounded-lg border border-line bg-ink-900 p-4 font-mono text-[12px] leading-relaxed text-fg-muted">
{`import tracely_sdk as tracely

tracely.init(
    endpoint="${process.env.NEXT_PUBLIC_TRACELY_PUBLIC_API ?? "https://your-tracely-host"}",
    api_key="<your-ingest-key>",
)`}
        </pre>
      </section>
    </div>
  );
}
