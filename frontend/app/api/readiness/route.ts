import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req: NextRequest) => forward(req, "/api/readiness" + req.nextUrl.search);
export const PUT = (req: NextRequest) => forward(req, "/api/readiness");
