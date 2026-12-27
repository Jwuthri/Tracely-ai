import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function PUT(req: Request) {
  const expected = req.headers.get("X-Expected-Project");
  if (!expected) return new Response(null, { status: 400 });
  const body = await req.json().catch(() => null);
  if (!body || typeof body.model !== "string" || !Object.hasOwn(body, "rates")) return new Response(null, { status: 400 });
  try {
    const res = await fetch(`${API}/api/trends/costs/price`, {
      method: "PUT",
      headers: {
        ...(await authHeaders()),
        "X-Expected-Project": expected,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ model: body.model, rates: body.rates }),
      signal: AbortSignal.timeout(15000),
      cache: "no-store",
    });
    if (!res.ok) return new Response(null, { status: res.status });
    return Response.json(await res.json(), { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return new Response(null, { status: 502 });
  }
}
