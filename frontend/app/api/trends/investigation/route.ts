import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

export async function GET(req: Request) {
  const project = req.headers.get("X-Expected-Project");
  if (!project) return new Response(null, { status: 400 });
  const url = new URL("/api/trends/investigation", API);
  const params = new URL(req.url).searchParams;
  for (const key of ["start", "end", "metric"]) url.searchParams.set(key, params.get(key) ?? "");
  if (params.has("offset")) url.searchParams.set("offset", params.get("offset")!);
  try {
    const res = await fetch(url, {
      headers: { ...(await authHeaders()), "X-Expected-Project": project },
      signal: AbortSignal.any([req.signal, AbortSignal.timeout(15000)]),
      cache: "no-store",
    });
    if (!res.ok) return new Response(null, { status: res.status });
    return Response.json(await res.json(), { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return new Response(null, { status: 502 });
  }
}
