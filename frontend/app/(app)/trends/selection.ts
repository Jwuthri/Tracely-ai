export type Selection = {
  start?: string; end?: string; asof?: string; project?: string;
  metric?: string; day?: string; group?: string; offset?: string;
};

export type Dimension = "agent" | "model" | "version";

export function selectedOffset(raw?: string) {
  const n = Number(raw);
  return Number.isInteger(n) && n >= 1 && n <= 90 ? n : 1;
}

// Encode only the filters represented by this chart. Never persist unrelated query
// parameters. A selected day must retain the exact partial bounds across visits.
export function selectionHref(options: {
  view: string; days: number; now: string; project?: string; metric: string;
  custom: boolean; dates: string[]; day?: string; group: Dimension; offset: number;
}, freeze = false) {
  const { view, days, now, project, metric, custom, dates, day, group, offset } = options;
  const query = new URLSearchParams({ view });
  if (custom) {
    query.set("start", dates[0]);
    query.set("end", dates[dates.length - 1]);
  } else query.set("days", String(days));
  if (project) query.set("project", project);
  if (day || custom || freeze) query.set("asof", now);
  query.set("metric", metric);
  if (day) {
    query.set("day", day);
    query.set("group", group);
    query.set("offset", String(offset));
  }
  return "/trends?" + query;
}
