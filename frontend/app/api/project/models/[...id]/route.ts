import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

// Remove an added model. OpenRouter ids hold a slash (`qwen/qwen3-32b`), hence the catch-all.
const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function DELETE(_req: NextRequest, { params }: { params: Promise<{ id: string[] }> }) {
  const { id } = await params;
  const path = id.map(encodeURIComponent).join("/");
  const r = await fetch(`${API}/api/project/models/${path}`, {
    method: "DELETE",
    headers: await authHeaders(),
    cache: "no-store",
  });
  return NextResponse.json(await r.json().catch(() => ({})), { status: r.status });
}
