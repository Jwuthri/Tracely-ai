import type { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";
export const POST = (req: NextRequest) => forward(req, "/api/prompt-playground/estimate");
