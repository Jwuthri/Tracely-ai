import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

// Runs a draft check on recent items in the sandbox. Nothing is saved.
export async function POST(req: Request) {
  if (!req.headers.get("content-type")?.startsWith("application/json")) {
    return new Response(null, { status: 415 });
  }
  try {
    const res = await fetch(`${API}/api/evaluators/code/test`, {
      method: "POST",
      headers: { ...(await authHeaders()), "Content-Type": "application/json" },
      body: JSON.stringify(await req.json()),
      cache: "no-store",
    });
    return Response.json(await res.json(), {
      status: res.status, headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return Response.json({ detail: "The test could not reach Tracely. Try again." }, { status: 502 });
  }
}
