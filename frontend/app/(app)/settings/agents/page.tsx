import { getAuthMode, getMe } from "@/app/lib/auth";
import { AgentSetup } from "./AgentSetup";

export const metadata = { title: "MCP & skills" };

export default async function AgentsPage() {
  const me = await getMe();
  const dev = getAuthMode() === "dev";
  return (
    <AgentSetup key={me?.project_id} dev={dev} devKey={dev ? me?.ingest_keys?.[0] : undefined}
      workspace={me?.project_name ?? undefined} api={process.env.NEXT_PUBLIC_TRACELY_PUBLIC_API || ""} />
  );
}
