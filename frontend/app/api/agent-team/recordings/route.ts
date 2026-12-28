import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";
export async function GET(req: NextRequest) {
  const response = await forward(req, "/api/agent-team/recordings");
  response.headers.set("Cache-Control", "private, no-store");
  return response;
}
