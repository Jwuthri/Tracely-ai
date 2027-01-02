import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function DELETE(req: NextRequest, { params }: { params: Promise<{ agent: string }> }) {
  return forward(req, `/api/github-repositories/${encodeURIComponent((await params).agent)}`);
}
