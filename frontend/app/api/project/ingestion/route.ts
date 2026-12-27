import { proxy } from "./proxy";

export const GET = (req: Request) => proxy(req, "GET");
export const PUT = (req: Request) => proxy(req, "PUT");
