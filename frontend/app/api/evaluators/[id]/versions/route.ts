import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function GET(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { id } = await ctx.params;
  const url = new URL(`${API}/api/evaluators/${encodeURIComponent(id)}/versions`);
  const before = req.nextUrl.searchParams.get("before");
  if (before) url.searchParams.set("before", before);
  const response = await fetch(url, { headers: await authHeaders(), cache: "no-store" });
  return NextResponse.json(await response.json(), {
    status: response.status, headers: { "Cache-Control": "private, no-store" },
  });
}
