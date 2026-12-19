// The backend path of one conversation, for the `app/api/sessions/[id]/*` proxies.
//
// Next decodes a route handler's dynamic params, so a thread id such as `order#123` or `a/b`
// arrives raw. Pasted into a URL it stops being one path segment: `#` starts a fragment (the
// backend saw `/api/sessions/order`) and `/` adds a segment. Encoding it again here is what
// `/api/session?thread=` already does.
export function sessionPath(threadId: string, suffix = ""): string {
  return `/api/sessions/${encodeURIComponent(threadId)}${suffix}`;
}
