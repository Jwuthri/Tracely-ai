import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export function GET(req: NextRequest) {
  return forward(req, "/api/project/replay-storage");
}

export function PUT(req: NextRequest) {
  return forward(req, "/api/project/replay-storage");
}
