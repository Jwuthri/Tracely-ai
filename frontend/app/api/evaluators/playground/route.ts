import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function POST(req: Request) {
  if (!req.headers.get("content-type")?.startsWith("application/json")) {
    return new Response(null, { status: 415 });
  }
  try {
    const response = await fetch(`${API}/api/evaluators/playground`, {
      method: "POST",
      headers: { ...(await authHeaders()), "Content-Type": "application/json" },
      body: JSON.stringify(await req.json()),
      cache: "no-store",
    });
    return Response.json(await response.json(), {
      status: response.status, headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return Response.json({ detail: "The playground could not reach the evaluation service." }, { status: 502 });
  }
}
