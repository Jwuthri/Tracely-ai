import { authHeaders } from "@/app/lib/auth";

const API = process.env.TRACELY_API ?? "http://localhost:8000";

// Whether code evaluators can run on this deployment.
export async function GET() {
  try {
    const res = await fetch(`${API}/api/evaluators/code`, { headers: await authHeaders(), cache: "no-store" });
    return Response.json(await res.json(), { status: res.status });
  } catch {
    return Response.json({ detail: "Tracely could not be reached." }, { status: 502 });
  }
}
