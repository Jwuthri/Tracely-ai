import { getJson } from "./api";

export type ReleaseSample = {
  version: string;
  label: string;
  traces: number;
  evaluated: number;
  failures: number;
  errors: number;
  p95: number;
  priced_count: number;
  mean_cost: number | null;
  example: string;
};

export type ReleaseReport = {
  project_id: string;
  items: {
    agent_id: string;
    agent: string;
    start: string;
    cut: string;
    end: string;
    before: ReleaseSample | null;
    after: ReleaseSample;
  }[];
};

export async function getReleases(bounds: string) {
  return getJson<ReleaseReport>(`/api/trends/releases?${bounds}`);
}
