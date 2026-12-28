export type Settings = {
  resource: "refund" | "seat";
  agents: number;
  interval: number;
  delay: number;
  guarded: boolean;
};

export type Outcome = "Committed" | "Duplicate" | "Conflict" | "Reused" | "Rejected" | "Skipped";

// The simulated ledger is append-only. Each row represents a promised external effect.
// The refund has one stable request key. Seat requests instead compete for a single seat.
export function simulateRace(config: Settings, seed: number) {
  const { resource, agents, interval, delay, guarded } = config;
  const refund = resource === "refund";
  // A fixed seed reproduces the same interleaving, including after toggling safeguards.
  let state = seed;
  function duration() {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return Math.max(1, Math.round(delay * (0.5 + state / 2 ** 32)));
  }
  const rows = Array.from({length:agents}, (_, i) => {
    const start = i * interval;
    return {
      agent: i + 1, start, finish: start + duration(),
      intent: refund ? "Refund $145 for A104" : "Reserve 14A for guest " + (i + 1),
      read: 0, before: 0, after: 0, outcome: "Skipped" as Outcome
    };
  });
  const events = rows.flatMap(row=>[
    {row, at:row.start, write:false}, {row, at:row.finish, write:true}
  ]);
  // At equal timestamps all reads precede writes. Agent number breaks remaining ties.
  events.sort((a,b)=>a.at-b.at || Number(a.write)-Number(b.write) || a.row.agent-b.row.agent);
  const ledger: number[] = [];
  for(const {row,write} of events){
    if(!write) {
      row.read = ledger.length;
      continue;
    }
    row.before = ledger.length;
    if (row.read === 0) {
      if (guarded && row.before > 0) {
        row.outcome = refund ? "Reused" : "Rejected";
      } else {
        row.outcome = !row.before ? "Committed" : refund ? "Duplicate" : "Conflict";
        ledger.push(row.agent);
      }
    }
    row.after = ledger.length;
  }
  return {seed, rows, ledger, violations:ledger.length-1, stale:rows.filter(r=>r.read!==r.before).length};
}

export function stressStudy(config:Settings) {
  const runs = Array.from({length:100}, (_,i)=>simulateRace(config, Math.imul(i+1,2654435761)>>>0));
  return {runs, failed:runs.filter(run=>run.violations>0).length};
}
