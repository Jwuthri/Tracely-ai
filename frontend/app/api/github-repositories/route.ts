import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req: NextRequest) => forward(req, "/api/github-repositories");
export const POST = (req: NextRequest) => forward(req, "/api/github-repositories");
