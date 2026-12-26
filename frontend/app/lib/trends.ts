import { getJson } from "./api";

export type AgentMetrics = {
  agent_id: string;
  slug: string;
  traces: number;
  failures: number;
  errors: number;
  p50: number;
  p95: number;
  tokens: number;
};

export type VersionHistory = {
  project_id: string;
  versions: { agent: string; version: string; registered_at: string }[];
};

export const getAgentMetrics = (days: number) =>
  getJson<AgentMetrics[]>(`/api/trends/agents?days=${days}`);

export const getVersionHistory = (days: number) =>
  getJson<VersionHistory>(`/api/trends/versions?days=${days}`);
