import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = async (req: NextRequest, ctx: { params: Promise<{ run: string }> }) =>
  forward(req, "/api/campaigns/" + encodeURIComponent((await ctx.params).run));
export const POST = GET;
