import { authHeaders } from "@/app/lib/auth";

export async function GET() {
  const api = process.env.TRACELY_API ?? "http://localhost:8000";
  const response = await fetch(`${api}/api/agent/skills`, {
    headers: await authHeaders(), cache: "no-store",
  });
  if (!response.ok) return new Response("Skills unavailable", { status: response.status });
  return new Response(response.body, {
    headers: {
      "Content-Type": "application/zip",
      "Content-Disposition": 'attachment; filename="tracely-skills.zip"',
      "Cache-Control": "private, no-store",
    },
  });
}
