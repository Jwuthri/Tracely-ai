import { getJson } from "./api";

export type Spend = {
  reported_usd: number;
  estimated_usd: number;
  unpriced_calls: number;
  calls: number;
  tokens: number;
};

export type CostReport = {
  project_id: string;
  days: number;
  can_edit: boolean;
  application: Spend;
  agents: (Spend & { agent_id: string; slug: string })[];
  models: (Spend & { model: string })[];
  evaluation: { estimated_usd: number; unpriced_runs: number };
  month: {
    application_usd: number;
    evaluation_usd: number;
    unpriced: number;
    forecast_usd: number | null;
    budget_cents: number | null;
  };
};

export const getCosts = (days: number) => getJson<CostReport>(`/api/trends/costs?days=${days}`);
