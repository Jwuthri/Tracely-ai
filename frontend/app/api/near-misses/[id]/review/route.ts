import { NextRequest, NextResponse } from "next/server";
import { forward } from "@/app/lib/forward";

export async function POST(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  if (!/^[A-Za-z0-9_-]+$/.test(id))
    return NextResponse.json({ detail: "Invalid near miss ID." }, { status: 400 });
  return forward(req, `/api/near-misses/${id}/review`);
}
