import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

type Context = { params: Promise<{ id: string }> };

async function one(req: NextRequest, { params }: Context) {
  return forward(req, `/api/dashboards/${encodeURIComponent((await params).id)}`);
}

export { one as PUT, one as DELETE };
