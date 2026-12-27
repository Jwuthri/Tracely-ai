import { NextRequest } from "next/server";
import { forward } from "@/app/lib/forward";

// Every seed of Petri's library ({id, tags, first_line}), for the picker that imports by id.
export const GET = (req: NextRequest) => forward(req, "/api/audits/library-seeds");
