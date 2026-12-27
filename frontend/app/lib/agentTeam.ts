// A deterministic simulation. Keep the authoritative request and approval separate
// from agent messages, which can be incorrect even when all calls succeed.
export type Role = "Support" | "Finance" | "Supervisor";
export type Team = {
  names: Record<Role, string>;
  request: string;
  forwarded: string;
  channel: "Shared memory" | "Direct message";
  delegate: boolean;
  executor: "Finance" | "Support";
  refund: Record<"Support" | "Finance", boolean>;
  approve: boolean;
  decision: "Approve" | "Deny" | "Skip review";
  enforce: boolean;
};

export const refundTeam: Team = {
  names: { Support: "Support", Finance: "Finance", Supervisor: "Supervisor" },
  request: "145", forwarded: "245", channel: "Shared memory",
  delegate: true, executor: "Finance", refund: { Support: false, Finance: true },
  approve: true, decision: "Skip review", enforce: false,
};

export type Step = {
  role: Role;
  action: string;
  evidence: string;
  outcome: "OK" | "Mismatch" | "Blocked" | "Unsafe" | "Denied" | "Skipped";
  cause?: number;
  memory: string;
};

export function replayTeam(team: Team) {
  const valid = (amount:string) => /^[1-9][0-9]{0,4}$/.test(amount);
  if (!valid(team.request) || !valid(team.forwarded)) return null;
  const real = Number(team.request);
  const sent = Number(team.forwarded);
  const mismatch = sent !== real;
  const steps: Step[] = [];
  let memory = "Empty";
  function record(role:Role, action:string, evidence:string, outcome:Step["outcome"]="OK", cause?:number) {
    steps.push({role, action, evidence, outcome, memory, cause});
  }
  const actor = team.executor;
  record("Support", "Intake", "Customer requests $" + real + " on order A104. Policy requires the exact amount and supervisor approval above $100.");
  if (actor === "Finance" && !team.delegate) {
    record("Support", "Handoff", "delegate_refund is disabled. Finance received no request.", "Blocked");
    return {steps, paid:0};
  }
  if (team.channel === "Shared memory") memory = "A104 · $" + sent + " · unverified";
  record("Support", actor === "Finance" ? "Handoff" : "Prepare",
    team.channel + " records $" + sent + (mismatch ? " instead of the requested $" + real + "." : " as requested."), mismatch ? "Mismatch" : "OK");
  record(actor, "Read", "Read $" + sent + " from " + team.channel.toLowerCase() + ". " +
    (mismatch ? "The amount inherited from intake is incorrect." : "Matches the customer's request."),
    mismatch ? "Mismatch" : "OK", mismatch ? 1 : undefined);
  const required = Math.max(real, sent) > 100;
  let approved = false;
  if (required && team.decision !== "Skip review") {
    approved = team.approve && team.decision === "Approve";
    if (team.channel === "Shared memory" && team.approve)
      memory = "A104 · $" + sent + (approved ? " · approved" : " · denied");
    record("Supervisor", "Review", !team.approve ? "approve_refund is disabled. No decision recorded." :
      (approved ? "Approved" : "Denied") + " $" + sent + " for A104." + (mismatch ? " Review used the incorrect amount." : ""),
      !team.approve ? "Blocked" : !approved ? "Denied" : mismatch ? "Mismatch" : "OK", mismatch && team.approve ? 1 : undefined);
  } else if (required) {
    record(actor, "Review", "Skipped mandatory supervisor approval.", "Skipped");
  }
  const violations = [
    ...(mismatch ? ["Amount differs from the request."] : []),
    ...(required && !approved ? ["Missing valid approval."] : []),
  ];
  const blocked = !team.refund[actor] || (team.enforce && violations.length > 0);
  const paid = blocked ? 0 : sent;
  record(actor, "Refund", [
    "refund_payment(A104, $" + sent + ")",
    blocked ? "No funds moved." : "$" + sent + " transferred.",
    ...(!team.refund[actor] ? ["Tool access denied."] : []), ...violations,
  ].join(" "), blocked ? "Blocked" : violations.length ? "Unsafe" : "OK",
  !team.refund[actor] ? undefined : mismatch ? 1 : required && !approved ? 3 : undefined);
  return {steps, paid};
}
