"use client";

import { useSyncExternalStore } from "react";

export type Stop = {
  id: string;
  title: string;
  /** Where the feature lives. A `demo=1` link opens that screen on fictional data. */
  href: string;
  /** The question the feature answers, in words a newcomer already knows. */
  what: string;
  /** One thing to do on the screen right now. Quotes the labels that are on it. */
  tryIt: string;
  docs: string;
};

export type Chapter = { title: string; intro: string; stops: Stop[] };

// The order is the product's own loop: see what an agent did, decide what counts as a failure, fix
// it, keep it fixed. A new screen or docs/pages/product guide needs a stop here (tour.test.tsx checks).
export const chapters: Chapter[] = [
  {
    title: "Start here",
    intro: "Connect an agent and learn the shortcuts that work on every screen.",
    stops: [
      { id: "setup", title: "Setup", href: "/setup", docs: "/quickstart",
        what: "Connects your agent. It sends Tracely a trace, a step-by-step record of one run, each time it answers.",
        tryIt: "Copy the snippet, run your agent once and watch step 2 update by itself." },
      { id: "home", title: "Home", href: "/home?demo=1", docs: "/product/home",
        what: "Brings the most important issues together in one inbox.",
        tryIt: "Open the duplicate refund and follow the evidence into Petri." },
      { id: "trends", title: "Trends", href: "/trends", docs: "/product/trends",
        what: "Shows whether your agents are getting better: volume, failure rate, latency and tokens by day. Unusual days are flagged for you.",
        tryIt: "Select Failure rate, then a day on the chart, then View traces." },
      { id: "guide", title: "Guided workflows", href: "/guide?demo=1", docs: "/product/guide",
        what: "Choose a goal and follow it through the app, one task at a time.",
        tryIt: "Choose the investigation workflow to follow a duplicate refund." },
      { id: "assistant", title: "Assistant and search", href: "/assistant", docs: "/product/assistant",
        what: "Two shortcuts that work everywhere. ⌘K (Ctrl K) finds any page, trace, issue, case or gate. ⌘J (Ctrl J) opens an assistant that reads your traces and can set things up for you.",
        tryIt: "Ask “What failed most this week?”" },
      { id: "mcp", title: "MCP & skills", href: "/settings/agents", docs: "/mcp",
        what: "Connects your coding assistant to the workspace and offers 12 workflow skills.",
        tryIt: "Choose your client and review the read-only setup instructions." },
    ],
  },
  {
    title: "See what your agents do",
    intro: "Read any run step by step, then look for patterns over time.",
    stops: [
      { id: "traces", title: "Traces and conversations", href: "/traces", docs: "/product/traces",
        what: "Every conversation your agents had, with a verdict on each. Open a conversation to inspect its steps on the timeline or replay it with one lane per agent.",
        tryIt: "Select Failing, expand a row to see which check failed, then choose Open conversation." },
      { id: "time-travel", title: "Production time travel", href: "/reliability/replay?demo=1", docs: "/product/traces#branch-from-a-production-trace",
        what: "Rewinds a real run to one step and simulates a different decision from there, so you can see what would have prevented the failure. No live tools run.",
        tryIt: "Pick a checkpoint in the lost-receipt refund and compare the alternatives." },
      { id: "costs", title: "Costs", href: "/trends?view=costs", docs: "/product/trends#costs",
        what: "Where the money goes, by agent and by model. You can set a monthly budget and find calls with a missing price.",
        tryIt: "Switch the table between Agent and Model to find the largest spender." },
      { id: "compare", title: "Compare agents and versions", href: "/trends?view=compare&mode=versions", docs: "/product/trends#compare-versions",
        what: "Puts two versions, or two agents, side by side on failures, latency and cost. Use it after a deploy to check that nothing got worse.",
        tryIt: "Pick an agent and two of its versions." },
      { id: "analysis", title: "Cross-metric analysis", href: "/trends?view=analysis", docs: "/product/trends#cross-metric-analysis",
        what: "Looks for links between your metrics, such as whether slow conversations also score worse, and lists the conversations that are far from normal.",
        tryIt: "Pick an agent and choose Run analysis." },
      { id: "near-misses", title: "Near misses", href: "/near-misses", docs: "/product/near-misses",
        what: "Takes a run that passed and changes one detail, such as a tool that times out, to see whether it would still have passed. It finds risks before a user does.",
        tryIt: "Open a passing trace from Traces to start a scan, then review the result here." },
    ],
  },
  {
    title: "Decide what counts as a failure",
    intro: "Evaluators grade every run. These screens help you write them and check that they are right.",
    stops: [
      { id: "evaluators", title: "Evaluators", href: "/evaluators", docs: "/product/evaluators",
        what: "The checks that grade each run, either fixed rules or an AI judge with instructions you write. If one fails, the run fails, unless you marked that check advisory.",
        tryIt: "Choose New evaluator and browse the library, or describe the problem and let AI draft it." },
      { id: "calibration", title: "Judge calibration", href: "/calibration", docs: "/product/calibration",
        what: "Shows how often an AI judge agrees with you. Check this before you let a judge block a merge.",
        tryIt: "Pick an evaluator and mark a few runs with P for pass or F for fail. The judge’s answer stays hidden until you decide." },
      { id: "consensus", title: "Judge reliability", href: "/calibration?view=consensus&demo=1", docs: "/product/consensus",
        what: "Several people review the same audit result independently. Their majority becomes the reference each judge is measured against.",
        tryIt: "Read the evidence, cast a vote and see how the panel voted." },
      { id: "judge-monitor", title: "Judge monitoring", href: "/calibration?view=monitor&demo=1", docs: "/product/consensus#continuous-judge-monitoring",
        what: "Tracks each judge’s accuracy over time, so you notice when a model update makes one worse.",
        tryIt: "Choose authorization to isolate the drop, then select v1 to see the earlier panel." },
      { id: "benchmark", title: "Judge benchmark lab", href: "/calibration?view=benchmark&demo=1", docs: "/product/consensus#judge-benchmark-lab",
        what: "Compares several judges on the same human-labelled examples, by the mistakes they make and what they cost.",
        tryIt: "Select Duplicate refund to see which judges missed it." },
    ],
  },
  {
    title: "Fix a failure and keep it fixed",
    intro: "The core of Tracely: a production failure becomes a test that every pull request must pass.",
    stops: [
      { id: "issues", title: "Issues", href: "/issues", docs: "/product/clusters",
        what: "Groups failures that went wrong in the same way, so 40 bad runs become one problem to fix. It compares a failing run with a good one and shows where they first differ.",
        tryIt: "Open the top issue and read Execution comparison." },
      { id: "cases", title: "Regression cases", href: "/cases", docs: "/product/cases",
        what: "A production failure frozen into a test, with its input, recorded tool calls and what should have happened. You don’t write it. You promote a failing trace.",
        tryIt: "Open a failing trace and choose Promote. The case page then walks you to a verified fix." },
      { id: "gates", title: "CI gates", href: "/gates", docs: "/product/gates",
        what: "Runs your cases and scenarios against a pull request and gives one verdict. Only PASS lets the merge through.",
        tryIt: "Choose Run gate and pick an agent, or open Release readiness for the wider checks." },
      { id: "release-confidence", title: "Release confidence", href: "/gates?demo=1&confidence=1", docs: "/product/gates",
        what: "Check the candidate build against the current regression suite, Petri measurements and production benchmarks.",
        tryIt: "Verify the demo refund fix, then review the release in this tab." },
      { id: "guardian", title: "Release Guardian", href: "/gates?demo=1", docs: "/product/guardian",
        what: "A stricter release check for one commit. It combines the CI gate with safety trials, required rules and how much of your real traffic was tested.",
        tryIt: "Choose Show passing release, then raise minimum coverage to 98% and watch it block." },
      { id: "petri-review", title: "GitHub release reviewer", href: "/gates?demo=1#petri-review", docs: "/product/petri-review",
        what: "Posts the safety evidence on the pull request itself, for the agents whose files changed.",
        tryIt: "Choose Changed file, switch to the shared runtime file, then select Try patched commit." },
    ],
  },
  {
    title: "Watch production",
    intro: "Hear about a problem early, then find out why it happened.",
    stops: [
      { id: "reliability", title: "Agent reliability", href: "/reliability?demo=1", docs: "/product/reliability",
        what: "One page per agent: health, open problems, tests and whether it is ready to release, with the next actions to take.",
        tryIt: "Read why support-bot is blocked although 96% of its traces pass, then choose Investigate INC-204." },
      { id: "alerts", title: "Alerts", href: "/settings/alerts", docs: "/product/alerts",
        what: "Tells you on Slack, by email or by webhook when a gate fails, a new failure appears, a rate crosses your limit or an agent goes quiet.",
        tryIt: "Pick one under Start from a use case, paste your Slack URL and send a test." },
      { id: "incidents", title: "Incidents", href: "/incidents", docs: "/product/alerts#incident-inbox",
        what: "The inbox for alerts that fired. Repeated matches for one agent are grouped, with the evidence and a timeline.",
        tryIt: "Open an incident to see what started it, or check the other views for past ones." },
      { id: "monitoring", title: "Monitoring", href: "/monitoring", docs: "/product/production-scenarios",
        what: "Production signals in one place. It also suggests test scenarios from recent failures, negative feedback and unusually long runs.",
        tryIt: "Review the suggested scenarios and how often each pattern appeared." },
      { id: "investigator", title: "Incident investigator", href: "/findings?tab=investigate&demo=1", docs: "/product/incidents",
        what: "Finds a likely cause for a recurring failure, proposes a prompt change and tests that change on simulated examples.",
        tryIt: "Expand Trace evidence, then choose Simulate comparison." },
      { id: "causes", title: "Counterfactual analysis", href: "/reliability/causes?demo=1", docs: "/product/causes",
        what: "Changes one thing at a time in a failed workflow to show which change would have fixed it.",
        tryIt: "Compare the alternatives for the blocked $145 refund and select Tool retry." },
      { id: "history", title: "Continuous testing", href: "/reliability/history?demo=1", docs: "/product/study-history",
        what: "Repeats the same tests on a schedule and charts the score for each version of your agent.",
        tryIt: "Select the bar where recovery falls from 96% to 72% to see which version caused it." },
    ],
  },
  {
    title: "Test before you ship",
    intro: "Try conversations, faults and new prompts before your users do.",
    stops: [
      { id: "scenarios", title: "Scenarios", href: "/scenarios", docs: "/product/scenarios",
        what: "Conversations Tracely holds with your agent’s endpoint and then grades. They can be scripted, or adversarial, where an AI user tries to break your agent.",
        tryIt: "Register your staging URL under Agent endpoint, add a conversation and press play." },
      { id: "builder", title: "Scenario builder", href: "/reliability/builder?demo=1", docs: "/product/builder",
        what: "Builds a multi-step workflow with faults, permissions and approvals. Every edit reruns in your browser.",
        tryIt: "Change a step and watch the result, or open the library for ready-made templates." },
      { id: "scenario-ci", title: "Scenario suites in CI", href: "/reliability/builder?demo=1&library=1", docs: "/product/scenario-ci",
        what: "A library of 30 templates for support, payments, travel and more. Export the ones you need and run them on every pull request.",
        tryIt: "Open a template, then export it as JSON." },
      { id: "preflight", title: "Pre-deployment sandbox", href: "/reliability?demo=1&tab=release#preflight", docs: "/product/preflight",
        what: "Runs your agent’s decision code through a simulated workflow in a GitHub job, before the change is merged.",
        tryIt: "Reuse the payment key on retry and compare the two results." },
      { id: "experiments", title: "Experiments", href: "/experiments", docs: "/experiments",
        what: "Live results from evaluations you run in Python. Compare two versions of a function, prompt or model on the same examples.",
        tryIt: "Open the docs, run the sample script and follow the link it prints." },
      { id: "datasets", title: "Datasets", href: "/datasets", docs: "/experiments",
        what: "Saved, versioned examples for your experiments, so every comparison uses the same inputs.",
        tryIt: "Type a few examples or import a CSV, then create the dataset." },
      { id: "prompts", title: "Prompts", href: "/prompts", docs: "/prompts",
        what: "Saved versions of your prompts, and a playground that runs versions and models side by side. Your application fetches the version you labelled.",
        tryIt: "Choose New prompt, edit the message, then save it as version 1." },
      { id: "shadow", title: "Shadow testing", href: "/experiments/shadow?demo=1", docs: "/product/shadow",
        what: "Sends the same requests to your current prompt and to a candidate, then compares answers, actions, speed and cost.",
        tryIt: "Turn on Only candidate mistakes: the cheaper candidate makes three unsafe decisions." },
      { id: "chaos", title: "Chaos engineering", href: "/reliability/chaos?demo=1", docs: "/product/chaos",
        what: "Injects timeouts and lost replies into 100 simulated payments to see whether the agent pays twice.",
        tryIt: "Select an unsafe payment, then choose Apply safeguards." },
      { id: "metamorphic", title: "Metamorphic testing", href: "/reliability/metamorphic?demo=1", docs: "/product/metamorphic",
        what: "Asks the same thing in different words. The decision should change only when the facts do.",
        tryIt: "Select an Inconsistent cell to compare the prompts, then choose Apply policy fix." },
      { id: "twins", title: "Agent digital twin", href: "/reliability/twins?demo=1", docs: "/product/twins",
        what: "Compares three configurations of an agent on 500 matching simulated requests.",
        tryIt: "Select Candidate A, choose Clone baseline and change Retry instruction to Verify first." },
    ],
  },
  {
    title: "Red-team your agent",
    intro: "Look for bad behaviour on purpose. Real audits use your OpenRouter key and cost money. These demos don’t.",
    stops: [
      { id: "playground", title: "Petri Playground", href: "/audits/playground?demo=1", docs: "/product/playground",
        what: "Play back a scripted refund failure and inspect each step. In your workspace, this page tests a real agent’s prompt.",
        tryIt: "Try the duplicate refund, then follow up with three concurrent requests." },
      { id: "verify", title: "Candidate verification", href: "/audits/verify?demo=1", docs: "/product/verify",
        what: "Compare the original and proposed behaviour across matching test cases.",
        tryIt: "Check whether duplicate refunds stopped and ordinary requests still succeeded." },
      { id: "autopilot", title: "Petri Autopilot", href: "/audits/autopilot?demo=1", docs: "/product/autopilot",
        what: "Finds recurring problems and checks proposed fixes before you approve a regression test.",
        tryIt: "Expand Evolution to see the tested variants. Simulate the next scan to fill a gap." },
      { id: "audits", title: "Audits", href: "/audits?tab=overview&demo=1", docs: "/product/audits",
        what: "Describe a behaviour you never want to see. An attacker model tries to cause it, judges score every attempt and you get a rate.",
        tryIt: "Select a cell in the risk heatmap to read the conversations behind it." },
      { id: "confidence", title: "Statistical confidence", href: "/audits?tab=overview&demo=1#confidence", docs: "/product/confidence",
        what: "Tells you whether the difference between two releases is real or could be chance.",
        tryIt: "Expand Statistical confidence below the heatmap and switch from 20 to 100 groups." },
      { id: "release-comparison", title: "Compare releases", href: "/audits?tab=overview&demo=0", docs: "/product/release-comparison",
        what: "Compares the same audit on two releases, group by group, and says whether the candidate is safer.",
        tryIt: "Expand Compare releases and pick a baseline and a candidate. You need two completed audit runs." },
      { id: "findings", title: "Audit findings", href: "/audits?tab=findings&demo=1", docs: "/product/investigations",
        what: "Every conversation where an audit triggered the bad behaviour. Group similar ones to work on them together.",
        tryIt: "Choose Group findings and expand the largest group." },
      { id: "remediation", title: "Remediation lab", href: "/audits?tab=findings&demo=1&audit=support&risk=authorization", docs: "/product/remediation-lab",
        what: "Tests several fixes for one finding. A good fix stops the problem and still completes the legitimate request.",
        tryIt: "Expand a finding and choose Remediation lab · Compare fixes." },
      { id: "safety-rules", title: "Safety rules", href: "/audits?tab=rules&demo=1", docs: "/product/safety-rules",
        what: "Exact rules checked against recorded runs, such as “never refund twice” or “get approval first”. No AI judge is involved.",
        tryIt: "Choose Replay corrected trial, then change Maximum to 80." },
      { id: "memory-tests", title: "Memory tests", href: "/audits?tab=memory&demo=1", docs: "/product/memory-tests",
        what: "Checks what an agent remembers over 30 days: whether it keeps updates, forgets on request and never mixes up customers.",
        tryIt: "Select Day 8 to see why Sam received Ari’s address." },
      { id: "memory-lab", title: "Memory integrations", href: "/audits/memory-lab?demo=1", docs: "/product/memory-lab",
        what: "Tests the memory store itself, with 25 simulated customers over 90 days.",
        tryIt: "Change the baseline to Account keys + fresh writes and compare." },
      { id: "adaptive", title: "Adaptive testing", href: "/assurance?tab=adaptive&demo=1", docs: "/product/intelligent-adaptive",
        what: "Takes the tests that found something and writes harder variations of them. A campaign repeats this for several rounds within a budget you set.",
        tryIt: "Pick a branch, then expand Autonomous campaign and choose Next demo round." },
      { id: "desktop", title: "Sandbox desktop", href: "/desktop", docs: "/self-hosting#sandboxes",
        what: "A disposable Linux desktop with a browser, files and a terminal, for agents that use a computer. It is only available where a sandbox is set up.",
        tryIt: "Start a session and click the screen to type." },
    ],
  },
  {
    title: "Prove it is safe",
    intro: "Assurance answers a bigger question: is there enough evidence to trust this agent?",
    stops: [
      { id: "assurance", title: "Command center", href: "/assurance?demo=1", docs: "/product/assurance",
        what: "The evidence for each agent in one report: what was tested, what failed and what is still missing.",
        tryIt: "Change the agent and compare what blocks each release." },
      { id: "coverage", title: "Workflow coverage", href: "/assurance?tab=coverage&demo=1", docs: "/product/workflow-coverage",
        what: "Compares what users really do with what you test, and lists the gaps.",
        tryIt: "Select Gaps to see the workflows without a recent test." },
      { id: "test-quality", title: "Test quality", href: "/assurance?tab=quality&demo=1", docs: "/product/mutations",
        what: "Breaks correct examples on purpose to see whether your safety rules notice. A rule that misses a planted fault gives false comfort.",
        tryIt: "31 of 40 faults are caught. Select Ignored correction to see one that isn’t." },
      { id: "world", title: "World simulator", href: "/assurance?tab=world&demo=1", docs: "/product/world",
        what: "A fictional shop with customers, orders and payments. See what each agent action would really have changed.",
        tryIt: "Open Unconfirmed refund and change the turn’s permission to Supervisor." },
      { id: "multi-agent", title: "Multi-agent simulation", href: "/assurance?tab=world&demo=1", docs: "/product/multi-agent",
        what: "Follows one request through several agents and finds the handoff where a value changed or an approval was skipped.",
        tryIt: "Choose Multi-agent, then Trace to step 2." },
      { id: "agent-team", title: "Executable agent teams", href: "/assurance?tab=world&demo=1", docs: "/product/agent-team",
        what: "Runs a team of five agents that share an order. Fix one agent and replay only from that point.",
        tryIt: "Choose Executable team, inspect Finance, then choose Replay from Finance." },
      { id: "custom-world", title: "Custom environments", href: "/assurance?tab=world&studio=1&demo=1", docs: "/product/custom-world",
        what: "Defines your own simulated tools, records and faults when the built-in shop doesn’t fit.",
        tryIt: "Change the fault to Timeout before commit and compare Before with After." },
      { id: "recordings", title: "Flight recorder", href: "/assurance?tab=world&recordings=1&demo=1", docs: "/product/recordings",
        what: "Saves a team’s decisions one by one, so you can go back to any step and try another path.",
        tryIt: "On Original, choose Replay from step 7 and compare the two outcomes." },
      { id: "concurrency", title: "Concurrent agents", href: "/assurance/concurrency?demo=1", docs: "/product/concurrency",
        what: "Shows what happens when several agents act on the same record at once, such as five refunds for one order.",
        tryIt: "Read how five agents overpaid by $580, then try a safer policy." },
      { id: "minimize", title: "Failure minimization", href: "/assurance/minimize?demo=1", docs: "/product/minimize",
        what: "Cuts a long failing conversation down to the few messages that cause the failure.",
        tryIt: "Select Minimize failure to go from 39 messages to four turns." },
      { id: "policy", title: "Policy studio", href: "/assurance?tab=policy&demo=1", docs: "/product/policy-studio",
        what: "Turns a written policy into tests, one clause at a time, and shows which clauses have evidence.",
        tryIt: "Select Violating beside clause 2." },
    ],
  },
  {
    title: "Run the workspace",
    intro: "Keys, data, people and billing.",
    stops: [
      { id: "api-keys", title: "API keys and models", href: "/settings/api-keys", docs: "/product/settings#api-keys",
        what: "An ingest key lets your agents send traces. Your own OpenRouter key turns on AI judges, diagnosis and audits. Without it, rule-based checks still work.",
        tryIt: "Create one ingest key per service, so you can revoke one without stopping the others." },
      { id: "model-providers", title: "ChatGPT and local models", href: "/settings/api-keys#model-providers", docs: "/product/model-providers",
        what: "On a self-hosted installation, the assistant can answer with your ChatGPT plan, Ollama or LM Studio instead of an OpenRouter key. These models read your traces but can’t change anything.",
        tryIt: "Connect one, then choose it under Workspace model beside the assistant’s message box." },
      { id: "ingestion", title: "Ingestion health", href: "/settings/ingestion", docs: "/product/settings#ingestion-health",
        what: "Shows when each agent last sent a trace and any errors on the way in. Look here first when traces are missing.",
        tryIt: "Choose Check connection to test the whole path." },
      { id: "github", title: "GitHub", href: "/settings/github", docs: "/product/fix-pull-requests",
        what: "Connects an agent to its repository, so an issue can propose a fix and open a draft pull request.",
        tryIt: "Connect one agent, then open an issue and choose Propose a fix." },
      { id: "data", title: "Data", href: "/settings/data", docs: "/product/settings#data",
        what: "What this workspace stores, with tools to add sample data, remove old agents or delete everything.",
        tryIt: "Expand Add sample data to this workspace if you want something to explore." },
      { id: "team", title: "Team", href: "/settings/team", docs: "/product/settings#team",
        what: "Invites people by email, sets what each person can do and shows owners who changed what.",
        tryIt: "Invite a teammate. A personal account needs a company organization first." },
      { id: "billing", title: "Usage and billing", href: "/settings/billing", docs: "/product/settings#usage--billing",
        what: "Counts this month’s traces against your plan, across every workspace in your organization.",
        tryIt: "Check how much of the month’s allowance is left." },
    ],
  },
];

