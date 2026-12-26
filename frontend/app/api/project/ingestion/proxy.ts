import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

// Require an explicit project assertion on browser requests. The server still resolves
// membership from its own credentials. Never forward a caller's URL, cookies or API key.
export async function proxy(req: Request, method: "GET" | "PUT" | "POST") {
  const expected = req.headers.get("X-Expected-Project");
  if (!expected) return new Response(null, { status: 400 });
  try {
    const res = await fetch(`${API}/api/project/ingestion${method === "POST" ? "/check" : ""}`, {
      method,
      headers: {
        ...(await authHeaders()),
        "X-Expected-Project": expected,
        "Content-Type": "application/json",
      },
      body: method === "PUT" ? JSON.stringify(await req.json()) : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(22000),
    });
    if (!res.ok) return new Response(null, { status: res.status });
    return Response.json(await res.json(), { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return new Response(null, { status: 502 });
  }
}
