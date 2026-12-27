import { authHeaders } from "@/app/lib/auth";
import type { NextRequest } from "next/server";

const api = process.env.TRACELY_API ?? "http://localhost:8000";

export async function GET(req: NextRequest, ctx: { params: Promise<{ kind: string; id: string }> }) {
  const { kind, id } = await ctx.params;
  const resource =
    kind === "audit" ? "audit-runs" : kind === "gate" ? "gates" : kind === "python" ? "experiments" : null;
  if (!resource || !/^[\w-]+$/.test(id)) return new Response(null, { status: 404 });
  const options = { headers: await authHeaders(), cache: "no-store" as const, signal: req.signal };
  const path = api + "/api/" + resource + "/" + id;
  const response = await fetch(path, options);
  if (!response.ok) return new Response(null, { status: response.status });
  const headers = {
    "Cache-Control": "private, no-store",
    "Content-Type": "application/json",
    "Content-Disposition": 'attachment; filename="' + kind + "-" + id + '.json"',
  };
  if (kind !== "python") return new Response(response.body, { headers });
  // Freeze the export boundary at the first read, even while new results arrive.
  const { results, ...snapshot } = await response.json();
  let offset = results.length;
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            JSON.stringify(snapshot).slice(0, -1) +
              ',"results":[' +
              results.map((r: unknown) => JSON.stringify(r)).join(",")
          )
        );
      },
      async pull(controller) {
        if (offset >= snapshot.done) {
          controller.enqueue(encoder.encode("]}"));
          controller.close();
          return;
        }
        const r = await fetch(
          path + "?offset=" + offset + "&limit=" + Math.min(100, snapshot.done - offset),
          options
        );
        if (!r.ok) throw Error("Could not finish export");
        const next = (await r.json()).results;
        if (!next.length) throw Error("Incomplete export");
        controller.enqueue(encoder.encode("," + next.map((x: unknown) => JSON.stringify(x)).join(",")));
        offset += next.length;
      },
    }),
    { headers }
  );
}
