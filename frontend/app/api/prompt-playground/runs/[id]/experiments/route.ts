import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function POST(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  return forward(req, `/api/prompt-playground/runs/${encodeURIComponent((await ctx.params).id)}/experiments`);
}
