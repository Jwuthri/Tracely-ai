import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = async (req: NextRequest, ctx: {params: Promise<{rid:string; dimension:string}>}) => {
  const {rid, dimension} = await ctx.params;
  return forward(req, `/api/consensus/${encodeURIComponent(rid)}/${encodeURIComponent(dimension)}`);
};
export const POST = GET;
