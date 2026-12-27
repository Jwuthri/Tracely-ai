import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function DELETE(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  return forward(req, "/api/experiment-keys/" + encodeURIComponent((await ctx.params).id));
}
