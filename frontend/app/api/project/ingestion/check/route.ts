import { proxy } from "../proxy";

export const POST = (req: Request) => proxy(req, "POST");
