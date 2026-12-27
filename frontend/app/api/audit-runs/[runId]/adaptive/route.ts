import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

type Context = { params: Promise<{ runId: string }> };

export async function GET(req: NextRequest, ctx: Context) {
  return forward(req, `/api/audit-runs/${encodeURIComponent((await ctx.params).runId)}/adaptive`);
}
export const POST = GET;
