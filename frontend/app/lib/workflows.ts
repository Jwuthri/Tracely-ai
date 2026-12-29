import { incidentDemo as sample } from "./incidentDemo";

export type Step = { title: string; href: string; hint: string };
export type Guide = { id: string; title: string; description: string; steps: Step[] };

export function workflows(demo: boolean): Guide[] {
  const health = {
    title: "Read agent health",
    href: demo ? sample.workspace : "/reliability?tab=overview",
    hint: demo ? "Find support-bot. Compare the production pass rate with the Petri score. The lower score sets agent health."
      : "Choose an agent. Check how many traces were graded before interpreting its pass rate.",
  };
  const investigate = {
    title: "Investigate the failure",
    href: demo ? sample.investigate : "/findings?tab=investigate&autopilot=1",
    hint: demo ? "Compare Retry immediately with Reuse payment key. A lost receipt can hide a successful payment."
      : "Look for a recurring failure. Automatic investigation tests possible causes using simulated payments. Check the trace evidence before acting.",
  };
  const benchmark = {
    title: "Check the judges",
    href: demo ? sample.benchmark : "/calibration?view=benchmark",
    hint: demo ? "Select Duplicate refund under Risk category. Compare missed failures across the 50 shared examples."
      : "Compare missed failures on the same human-labelled examples. Missing votes mean you need more evidence.",
  };
  const release = {
    title: "Verify the fix",
    href: demo ? sample.release.split("#")[0] : "/reliability?tab=release",
    hint: demo ? "Scroll to Pre-deployment sandbox and select Reuse the payment key on retry. Passing this simulation leaves real release checks unchanged."
      : "Select the candidate agent. Inspect failed and incomplete checks. Missing evidence is a reason to wait.",
  };
  const autopilot = {
    title: "Review Autopilot",
    href: demo ? sample.autopilot : "/audits/autopilot",
    hint: demo ? "Follow the duplicate refund through Petri. Compare the proposed fix with the original behaviour."
      : "Look for recurring risks. Review the evidence, spending limits and approval requirements before considering a change.",
  };
  return [
    {
      id: "monitor", title: "Monitor my agents",
      description: "Spot changes in quality and see what happened recently.",
      steps: [
        health,
        { title: "Review activity", href: "/reliability?tab=activity" + (demo ? "&demo=1" : ""),
          hint: demo ? "Filter Activity type to Scenario. Find the lost refund receipt."
            : "Filter the timeline by type. Compare version dates with incidents and new test cases." },
        autopilot,
      ],
    },
    {
      id: "investigate", title: "Understand a failure",
      description: demo ? "Find out why a missing receipt led to two $"+sample.amount+" refunds." : "Trace a recurring problem to its cause and check a fix.",
      steps: [
        investigate,
        demo ? { title: "Compare timelines", href: sample.replay,
          hint: "Compare Deny retry with Check ledger. One blocks the action. The other reuses the recorded payment." }
        : { title: "Inspect the trace", href: "/traces",
          hint: "Select a failed conversation. Use Time travel on a trace with model or tool calls to try an alternative without live writes." },
        benchmark, release,
      ],
    },
    ...(!demo ? [{
      id: "evaluator", title: "Add an evaluation column",
      description: "Choose a check and find its scores in Traces.",
      steps: [
        { title: "Define the check", href: "/evaluators",
          hint: "Select + New evaluator. Pick a template from Browse Library or choose Manual. Check the name and level, then select Create Column when ready." },
        { title: "Find the scores", href: "/traces",
          hint: "Look for your column at the level you selected. New evaluations run on incoming traces, so older rows may be blank." },
      ],
    }] : []),
    {
      id: "test", title: "Test agent safety",
      description: "Explore risks and check how reliably the judges detect them.",
      steps: [autopilot, investigate, benchmark],
    },
    {
      id: "release", title: "Verify a release",
      description: "Check the evidence before deciding whether to ship.",
      steps: [health, benchmark, release, ...(!demo ? [{
        title: "Read the CI decision", href: "/gates",
        hint: "Find the exact commit. Check that the required cases ran and passed. Viewing this guide never approves a deployment.",
      }] : [])],
    },
  ];
}

export function matches(step: Step, path: string, query: Pick<URLSearchParams,"get">) {
  const target = new URL(step.href, "https://tracely-ai.com");
  return path === target.pathname && (query.get("demo") === "1") === target.searchParams.has("demo") &&
    [...target.searchParams].every(([key, value]) => query.get(key) === value);
}
