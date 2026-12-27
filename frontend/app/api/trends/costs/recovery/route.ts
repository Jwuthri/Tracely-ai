import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

async function recovery(req: Request) {
  const expected = req.headers.get("X-Expected-Project");
  if (!expected) return new Response(null, { status: 400 });
  let body;
  if (req.method === "POST") {
    const data = await req.json().catch(() => null);
    if (!data || !["preview", "apply"].includes(data.action)) return new Response(null, { status: 400 });
    body = JSON.stringify(data);
  }
  try {
    const res = await fetch(`${API}/api/trends/costs/recovery`, {
      method: req.method,
      headers: {
        ...(await authHeaders()),
        "X-Expected-Project": expected,
        "Content-Type": "application/json",
      },
      body,
      signal: AbortSignal.timeout(30000),
      cache: "no-store",
    });
    if (!res.ok) return new Response(null, { status: res.status });
    return Response.json(await res.json(), { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return new Response(null, { status: 502 });
  }
}

export { recovery as GET, recovery as POST };
