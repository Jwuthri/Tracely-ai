import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

export const GET = (req:NextRequest) => forward(req, "/api/inbox");
export const POST = (req:NextRequest) => forward(req, "/api/inbox");
