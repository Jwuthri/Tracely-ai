import type { FailureCluster, ClusterMember } from "@/app/lib/api";

export type Issue = {
  id: string;
  agent: string;
  label: string;
  taxonomy: string;
  severity: string;
  owner: string;
  last: string;
  tags: string[];
  count: number;
  users: number;
  today: number;
  prior: number;
  total: number;
  impact: number;
  affected: number;
  population: number;
  reach: number | null;
  buckets: number[];
};
export type Inbox = {
  items: Issue[];
  total: number;
  counts: Record<string, number>;
  agents: Record<string, string>;
  versions: Record<string, string>;
  envs: string[];
  models: string[];
};
type Step = { name: string; id: string; model: string; error: boolean; message: string; kind: string };
export type Detail = Omit<FailureCluster, "members"> & {
  redirect?: string;
  members: (ClusterMember & { evidence?: { match: string; score?: number; signature?: string } })[];
  triage: {
    owner?: string;
    confirmed?: string;
    resolved?: string;
    regressed?: string;
    history?: { action: string; at: string }[];
  };
  targets: { label: string; id: string }[];
  owners: Record<string, string>;
  cases: {
    id: string;
    trace: string;
    title: string;
    gate: string | null;
    verdict: string | null;
    status: string;
  }[];
  coverage: Record<string, string>;
  recurrence: number | null;
  comparison: null | {
    failure: string;
    success: string | null;
    failing: Step[];
    passing: Step[];
    difference: number | null;
    env: string;
  };
};
