import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";
export const GET = (req: NextRequest) => forward(req, "/api/shadow");
export const POST = GET;
