import { NextRequest, NextResponse } from "next/server";
import { forward } from "@/app/lib/forward";

export function POST(req: NextRequest) {
  if (!req.headers.get("content-type")?.startsWith("application/json")) {
    return NextResponse.json({ detail: "Expected JSON" }, { status: 415 });
  }
  return forward(req, "/api/desktop");
}
