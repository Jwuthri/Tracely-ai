import {
  IconActivity, IconBell, IconBolt, IconBook, IconCard, IconCheck, IconDatabase, IconGate,
  IconGrid, IconPlay, IconKey, IconLayers, IconScale, IconSearch, IconSettings, IconShield, IconTrend, IconUsers,
} from "./icons";

export type Destination = {
  href: string;
  label: string;
  Icon: typeof IconActivity;
  keywords?: string;
};

// Trends is the workspace home. Then the product's own loop, in order: a trace fails, failures group into an issue, an issue becomes a
// regression case, the case gates a pull request. Always visible; everything else is grouped below.
export const primary: Destination[] = [
  { href: "/trends", label: "Trends", Icon: IconTrend, keywords: "home dashboard overview analytics performance" },
  { href: "/traces", label: "Traces", Icon: IconActivity, keywords: "sessions conversations" },
  { href: "/issues", label: "Issues", Icon: IconLayers, keywords: "failure clusters triage" },
  { href: "/cases", label: "Regression cases", Icon: IconShield, keywords: "tests" },
  { href: "/gates", label: "CI gates", Icon: IconGate, keywords: "release" },
  { href: "/evaluators", label: "Evaluators", Icon: IconCheck, keywords: "evals judges scores" },
];

const production: Destination[] = [
  { href: "/reliability", label: "Agent reliability", Icon: IconShield, keywords: "workspace readiness" },
  { href: "/incidents", label: "Incidents", Icon: IconBell, keywords: "inbox active alerts snoozed" },
  { href: "/monitoring", label: "Monitoring", Icon: IconActivity, keywords: "production automation" },
];

const testing: Destination[] = [
  { href: "/scenarios", label: "Scenarios", Icon: IconBolt, keywords: "simulations" },
  { href: "/experiments", label: "Experiments", Icon: IconPlay, keywords: "runs python evaluation experiments" },
  { href: "/datasets", label: "Datasets", Icon: IconDatabase, keywords: "examples versions python" },
  { href: "/calibration", label: "Judge calibration", Icon: IconScale },
];

const redTeam: Destination[] = [
  { href: "/audits", label: "Audits", Icon: IconSearch, keywords: "petri" },
  { href: "/findings", label: "Audit findings", Icon: IconLayers, keywords: "defences blue team evidence" },
  { href: "/assurance", label: "Assurance", Icon: IconShield, keywords: "reliability command center" },
  { href: "/desktop", label: "Sandbox desktop", Icon: IconGrid, keywords: "computer browser mouse keyboard" },
];

const settings: Destination[] = [
  { href: "/setup", label: "Setup", Icon: IconPlay, keywords: "onboarding connect get started quickstart" },
  { href: "/tour", label: "Product tour", Icon: IconBook, keywords: "onboarding features guide learn restart redo walkthrough" },
  { href: "/settings/ingestion", label: "Ingestion health", Icon: IconActivity, keywords: "diagnostics connection test sdk otlp inactivity" },
  { href: "/settings/alerts", label: "Alerts", Icon: IconBell, keywords: "monitors notifications" },
  { href: "/settings/api-keys", label: "API keys", Icon: IconKey, keywords: "llm openrouter ingest" },
  { href: "/settings/data", label: "Data", Icon: IconDatabase, keywords: "seed reset" },
  { href: "/settings/team", label: "Team", Icon: IconUsers, keywords: "members invite" },
  { href: "/settings/billing", label: "Usage & billing", Icon: IconCard, keywords: "plan" },
];

export const secondary = [
  { label: "Production", Icon: IconTrend, items: production },
  { label: "Testing", Icon: IconBolt, items: testing },
  { label: "Red team", Icon: IconSearch, items: redTeam },
  { label: "Settings", Icon: IconSettings, items: settings },
];

const destinations = [...primary, ...secondary.flatMap((group) => group.items)];

// A conversation and all of its views belong to Traces. /sessions itself is not a page.
export function currentDestination(path: string) {
  const route = path.startsWith("/sessions/") ? "/traces" : path;
  return destinations.find(({ href }) => route === href || route.startsWith(href + "/"));
}
