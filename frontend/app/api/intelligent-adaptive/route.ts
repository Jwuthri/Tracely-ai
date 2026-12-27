import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req: NextRequest) =>
  forward(req, "/api/intelligent-adaptive?" + new URLSearchParams({ run: req.nextUrl.searchParams.get("run") ?? "" }));
