import { NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

// Only Setup polls this endpoint. Counts can include samples and the shell has no need
// to fetch keys, evaluator lists, gate runs or conversation content on every navigation.
export async function GET() {
  const headers = await authHeaders();
  if (!headers.Authorization) return NextResponse.json({}, { status: 401 });
  try {
    const response = await fetch(`${API}/api/onboarding/milestones`, {
      headers, cache: "no-store", signal: AbortSignal.timeout(8000),
    });
    if (!response.ok) return NextResponse.json({}, { status: response.status });
    const { project_id, items } = await response.json();
    if (Array.isArray(items)) {
      return NextResponse.json({ project_id, milestones: items }, { headers: { "Cache-Control": "private, no-store" } });
    }
  } catch {
    // Report unavailable separately from a workspace still waiting for its first trace.
  }
  return NextResponse.json({}, { status: 502 });
}
