/** Which short video explains a page. Files are `public/watch/<name>.mp4`, one per screen. */
const tabs: Record<string, [param: string, clips: Record<string, string>]> = {
  "/audits": ["tab", {
    audits: "audit", findings: "audits-findings", defences: "audits-defences",
    rules: "audits-rules", memory: "audits-memory", automation: "audits-automation",
  }],
  "/assurance": ["tab", {
    coverage: "coverage", quality: "test-quality", adaptive: "adaptive",
    world: "world-simulator", policy: "policy-studio",
  }],
  "/trends": ["view", {
    performance: "trends-costs", costs: "trends-costs", compare: "trends-compare", analysis: "trends-compare",
  }],
  "/calibration": ["view", {
    monitor: "judge-monitoring", consensus: "judge-monitoring", benchmark: "judge-benchmark",
  }],
};

// First match wins, so a detail page sits above the list it belongs to.
const pages: [RegExp, string][] = [
  [/^\/assistant$/, "assistant"],
  [/^\/setup$/, "setup"],
  [/^\/demo$/, "sample-workspace"],
  [/^\/home$/, "home"],
  [/^\/guide$/, "guide"],
  [/^\/tour$/, "product-tour"],
  [/^\/traces$/, "traces"],
  [/^\/traces\//, "conversation"],
  [/^\/sessions\/[^/]+\/replay$/, "replay"],
  [/^\/sessions\/[^/]+\/fleet$/, "fleet"],
  [/^\/sessions\/[^/]+\/evals$/, "evaluations"],
  [/^\/sessions\//, "conversation"],
  [/^\/evaluators$/, "evaluators"],
  [/^\/issues$/, "issues"],
  [/^\/issues\//, "issue"],
  [/^\/cases(\/|$)/, "cases"],
  [/^\/gates(\/|$)/, "gates"],
  [/^\/reliability$/, "reliability"],
  [/^\/reliability\/builder$/, "scenario-builder"],
  [/^\/reliability\/chaos$/, "chaos"],
  [/^\/reliability\/metamorphic$/, "metamorphic"],
  [/^\/reliability\/history$/, "continuous-testing"],
  [/^\/reliability\/causes$/, "counterfactuals"],
  [/^\/reliability\/twins$/, "digital-twin"],
  [/^\/reliability\/replay$/, "time-travel"],
  [/^\/near-misses$/, "near-misses"],
  [/^\/trends$/, "trends"],
  [/^\/incidents$/, "incidents"],
  [/^\/monitoring$/, "monitoring"],
  [/^\/scenarios$/, "scenarios"],
  [/^\/datasets$/, "datasets"],
  [/^\/experiments\/shadow$/, "shadow"],
  [/^\/experiments(\/|$)/, "experiments"],
  [/^\/calibration$/, "calibration"],
  [/^\/audits$/, "audits-overview"],
  [/^\/audits\/memory-lab$/, "memory-lab"],
  [/^\/audits\/compare$/, "compare-audits"],
  [/^\/audits\/playground$/, "playground"],
  [/^\/audits\/verify$/, "verify-fix"],
  [/^\/audits\/autopilot$/, "autopilot"],
  [/^\/audits\//, "audit"],
  [/^\/findings$/, "audit-findings"],
  [/^\/assurance$/, "assurance"],
  [/^\/assurance\/concurrency$/, "concurrency"],
  [/^\/assurance\/minimize$/, "minimize"],
  [/^\/desktop$/, "desktop"],
  [/^\/settings\/alerts(\/|$)/, "alerts"],
  [/^\/settings\/api-keys$/, "api-keys"],
  [/^\/settings\/ingestion$/, "ingestion"],
  [/^\/settings\/data$/, "data"],
  [/^\/settings\/agents$/, "mcp-skills"],
  [/^\/settings\/(team|billing)$/, "team"],
];

export function clipFor(pathname: string, search = ""): string | null {
  const query = new URLSearchParams(search);
  if (pathname === "/audits" && query.get("new") === "1") return "new-audit";
  // The playground video shows the scripted demo. The workspace page creates a real audit.
  if (pathname === "/audits/playground" && query.get("demo") !== "1") return "new-audit";
  if (pathname === "/gates" && query.get("confidence") !== "1" && (query.get("demo") === "1" || query.get("guardian") === "1")) return "release-guardian";
  if (pathname === "/assurance" && query.get("tab") === "world") {
    if (query.get("studio") === "1") return "scenario-studio";
    if (query.get("recordings") === "1") return "recordings";
  }
  const [param, clips] = tabs[pathname] ?? [];
  const clip = param && clips?.[query.get(param) ?? ""];
  return clip || (pages.find(([re]) => re.test(pathname))?.[1] || null);
}
