import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

type Context = { params: Promise<{ id: string }> };
const run = async (req: NextRequest, { params }: Context) =>
  forward(req, `/api/issues/${encodeURIComponent((await params).id)}/fix`);

export const GET = run;
export const POST = run;
