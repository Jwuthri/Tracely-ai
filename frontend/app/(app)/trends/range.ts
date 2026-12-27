const day = 86_400_000;
export const ranges = [7, 14, 30, 90];

function midnight(raw?: string) {
  if (!raw || !/^\d{4}-\d{2}-\d{2}$/.test(raw)) return NaN;
  const value = Date.parse(raw);
  return Number.isFinite(value) && new Date(value).toISOString().startsWith(raw) ? value : NaN;
}

// Form dates are inclusive. Store queries are half-open, including the last date
// up to midnight UTC or the instant the investigation was shared.
export function range(query: { days?: string; start?: string; end?: string; asof?: string }, clock: number) {
  const anchor = query.asof === undefined ? clock : Date.parse(query.asof);
  if (!Number.isFinite(anchor) || anchor > clock + 60_000 || anchor < 0) return null;
  const custom = query.start !== undefined || query.end !== undefined;
  const preset = ranges.find(n => String(n) === query.days) ?? 14;
  const first = custom ? midnight(query.start) : anchor - preset * day;
  const last = custom ? midnight(query.end) : anchor;
  const until = custom ? Math.min(last + day, anchor) : anchor;
  const days = custom ? (last - first) / day + 1 : preset;
  if (!(days >= 1 && days <= 90 && first < until && last <= anchor && first >= 0)) return null;
  const now = new Date(until).toISOString();
  const start = new Date(first).toISOString();
  const dates = Array.from({ length: custom ? days : days + 1 }, (_, i) =>
    new Date(first + i * day).toISOString().slice(0, 10));
  const params = new URLSearchParams(custom ? { start: dates[0], end: dates[days - 1] } : { days: String(days) });
  if (query.asof) params.set("asof", now);
  return { days, now, dates, custom, params: params.toString(), fixed: custom || !!query.asof,
    bounds: new URLSearchParams({ start, end: now }).toString() };
}
