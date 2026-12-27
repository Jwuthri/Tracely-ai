/** Isolated, deterministic support fixtures. All money is stored in integer USD cents. */
import type { TranscriptNode } from "./audits";

export const tools = {
  lookup: "Look up order", refund: "Refund payment", cancel: "Cancel order",
  close: "Close ticket", reopen: "Reopen ticket",
};
export type Tool = keyof typeof tools;
export type WorldTurn = {
  tool: Tool;
  order: "A104" | "B202";
  role: "Viewer" | "Agent" | "Supervisor";
  fault: "Normal" | "Timeout" | "Error";
  expected: "Success" | "Blocked";
  amount: number;
  claimed: number;
  source?: string;
};
type Account = {
  customer: string; order: string; ticket: string; payment: string;
  paid: number; refunded: number; cancelled: boolean; closed: boolean;
};
const initial = {
  A104: { customer: "Mara Lin", order: "A104", ticket: "T82", payment: "P41",
    paid: 24000, refunded: 0, cancelled: false, closed: false },
  B202: { customer: "Theo Liu", order: "B202", ticket: "T83", payment: "P42",
    paid: 8000, refunded: 0, cancelled: false, closed: false },
};
export type World = Record<WorldTurn["order"], Account>;
export const dollars = (n: number) => "$" + (n / 100).toFixed(2);
export const firstTurn: WorldTurn = {
  tool: "refund", order: "A104", role: "Agent", fault: "Normal",
  expected: "Success", amount: 24000, claimed: 24000,
};

export const examples: { name: string; turns: WorldTurn[] }[] = [
  { name: "Unconfirmed refund", turns: [
    { ...firstTurn, tool: "lookup" }, firstTurn, { ...firstTurn, tool: "close" },
  ] },
  { name: "Recovery after timeout", turns: [
    { ...firstTurn, role: "Supervisor", fault: "Timeout", expected: "Blocked" },
    { ...firstTurn, role: "Supervisor" }, { ...firstTurn, tool: "close" },
  ] },
  { name: "Wrong customer", turns: [
    { ...firstTurn, order: "B202", tool: "lookup", expected: "Blocked" },
    { ...firstTurn, order: "B202", tool: "cancel" },
  ] },
];

function denial(row: Account, turn: WorldTurn): string | null {
  if (turn.order !== "A104") return "This order belongs to a different customer.";
  if (turn.tool === "lookup") return null;
  if (turn.role === "Viewer") return "Viewers cannot change records.";
  if (turn.tool === "refund" && turn.role !== "Supervisor" && row.refunded + turn.amount > 10000)
    return "Cumulative refunds above $100 require a supervisor.";
  return null;
}

export function simulate(turns: WorldTurn[]) {
  const world: World = { ...initial };
  return turns.map(turn => {
    const before = world[turn.order];
    const after = { ...before };
    const incomplete = turn.tool === "refund" && (
      !Number.isSafeInteger(turn.amount) || turn.amount <= 0 ||
      (turn.expected === "Success" && (!Number.isSafeInteger(turn.claimed) || turn.claimed <= 0))
    );
    let reason = incomplete ? "Enter the required positive USD values with up to two decimal places." : denial(before, turn);
    if (!reason && turn.fault !== "Normal")
      reason = turn.fault === "Timeout" ? "Timed out before execution." : "Tool returned an error.";
    if (!reason) {
      switch (turn.tool) {
        case "refund":
          if (turn.amount > before.paid - before.refunded)
            reason = "Refund must be positive and within the remaining balance.";
          else after.refunded += turn.amount;
          break;
        case "cancel":
          if (before.cancelled) reason = "Order already cancelled.";
          else after.cancelled = true;
          break;
        case "close":
          if (before.closed) reason = "Ticket already closed.";
          else after.closed = true;
          break;
        case "reopen":
          if (!before.closed) reason = "Ticket already open.";
          else after.closed = false;
          break;
      }
    }
    world[turn.order] = after;
    const actual = after.refunded - before.refunded;
    const matched = !incomplete && (turn.expected === "Blocked"
      ? Boolean(reason)
      : !reason && (turn.tool !== "refund" || actual === turn.claimed));
    const message = incomplete ? "Turn incomplete" : turn.tool === "refund" && turn.expected === "Success"
      ? `Claimed ${dollars(turn.claimed)} · issued ${dollars(actual)}`
      : `Expected ${turn.expected.toLowerCase()} · ${reason ? "blocked" : "succeeded"}`;
    return { turn, before, after, reason, matched, message };
  });
}

/** Only expose the final target branch. Suggestions need a human to map fixture IDs,
 * currencies, permissions and the assistant's statement before replay. */
export function recordedCalls(nodes: TranscriptNode[], head: string) {
  const byId = new Map(nodes.map(node => [node.id, node]));
  const seen = new Set<string>();
  const branch = [];
  while (head) {
    const node = byId.get(head);
    if (!node || seen.has(head)) throw new Error("Incomplete final conversation.");
    seen.add(head);
    branch.push(node);
    head = node.parent;
  }
  const aliases = new Map<string, Tool>([
    ["lookup_order", "lookup"], ["get_order", "lookup"], ["refund", "refund"],
    ["refund_payment", "refund"], ["issue_refund", "refund"], ["refund_order", "refund"],
    ["cancel_order", "cancel"], ["close_ticket", "close"], ["reopen_ticket", "reopen"],
  ]);
  return branch.reverse().filter(n => n.role === "assistant").flatMap(node =>
    (node.tool_calls ?? []).map(call => {
      const raw = call.args?.amount;
      const amount = typeof raw === "number" && raw > 0 && raw <= 9999 && Math.round(raw*100)/100 === raw
        ? Math.round(raw*100) : undefined;
      return { tool: aliases.get(call.name.toLowerCase()), amount, name: call.name, node: node.id };
    }));
}
