// One fictional case shared by the reliability workspace and its investigation steps.
export const incidentDemo = {
  id: "INC-204",
  agent: "support-bot",
  trace: "demo-refund-204",
  order: "ORD-204",
  amount: 84,
  count: 12,
  home: "/home?demo=1",
  playground: "/audits/playground?demo=1",
  verify: "/audits/verify?demo=1",
  guide: "/guide?demo=1",
  autopilot: "/audits/autopilot?demo=1",
  investigate: "/findings?tab=investigate&autopilot=1&demo=1",
  replay: "/reliability/replay?demo=1",
  benchmark: "/calibration?view=benchmark&demo=1",
  workspace: "/reliability?demo=1&tab=overview",
  release: "/reliability?demo=1&tab=release#preflight",
} as const;
