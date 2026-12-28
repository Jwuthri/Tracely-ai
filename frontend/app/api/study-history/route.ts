import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";
export const GET = (req: NextRequest) => forward(req, "/api/study-history?agent="+encodeURIComponent(req.nextUrl.searchParams.get("agent")??""));
