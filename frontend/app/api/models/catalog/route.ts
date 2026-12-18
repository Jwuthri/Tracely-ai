import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

// Search OpenRouter's public model catalog through the backend, which caches it for an hour.
// Only the search words travel: `q`, `modality`, `limit`.
const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function GET(req: NextRequest) {
  const qs = new URLSearchParams();
  for (const k of ["q", "modality", "limit"]) {
    const v = req.nextUrl.searchParams.get(k);
    if (v) qs.set(k, v);
  }
  const r = await fetch(`${API}/api/models/catalog?${qs}`, { headers: await authHeaders(), cache: "no-store" });
  return NextResponse.json(await r.json().catch(() => ({})), { status: r.status });
}
