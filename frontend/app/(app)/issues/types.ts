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
export type Fix = {
  repository: { repo: string; path: string } | null;
  has_key: boolean;
  cases: number;
  proposal: null | {
    id: string;
    status: "PENDING" | "RUNNING" | "READY" | "NO_FIX" | "FAILED" | "OPENING" | "OPENED";
    error: string;
    repo: string;
    base_sha: string;
    diagnosis: string;
    diff: string;
    evidence: { traces?: string[]; files?: string[] };
    created_at: string;
    pull_request: null | {
      number: number;
      state: "draft" | "open" | "merged" | "closed" | "untracked";
      url: string;
      commit: string;
      gate: null | { id: string; status: string; cases: number; passed: number; verified: boolean };
    };
  };
};
