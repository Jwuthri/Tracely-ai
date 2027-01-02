import {
  IconChat, IconStack, IconActivity, IconBell, IconBolt, IconBook, IconCard, IconCheck, IconDatabase, IconGate,
  IconGrid, IconHome, IconPlay, IconKey, IconLayers, IconScale, IconSearch, IconSettings, IconShield, IconTrend, IconUsers,
} from "./icons";

export type Destination = {
  href: string;
  label: string;
  Icon: typeof IconActivity;
  keywords?: string;
  advanced?: boolean;
};

// Keep historical URLs and names searchable, even when the task label changes.
export const primary: Destination[] = [
  { href: "/assistant", label: "Assistant", Icon: IconChat, keywords: "ask chat help voice" },
  { href: "/home", label: "Home", Icon: IconHome, keywords: "priorities inbox triage" },
  { href: "/reliability", label: "Agents", Icon: IconGrid, keywords: "agent reliability workspace readiness health activity" },
];

const activity: Destination[] = [
  { href: "/traces", label: "Traces", Icon: IconActivity, keywords: "observability sessions conversations replay fleet" },
  { href: "/trends", label: "Trends", Icon: IconTrend, keywords: "dashboard overview analytics performance" },
  { href: "/issues", label: "Issues", Icon: IconLayers, keywords: "investigations failure clusters triage" },
  { href: "/incidents", label: "Incidents", Icon: IconBell, keywords: "inbox active alerts snoozed" },
  { advanced: true, href: "/monitoring", label: "Monitoring", Icon: IconActivity, keywords: "production automation" },
  { advanced: true, href: "/near-misses", label: "Near misses", Icon: IconShield, keywords: "hidden risks" },
];

// Before release, on inputs you control.
const offline: Destination[] = [
  { href: "/audits/playground", label: "Playground", Icon: IconPlay, keywords: "test agent templates" },
  { href: "/audits", label: "Audits", Icon: IconSearch, keywords: "petri red team" },
  { href: "/audits/verify", label: "Verify a fix", Icon: IconCheck, keywords: "candidate verification baseline" },
  { href: "/findings", label: "Audit findings", Icon: IconLayers, keywords: "defences blue team evidence" },
  { advanced: true, href: "/scenarios", label: "Scenarios", Icon: IconBolt, keywords: "testing simulations" },
  { advanced: true, href: "/prompts", label: "Prompts", Icon: IconBook, keywords: "prompt versions labels playground models compare" },
  { advanced: true, href: "/datasets", label: "Datasets", Icon: IconDatabase, keywords: "examples versions python" },
  { advanced: true, href: "/experiments", label: "Experiments", Icon: IconPlay, keywords: "runs python evaluation experiments" },
  { advanced: true, href: "/assurance", label: "Assurance", Icon: IconShield, keywords: "reliability command center" },
  { advanced: true, href: "/desktop", label: "Sandbox desktop", Icon: IconGrid, keywords: "computer browser mouse keyboard" },
];

// After release, on the traces your agents send.
const online: Destination[] = [
  { href: "/evaluators", label: "Evaluators", Icon: IconCheck, keywords: "evals judges scores" },
  { href: "/audits/autopilot", label: "Autopilot", Icon: IconBolt, keywords: "continuous safety verification" },
  { advanced: true, href: "/calibration", label: "Judge calibration", Icon: IconScale },
];

/** What the Petri menu lists. The pages of each kind are tabs on the page (TestTabs). */
export const testKinds = [
  { label: "Offline tests", Icon: IconPlay, items: offline },
  { label: "Online tests", Icon: IconActivity, items: online },
];

const releases: Destination[] = [
  { href: "/gates", label: "CI gates", Icon: IconGate, keywords: "release" },
  { href: "/cases", label: "Regression cases", Icon: IconShield, keywords: "tests" },
  { advanced: true, href: "/experiments/shadow", label: "Shadow testing", Icon: IconPlay, keywords: "compare deployments" },
];

const settings: Destination[] = [
  { href: "/settings/agents", label: "MCP & skills", Icon: IconStack, keywords: "connect codex claude cursor agent integration" },
  { href: "/setup", label: "Setup", Icon: IconPlay, keywords: "onboarding connect get started quickstart" },
  { href: "/settings/ingestion", label: "Ingestion health", Icon: IconActivity, keywords: "diagnostics connection test sdk otlp inactivity" },
  { href: "/settings/alerts", label: "Alerts", Icon: IconBell, keywords: "monitors notifications" },
  { href: "/settings/api-keys", label: "API keys", Icon: IconKey, keywords: "llm openrouter ingest" },
  { href: "/settings/github", label: "GitHub", Icon: IconGate, keywords: "repository fix pull request token" },
  { href: "/settings/data", label: "Data", Icon: IconDatabase, keywords: "seed reset" },
  { href: "/settings/team", label: "Team", Icon: IconUsers, keywords: "members invite activity log audit trail" },
  { href: "/settings/billing", label: "Usage & billing", Icon: IconCard, keywords: "plan" },
];

const help: Destination[] = [
  { href: "/guide", label: "Guided workflows", Icon: IconBook, keywords: "help learn task walkthrough start here" },
  { href: "/tour", label: "Product tour", Icon: IconBook, keywords: "onboarding features guide learn restart redo walkthrough" },
];

type Area = {
  label: string; Icon: Destination["Icon"]; items: Destination[]; footer?: boolean; kinds?: typeof testKinds;
};

export const secondary: Area[] = [
  { label: "Activity", Icon: IconActivity, items: activity },
  { label: "Petri", Icon: IconShield, items: [...offline, ...online], kinds: testKinds },
  { label: "Releases", Icon: IconGate, items: releases },
  { label: "Settings", Icon: IconSettings, items: settings, footer: true },
  { label: "Help", Icon: IconBook, items: help, footer: true },
];

// A nested destination such as /audits/autopilot wins over its parent /audits.
const destinations = [...primary, ...secondary.flatMap((group) => group.items)]
  .sort((a, b) => b.href.length - a.href.length);

export function currentDestination(path: string) {
  const route = path.startsWith("/sessions/") ? "/traces" : path;
  return destinations.find(({ href }) => route === href || route.startsWith(href + "/"));
}
