import { NextRequest, NextResponse } from "next/server";
import { forward } from "@/app/lib/forward";

type Ctx = { params: Promise<{ traceId: string }> };
export async function GET(req: NextRequest, ctx: Ctx) {
  const { traceId } = await ctx.params;
  if (!traceId || traceId === "." || traceId === ".." || traceId.includes("/"))
    return NextResponse.json({ detail: "Invalid trace ID." }, { status: 400 });
  return forward(req, `/api/twins/${encodeURIComponent(traceId)}`);
}
export const POST = GET;
