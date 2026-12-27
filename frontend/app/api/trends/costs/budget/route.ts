import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function PUT(req: Request) {
  const expected = req.headers.get("X-Expected-Project");
  if (!expected) return new Response(null, { status: 400 });
  const body = await req.json().catch(() => null);
  if (!body || !Object.hasOwn(body, "budget_cents")) return new Response(null, { status: 400 });
  try {
    const res = await fetch(`${API}/api/trends/costs/budget`, {
      method: "PUT",
      headers: {
        ...(await authHeaders()),
        "X-Expected-Project": expected,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ budget_cents: body.budget_cents }),
      signal: AbortSignal.timeout(15000),
      cache: "no-store",
    });
    if (!res.ok) return new Response(null, { status: res.status });
    return Response.json(await res.json(), { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return new Response(null, { status: 502 });
  }
}
