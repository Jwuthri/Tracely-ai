import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function PATCH(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const expected = req.headers.get("X-Expected-Project");
  const body = await req.json().catch(() => null);
  if (!expected || !/^[a-f0-9-]{36}$/i.test(id) || !body) return new Response(null, { status: 400 });
  try {
    const response = await fetch(`${API}/api/incidents/${id}`, {
      method: "PATCH",
      headers: { ...(await authHeaders()), "X-Expected-Project": expected, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(15000),
      cache: "no-store",
    });
    return Response.json(await response.json(), { status: response.status, headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return new Response(null, { status: 502 });
  }
}
