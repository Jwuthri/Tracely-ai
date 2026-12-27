import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

type Ctx = { params: Promise<{ rolloutId: string }> };

export const GET = async (req: NextRequest, ctx: Ctx) =>
  forward(req, `/api/audit-rollouts/${encodeURIComponent((await ctx.params).rolloutId)}/investigation`);
export const PATCH = GET;
export const POST = GET;
