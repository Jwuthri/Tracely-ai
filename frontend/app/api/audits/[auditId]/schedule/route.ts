import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

async function schedule(req: NextRequest, ctx: { params: Promise<{ auditId: string }> }) {
  return forward(req, `/api/audits/${encodeURIComponent((await ctx.params).auditId)}/schedule`);
}

export { schedule as GET, schedule as PUT, schedule as DELETE };
