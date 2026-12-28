import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export function POST(req: NextRequest) {
  return forward(req, "/api/project/llm-key/test");
}
