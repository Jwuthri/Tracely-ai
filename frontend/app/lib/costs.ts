import { getJson } from "./api";

export type ComparableSpend = {
  input: number;
  output: number;
  calls: number;
  usd: number;
};

export type Spend = {
  comparable?: ComparableSpend;

  reported_usd: number;
  estimated_usd: number;
  unpriced_calls: number;
  calls: number;
  tokens: number;
};

type OutcomeCosts = {
  conversations: number;
  eligible: number;
  successes: number;
  eligible_usd: number;
  per_success: number | null;
  retry_calls: number;
  retry_unpriced: number;
  retry_usd: number | null;
};

type AgentCosts = OutcomeCosts & { agent: string; slug: string; retry_trace: string | null };
export type Efficiency = OutcomeCosts & { agents: AgentCosts[]; retries: AgentCosts[] };

export type CostReport = {
  recovery?: { start: string; end: string; can_apply: boolean };
  elapsed_days?: number;
  gaps?: { missing_model: number; missing_tokens: number; missing_price: number };
  efficiency?: Efficiency | null;
  project_id: string;
  days: number;
  can_edit: boolean;
  model_rates?: Record<string, { input: number; output: number }>;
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

export const getCosts = (days: number, period = "") =>
  getJson<CostReport>(`/api/trends/costs?days=${days}${period ? "&" + period : ""}`);
