import { getAuthMode, getMe } from "@/app/lib/auth";
import { AgentSetup } from "./AgentSetup";

export const metadata = { title: "MCP & skills" };

export default async function AgentsPage() {
  const me = await getMe();
  const dev = getAuthMode() === "dev";
  // Only the published development key. A custom TRACELY_KEY stays on the server.
  const seeded = (process.env.TRACELY_KEY ?? "tracely_dev_key") === "tracely_dev_key";
  return (
    <AgentSetup key={me?.project_id} dev={dev} devKey={dev && seeded ? "tracely_dev_key" : undefined}
      workspace={me?.project_name ?? undefined} api={process.env.NEXT_PUBLIC_TRACELY_PUBLIC_API || ""} />
  );
}