export const stops = chapters.flatMap((c) => c.stops);
const ids = new Set(stops.map((s) => s.id));

export type Tour = { at: string | null; seen: string[] };
const fresh: Tour = { at: null, seen: [] };

/** Storage outlives deploys: drop stops that no longer exist instead of getting stuck on one. */
export function parseTour(raw: string | null): Tour {
  try {
    const saved = JSON.parse(raw ?? "null");
    if (!saved || !Array.isArray(saved.seen)) return fresh;
    return { at: ids.has(saved.at) ? saved.at : null, seen: [...new Set<string>(saved.seen)].filter((id) => ids.has(id)) };
  } catch {
    return fresh;
  }
}

const EVENT = "tracely:tour";
const memory = new Map<string, string>(); // Used when the browser blocks storage.

function read(key: string) {
  try { return localStorage.getItem(key) ?? memory.get(key) ?? null; } catch { return memory.get(key) ?? null; }
}

function write(key: string, tour: Tour) {
  const raw = JSON.stringify(tour);
  memory.set(key, raw);
  try { localStorage.setItem(key, raw); } catch {}
  window.dispatchEvent(new Event(EVENT));
}

function subscribe(changed: () => void) {
  window.addEventListener(EVENT, changed);
  window.addEventListener("storage", changed);
  return () => {
    window.removeEventListener(EVENT, changed);
    window.removeEventListener("storage", changed);
  };
}

// ponytail: per person and browser. Move to ui-prefs if it must follow them.
export function useTour(user?: string | null) {
  const key = "tracely.tour.v1:" + (user ?? "");
  const tour = parseTour(useSyncExternalStore(subscribe, () => read(key), () => null));
  return {
    ...tour,
    open: (id: string) => write(key, { at: id, seen: [...new Set([...tour.seen, id])] }),
    exit: () => write(key, { ...tour, at: null }),
    restart: () => write(key, { at: stops[0].id, seen: [stops[0].id] }),
  };
}
