import {NextRequest} from "next/server";
import {forward} from "@/app/lib/forward";

export const GET = (req: NextRequest) => forward(req, "/api/scenario-library" + req.nextUrl.search);
export const POST = (req: NextRequest) => forward(req, "/api/scenario-library");
