import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

async function label(req: NextRequest, ctx: { params: Promise<{ name: string; label: string }> }) {
  const { name, label } = await ctx.params;
  return forward(req, `/api/prompts/${encodeURIComponent(name)}/labels/${encodeURIComponent(label)}`);
}
export { label as PUT, label as DELETE };
