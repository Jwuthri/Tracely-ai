import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";
import { sessionPath } from "@/app/lib/sessionPath";

// Browser proxy: per-row rolling summaries for a conversation's 3 table levels
// (conversation / per-trace / per-span).
const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function GET(_req: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const r = await fetch(
    `${API}${sessionPath(id, "/rolling-summary/by-level")}`,
    { headers: await authHeaders(), cache: "no-store" },
  );
  return NextResponse.json(await r.json(), { status: r.status });
}
