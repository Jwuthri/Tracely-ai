import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function POST(req: NextRequest, { params }: { params: Promise<{ caseId: string }> }) {
  const { caseId } = await params;
  const headers = await authHeaders();
  if (!headers.Authorization) return NextResponse.json({}, { status: 401 });
  const result = await fetch(`${API}/api/cases/${encodeURIComponent(caseId)}/recording`, {
    method: "POST",
    headers: { ...headers, "content-type": "application/json" },
    body: JSON.stringify(await req.json()),
    cache: "no-store",
  });
  return NextResponse.json(await result.json().catch(() => ({})), { status: result.status });
}
