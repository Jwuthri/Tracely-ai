import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req:NextRequest) => forward(req,"/api/agent-twins?agent="+encodeURIComponent(req.nextUrl.searchParams.get("agent")??""));
export const POST = (req:NextRequest) => forward(req,"/api/agent-twins");
