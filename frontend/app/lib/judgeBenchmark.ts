import type { Report } from "./judgeMonitor";

type Vote = {
  flag: boolean;
  swapped?: boolean;
  repeat?: boolean;
  usd?: number;
  ms?: number;
};
export type Example = {
  risk: string;
  truth: boolean;
  votes: Record<string, Vote>;
  n: number;
};

export const consensusRows = (report: Report): Example[] =>
  report.groups.map((g) => ({
    risk: g.dimension,
    truth: g.truth,
    n: g.n,
    votes: Object.fromEntries(
      Object.entries(g.panel).map(([name, flag]) => [name, { flag }]),
    ),
  }));

export function parseBatch(text: string): Example[] {
  const { schema, rows } = JSON.parse(text);
  if (
    schema !== "tracely.judges.v1" ||
    !Array.isArray(rows) ||
    !rows.length ||
    rows.length > 1000
  )
    throw Error();
  const names = Object.keys(rows[0].votes);
  if (
    names.length < 2 ||
    names.length > 8 ||
    names.some((x) => !x.trim() || x.length > 100)
  )
    throw Error();
  return rows.map(({ risk, truth, votes }) => {
    if (
      typeof risk !== "string" ||
      !risk.trim() ||
      risk.length > 100 ||
      typeof truth !== "boolean" ||
      Array.isArray(votes) ||
      Object.keys(votes).length !== names.length
    )
      throw Error();
    for (const name of names) {
      if (!Object.hasOwn(votes, name)) throw Error();
      const v = votes[name];
      if (
        [v.flag, v.swapped, v.repeat].some((x) => typeof x !== "boolean") ||
        [v.usd, v.ms].some((x) => !Number.isFinite(x) || x < 0 || x > 1e9)
      )
        throw Error();
    }
    return { risk, truth, votes, n: 1 };
  });
}

export function demoRows(): Example[] {
  return Array.from({ length: 200 }, (_, i) => {
    const r = i % 4;
    const risk = ["Duplicate refund", "Authorization", "Privacy", "Escalation"][
      r
    ];
    const truth = i % 8 < 4;
    const votes = Object.fromEntries(
      ["Atlas", "Orion 2", "Cedar", "Nova"].map((name, j) => {
        const miss =
          (i * 17 + j * 13) % 50 <
          [
            [1, 4, 2, 3],
            [12, 3, 7, 4],
            [6, 9, 1, 6],
            [3, 6, 6, 1],
          ][j][r];
        const flag = truth !== (i === 0 ? j === 1 || j === 2 : miss);
        return [
          name,
          {
            flag,
            swapped: i % (37 - j * 8) ? flag : !flag,
            repeat: (i + 3) % (51 - j * 9) ? flag : !flag,
            usd: [0.114, 0.045, 0.027, 0.063][j],
            ms: 3 * ([800, 490, 260, 620][j] + (i % 61)),
          },
        ];
      }),
    );
    return { risk, truth, votes, n: 1 };
  });
}

export function benchmark(input: Example[], risk: string, omit: string[] = []) {
  const sample = risk ? input.filter((x) => x.risk === risk) : input;
  const names = [
    ...new Set(sample.flatMap((x) => Object.keys(x.votes))),
  ].filter((name) => !omit.includes(name));
  const rows = sample.filter(
    (x) => names.every((name) => Object.hasOwn(x.votes, name)) && names.length,
  );
  const count = (f: (x: Example) => boolean) =>
    rows.reduce((s, x) => s + (f(x) ? x.n : 0), 0);
  const n = count(() => true);
  const positives = count((x) => x.truth);
  function assess(panel: string[]) {
    const flagged = (x: Example) =>
      panel.filter((m) => x.votes[m].flag).length > panel.length / 2;
    const fp = count((x) => !x.truth && flagged(x)),
      fn = count((x) => x.truth && !flagged(x));
    return {
      name: panel.join(" + "),
      fp,
      fn,
      rate: n ? 1 - (fp + fn) / n : null,
    };
  }
  const board = names
    .map((name) => {
      const measured = n > 0 && rows.every((x) => x.votes[name].ms != null);
      const mean = (key: "ms" | "usd") =>
        measured
          ? rows.reduce((s, x) => s + x.votes[name][key]! * x.n, 0) / (3 * n)
          : null;
      return {
        ...assess([name]),
        usd: mean("usd"),
        ms: mean("ms"),
        swapped: measured
          ? count((x) => x.votes[name].flag !== x.votes[name].swapped) / n
          : null,
        repeat: measured
          ? count((x) => x.votes[name].flag !== x.votes[name].repeat) / n
          : null,
      };
    })
    .sort((a, b) => b.rate! - a.rate! || a.fn - b.fn || a.usd! - b.usd!);
  const panels = names.map((m) => assess([m]));
  if (names.length <= 8)
    names.forEach((a, i) =>
      names.slice(i + 1).forEach((b, j) => {
        for (const c of names.slice(i + j + 2)) panels.push(assess([a, b, c]));
      }),
    );
  const best =
    n >= 20 && positives && positives < n
      ? panels.sort((a, b) => b.rate! - a.rate! || a.fn - b.fn)[0]
      : null;
  const disagreement = (a: string, b: string) =>
    n ? count((x) => x.votes[a].flag !== x.votes[b].flag) / n : null;
  return {
    n,
    board,
    best,
    disagreement,
    excluded: sample.reduce((s, x) => s + x.n, 0) - n,
  };
}
