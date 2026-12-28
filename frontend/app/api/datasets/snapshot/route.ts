import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";
export const GET = (req: NextRequest) => forward(req, "/api/datasets/snapshot" + req.nextUrl.search);
