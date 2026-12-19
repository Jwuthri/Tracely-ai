// A failed proxy call's `detail`, as text a component can render.
//
// Our routers answer `{"detail": "<sentence>"}`, but FastAPI's own validation (422) answers
// `{"detail": [{"loc": [...], "msg": "...", ...}]}`. Rendered as-is, that array is an object
// React refuses as a child: the page falls to its error boundary and the edit is lost.
type ValidationIssue = { loc?: unknown; msg?: unknown };

export function errorDetail(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const lines = detail
      .map((issue: ValidationIssue) => {
        const msg = typeof issue?.msg === "string" ? issue.msg : "";
        const field = Array.isArray(issue?.loc) ? issue.loc.filter((p) => p !== "body").join(".") : "";
        return msg ? (field ? `${field}: ${msg}` : msg) : "";
      })
      .filter(Boolean);
    if (lines.length) return lines.join("; ");
  }
  return fallback;
}
