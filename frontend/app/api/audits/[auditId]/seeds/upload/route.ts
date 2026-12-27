import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

// Seed files (multipart field `files`) on their way to the audit. The body is piped through
// untouched: `forward` speaks JSON, and rebuilding the form here would buffer every file just to
// write the same boundary again. The backend caps the size as the body streams in.
const API = process.env.TRACELY_API ?? "http://localhost:8000";

type Ctx = { params: Promise<{ auditId: string }> };

export async function POST(req: NextRequest, ctx: Ctx) {
  const { auditId } = await ctx.params;
  const r = await fetch(`${API}/api/audits/${encodeURIComponent(auditId)}/seeds/upload`, {
    method: "POST",
    headers: {
      ...(await authHeaders()),
      "content-type": req.headers.get("content-type") ?? "multipart/form-data",
    },
    body: req.body,
    cache: "no-store",
    // @ts-expect-error — duplex is required by undici for streaming request bodies
    duplex: "half",
  });
  const data = await r.json().catch(() => ({ detail: `The server answered HTTP ${r.status}.` }));
  return NextResponse.json(data, { status: r.status });
}
