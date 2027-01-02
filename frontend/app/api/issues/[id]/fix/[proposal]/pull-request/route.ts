import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export async function POST(
  req: NextRequest,
  { params }: { params: Promise<{ id: string; proposal: string }> }
) {
  const { id, proposal } = await params;
  return forward(
    req,
    `/api/issues/${encodeURIComponent(id)}/fix/${encodeURIComponent(proposal)}/pull-request`
  );
}
