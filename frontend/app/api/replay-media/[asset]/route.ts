import { authHeaders } from "@/app/lib/auth";

export async function GET(req: Request, ctx: { params: Promise<{ asset: string }> }) {
  const { asset } = await ctx.params;
  if (!/^[a-f0-9]{64}$/.test(asset)) return new Response(null, { status: 404 });
  const headers = new Headers(await authHeaders());
  const range = req.headers.get("range");
  if (range) headers.set("range", range);
  const api = process.env.TRACELY_API ?? "http://localhost:8000";
  const res = await fetch(api + "/api/replay-media/" + asset, {
    headers,
    cache: "no-store",
    signal: req.signal,
  });
  const out = new Headers();
  for (const key of [
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "cache-control",
    "content-security-policy",
    "x-content-type-options",
  ]) {
    const value = res.headers.get(key);
    if (value) out.set(key, value);
  }
  return new Response(res.body, { status: res.status, headers: out });
}
