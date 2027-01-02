import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function GET(req: NextRequest, ctx: { params: Promise<{ name: string }> }) {
  return forward(req, `/api/prompts/${encodeURIComponent((await ctx.params).name)}${req.nextUrl.search}`);
}
