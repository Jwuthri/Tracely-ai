import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function POST(req: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  return forward(req, `/api/issues/${encodeURIComponent((await params).id)}/fix/refresh`);
}
