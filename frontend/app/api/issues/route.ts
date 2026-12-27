import { NextRequest, NextResponse } from "next/server";
import { authHeaders } from "@/app/lib/auth";

export async function POST(request: NextRequest) {
  const { id, action, value, traces } = await request.json();
  if (typeof id !== "string" || !/^[\w-]+$/.test(id)) {
    return NextResponse.json({ detail: "Invalid issue" }, { status: 400 });
  }
  const base = process.env.TRACELY_API ?? "http://localhost:8000";
  const response = await fetch(`${base}/api/issues/${id}`, {
    method: "POST",
    headers: { ...(await authHeaders()), "Content-Type": "application/json" },
    body: JSON.stringify({ action, value, traces }),
  });
  return NextResponse.json(await response.json().catch(() => ({ detail: "Could not update this issue." })), {
    status: response.status,
  });
}
