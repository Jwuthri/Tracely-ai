import {
  IconActivity, IconBell, IconBolt, IconCard, IconCheck, IconDatabase, IconGate,
  IconGrid, IconHome, IconPlay, IconKey, IconLayers, IconScale, IconSearch, IconSettings, IconShield, IconTrend, IconUsers,
} from "./icons";

export type Destination = {
  href: string;
  label: string;
  Icon: typeof IconActivity;
  keywords?: string;
};

export const primary: Destination[] = [
  { href: "/overview", label: "Overview", Icon: IconHome, keywords: "home dashboard priorities" },
  { href: "/trends", label: "Trends", Icon: IconTrend, keywords: "analytics performance" },
  { href: "/traces", label: "Traces", Icon: IconActivity, keywords: "sessions conversations" },
  { href: "/incidents", label: "Incidents", Icon: IconBell, keywords: "inbox active alerts snoozed" },
  { href: "/issues", label: "Issues", Icon: IconLayers, keywords: "failure clusters triage" },
  { href: "/evaluators", label: "Evaluators", Icon: IconCheck, keywords: "evals judges scores" },
  { href: "/cases", label: "Regression cases", Icon: IconShield, keywords: "tests" },
  { href: "/gates", label: "CI gates", Icon: IconGate, keywords: "release" },
];

const advanced: Destination[] = [
  { href: "/calibration", label: "Judge calibration", Icon: IconScale },
  { href: "/assurance", label: "Assurance", Icon: IconShield, keywords: "policy studio world simulator petri adaptive reliability command center" },
  { href: "/audits", label: "Audits", Icon: IconSearch, keywords: "petri" },
  { href: "/scenarios", label: "Scenarios", Icon: IconBolt, keywords: "simulations" },
];

const settings: Destination[] = [
  { href: "/setup", label: "Setup", Icon: IconPlay, keywords: "onboarding connect get started quickstart" },
  { href: "/settings/ingestion", label: "Ingestion health", Icon: IconActivity, keywords: "diagnostics connection test sdk otlp inactivity" },
  { href: "/settings/alerts", label: "Alerts", Icon: IconBell, keywords: "monitors notifications" },
  { href: "/settings/api-keys", label: "API keys", Icon: IconKey, keywords: "llm openrouter ingest" },
  { href: "/settings/data", label: "Data", Icon: IconDatabase, keywords: "seed reset" },
  { href: "/settings/team", label: "Team", Icon: IconUsers, keywords: "members invite" },
  { href: "/settings/billing", label: "Usage & billing", Icon: IconCard, keywords: "plan" },
];

export const secondary = [
  { label: "Advanced", Icon: IconGrid, items: advanced },
  { label: "Settings", Icon: IconSettings, items: settings },
];

const destinations = [...primary, ...secondary.flatMap((group) => group.items)];

// A conversation and all of its views belong to Traces. /sessions itself is not a page.
export function currentDestination(path: string) {
  const route = path.startsWith("/sessions/") ? "/traces" : path;
  return destinations.find(({ href }) => route === href || route.startsWith(href + "/"));
}
