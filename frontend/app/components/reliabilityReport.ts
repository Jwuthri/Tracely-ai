type Verdict = "READY" | "BLOCKED" | "INSUFFICIENT_EVIDENCE";
export type Cohort = { traces:number; graded:number; failed:number; priced:number; cost:number|null; p95:number|null };
export type Report = {
  agent_id?: string;
  policy?: { min_samples: number };
  environments?: {prod?:Cohort; staging?:Cohort};
  agents: { slug: string; open: number }[];
  agent: string;
  ref: string;
  gate: { id: string } | null;
  production: { traces: number; graded: number; failed: number };
  safety: { score: number | null; confidence: string; flagged: number; counted: number; reviewed: number };
  covered: number;
  trend: { at: string; counted: number; flagged: number }[];
  activity?: Report["events"];
  events: { at: string; kind: string; title: string; detail: string; href: string }[];
  status: Verdict;
  checks: { name: string; status: Exclude<Verdict, "READY"> | "PASS"; detail: string; action: string }[];
};

export const verdict = { READY: "Ready", BLOCKED: "Blocked", INSUFFICIENT_EVIDENCE: "Insufficient evidence", PASS: "Passed" };
export const tone = { READY: "text-ok", BLOCKED: "text-fail", INSUFFICIENT_EVIDENCE: "text-warn", PASS: "text-ok" };
export const date = (s: string) => new Date(s).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
export const percent = (n: number, d: number) => d ? Number((100*n/d).toFixed(1))+"%" : "—";
