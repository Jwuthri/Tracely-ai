import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

// Every seed of the audit as a `.zip` of Petri seed files. Bytes, so it cannot go through
// `forward` (which speaks JSON); the backend names the file.
const API = process.env.TRACELY_API ?? "http://localhost:8000";

type Ctx = { params: Promise<{ auditId: string }> };

export async function GET(_req: NextRequest, ctx: Ctx) {
  const { auditId } = await ctx.params;
  const r = await fetch(`${API}/api/audits/${encodeURIComponent(auditId)}/seeds/export`, {
    headers: await authHeaders(),
    cache: "no-store",
  });
  if (!r.ok || !r.body) {
    const data = await r.json().catch(() => ({ detail: `The server answered HTTP ${r.status}.` }));
    return NextResponse.json(data, { status: r.status });
  }
  return new NextResponse(r.body, {
    headers: {
      "content-type": "application/zip",
      "content-disposition": r.headers.get("content-disposition") ?? "attachment",
      "x-content-type-options": "nosniff",
      "cache-control": "no-store",
    },
  });
}
