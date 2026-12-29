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

// Keep historical URLs and names searchable, even when the task label changes.
export const primary: Destination[] = [
  { href: "/trends", label: "Dashboard", Icon: IconTrend, keywords: "home trends overview analytics performance" },
  { href: "/reliability", label: "Agents", Icon: IconGrid, keywords: "agent reliability workspace readiness health activity" },
];

export const guide: Destination = {
  href: "/guide", label: "Guided workflows", Icon: IconBook, keywords: "help learn task walkthrough start here",
};

const observability: Destination[] = [
  { href: "/traces", label: "Traces", Icon: IconActivity, keywords: "sessions conversations replay fleet" },
  { href: "/monitoring", label: "Monitoring", Icon: IconActivity, keywords: "production automation" },
];

const investigations: Destination[] = [
  { href: "/issues", label: "Issues", Icon: IconLayers, keywords: "failure clusters triage" },
  { href: "/incidents", label: "Incidents", Icon: IconBell, keywords: "inbox active alerts snoozed" },
  { href: "/near-misses", label: "Near misses", Icon: IconShield, keywords: "hidden risks" },
];

const petri: Destination[] = [
  { href: "/audits", label: "Audits", Icon: IconSearch, keywords: "petri red team" },
  { href: "/audits/autopilot", label: "Autopilot", Icon: IconBolt, keywords: "continuous safety verification" },
  { href: "/findings", label: "Audit findings", Icon: IconLayers, keywords: "defences blue team evidence" },
  { href: "/assurance", label: "Assurance", Icon: IconShield, keywords: "reliability command center" },
  { href: "/desktop", label: "Sandbox desktop", Icon: IconGrid, keywords: "computer browser mouse keyboard" },
];

const testing: Destination[] = [
  { href: "/cases", label: "Regression cases", Icon: IconShield, keywords: "tests" },
  { href: "/scenarios", label: "Scenarios", Icon: IconBolt, keywords: "simulations" },
  { href: "/experiments", label: "Experiments", Icon: IconPlay, keywords: "runs python evaluation experiments" },
  { href: "/evaluators", label: "Evaluators", Icon: IconCheck, keywords: "evals judges scores" },
  { href: "/datasets", label: "Datasets", Icon: IconDatabase, keywords: "examples versions python" },
  { href: "/calibration", label: "Judge calibration", Icon: IconScale },
];

const releases: Destination[] = [
  { href: "/gates", label: "CI gates", Icon: IconGate, keywords: "release" },
  { href: "/experiments/shadow", label: "Shadow testing", Icon: IconPlay, keywords: "compare deployments" },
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
  { label: "Observability", Icon: IconActivity, items: observability },
  { label: "Investigations", Icon: IconSearch, items: investigations },
  { label: "Petri", Icon: IconShield, items: petri },
  { label: "Testing", Icon: IconCheck, items: testing },
  { label: "Releases", Icon: IconGate, items: releases },
  { label: "Settings", Icon: IconSettings, items: settings },
];

// A nested destination such as /audits/autopilot wins over its parent /audits.
const destinations = [...primary, guide, ...secondary.flatMap((group) => group.items)]
  .sort((a, b) => b.href.length - a.href.length);

export function currentDestination(path: string) {
  const route = path.startsWith("/sessions/") ? "/traces" : path;
  return destinations.find(({ href }) => route === href || route.startsWith(href + "/"));
}
