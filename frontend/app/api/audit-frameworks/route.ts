import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

// JSON for the panel, or `format=csv` as a file: text either way, so it is passed on as it is.
export async function GET(req: NextRequest) {
  const query = new URLSearchParams();
  for (const key of ["agent", "audit_id", "format"]) {
    const value = req.nextUrl.searchParams.get(key);
    if (value) query.set(key, value);
  }
  const r = await fetch(`${API}/api/audit-frameworks?${query}`, { headers: await authHeaders(), cache: "no-store" });
  const headers: Record<string, string> = {
    "content-type": r.headers.get("content-type") ?? "application/json",
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
  };
  const file = r.headers.get("content-disposition");
  if (file) headers["content-disposition"] = file;
  return new NextResponse(r.body, { status: r.status, headers });
}
