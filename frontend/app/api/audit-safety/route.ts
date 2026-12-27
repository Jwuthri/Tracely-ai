import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req: NextRequest) =>
  forward(req, "/api/audit-safety?" + new URLSearchParams({ agent: req.nextUrl.searchParams.get("agent") ?? "" }));
