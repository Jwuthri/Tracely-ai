export type Example = {
  input: unknown;
  expected: unknown;
  category?: string;
  split?: string;
  review?: string;
  note?: string;
};
export type DatasetVersion = {
  name: string;
  version: number;
  size: number;
  created_at: string;
  digest: string;
};

/** Text as is, everything else as readable JSON. */
export const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2));

/** A row nobody has touched yet. Never saved. */
export const isBlank = (r: Example) =>
  r.input === "" && r.expected === null && Object.keys(r).length === 2;

/** Column names of an import file, for the mapping step. The server does the real parsing, so
 *  anything unreadable returns [] and the server's message explains the problem. */
export function columns(text: string, format: "csv" | "jsonl"): string[] {
  const body = text.replace(/^\uFEFF/, "");
  const found = new Set<string>();
  if (format === "csv") {
    const cell = /(?:"((?:[^"]|"")*)"|([^,\r\n]*))(,|\r?\n|$)/y;
    for (let m = cell.exec(body); m; m = cell.exec(body)) {
      found.add(m[1]?.replaceAll('""', '"') ?? m[2]);
      if (m[3] !== ",") break;
    }
  } else {
    // ponytail: the first 100 rows are enough to name the columns
    for (const line of body.split("\n").filter((l) => l.trim()).slice(0, 100)) {
      try {
        Object.keys(JSON.parse(line)).forEach((k) => found.add(k));
      } catch {
        return [];
      }
    }
  }
  found.delete("");
  return [...found];
}

const INPUTS = ["input", "question", "prompt", "query", "message", "text"];
const EXPECTED = ["expected", "answer", "output", "label", "reference", "target", "completion"];
/** Best guess at which columns hold the input and the expected answer ("" = none). */
export function guess(names: string[]) {
  const pick = (wanted: string[]) =>
    wanted.map((w) => names.find((n) => n.trim().toLowerCase() === w)).find((n) => n !== undefined);
  const input = pick(INPUTS) ?? names[0] ?? "";
  const expected = pick(EXPECTED) ?? "";
  return { input, expected: expected === input ? "" : expected };
}
