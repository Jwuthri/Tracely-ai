import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function GET(req: NextRequest, ctx: { params: Promise<{ runId: string }> }) {
  return forward(req, `/api/audit-runs/${encodeURIComponent((await ctx.params).runId)}`);
}
