import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function GET(req: NextRequest, ctx: { params: Promise<{ auditId: string; sweepId: string }> }) {
  const { auditId, sweepId } = await ctx.params;
  return forward(req, `/api/audits/${encodeURIComponent(auditId)}/sweeps/${encodeURIComponent(sweepId)}`);
}
