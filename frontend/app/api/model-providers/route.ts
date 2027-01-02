import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req: NextRequest) => forward(req, "/api/model-providers");
export const DELETE = (req: NextRequest) => forward(req, "/api/model-providers");
