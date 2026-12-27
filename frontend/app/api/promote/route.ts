import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function POST(req: NextRequest) {
  const { traceId } = await req.json();
  if (typeof traceId !== "string" || !/^[a-zA-Z0-9_-]+$/.test(traceId)) {
    return NextResponse.json({detail:"Invalid trace ID"}, {status:400});
  }
  const r = await fetch(`${API}/api/traces/${traceId}/promote`, {
    method: "POST",
    headers: await authHeaders(),
  });
  const data = await r.json();
  return NextResponse.json(data, { status: r.status });
}
