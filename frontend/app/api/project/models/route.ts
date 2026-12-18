import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

// The models this workspace added from OpenRouter's catalog. Same proxy shape as
// assistant-model: the browser never sees TRACELY_KEY/TRACELY_API.
const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function GET() {
  const r = await fetch(`${API}/api/project/models`, { headers: await authHeaders(), cache: "no-store" });
  return NextResponse.json(await r.json().catch(() => ({})), { status: r.status });
}

export async function POST(req: NextRequest) {
  const r = await fetch(`${API}/api/project/models`, {
    method: "POST",
    headers: { ...(await authHeaders()), "Content-Type": "application/json" },
    body: JSON.stringify(await req.json().catch(() => ({}))),
    cache: "no-store",
  });
  return NextResponse.json(await r.json().catch(() => ({})), { status: r.status });
}
