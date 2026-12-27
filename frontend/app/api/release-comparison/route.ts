import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req: NextRequest) =>
  forward(req, "/api/release-comparison?" + new URLSearchParams({ baseline: req.nextUrl.searchParams.get("baseline") ?? "", candidate: req.nextUrl.searchParams.get("candidate") ?? "" }));
