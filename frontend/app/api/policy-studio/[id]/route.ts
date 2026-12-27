import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = async (req: NextRequest, ctx: { params: Promise<{ id: string }> }) =>
  forward(req, "/api/policy-studio/" + encodeURIComponent((await ctx.params).id));
