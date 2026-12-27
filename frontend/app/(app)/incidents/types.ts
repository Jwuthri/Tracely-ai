export const views = ["open", "acknowledged", "snoozed", "resolved"] as const;
export type View = typeof views[number];

type Headline = {
  id: string;
  name: string;
  agent: string;
  severity: "high" | "medium" | "low";
  opened_at: string;
};

export type Incident = Headline & {
  trigger: string;
  observations: number;
  monitor_id: string | null;
  assignee: string | null;
  resolved_at: string | null;
  last_seen_at: string;
  acknowledged: boolean;
  manual_resolution: boolean;
  snoozed_until: string | null;
  summary: string;
  evidence: string;
  timeline: { at: string; actor: string; label: string; detail?: string; to?: string }[];
};

export type Inbox<T = Incident> = {
  items: T[];
  project_id: string;
  counts: Record<View, number>;
  members: Record<string, string>;
  now: string;
};

export type Attention = Inbox<Headline>;
export const severityTone = { high: "text-fail", medium: "text-warn", low: "text-fg-muted" };
