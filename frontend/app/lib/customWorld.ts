type Row = Record<string, string>;
type Rule = { key: string; allow: boolean; when: Row; write: Row; fault: keyof typeof faults };
type Tool = {
  name: string;
  description: string;
  parameters: { type: string; properties: Record<string, { type: string }>; required?: string[] };
};
export type Fixture = { tools: Tool[]; rules: Record<string, Rule>; records: Record<string, Row> };
export const faults = {
  none: "Normal response",
  timeout: "Timeout before commit",
  after_commit: "Lost response after commit",
  stale: "Return old state after commit",
};
export const key = (k: unknown): k is string => typeof k === "string" && /^[a-zA-Z0-9_-]{1,64}$/.test(k);
const object = (v: unknown) => !!v && typeof v === "object" && !Array.isArray(v);
const row = (r: Row) =>
  object(r) &&
  Object.keys(r).length <= 16 &&
  Object.entries(r).every(
    ([k, v]) => key(k) && typeof v === "string" && !v.includes("\0") && [...v].length <= 160,
  );

export function validate(f: Fixture) {
  if (
    !object(f.records) ||
    !Object.keys(f.records).length ||
    Object.keys(f.records).length > 20 ||
    !Object.entries(f.records).every(([k, r]) => key(k) && row(r))
  )
    throw Error("Provide 1–20 records with up to 16 string fields each.");
  if (
    !Array.isArray(f.tools) ||
    !f.tools.length ||
    f.tools.length > 12 ||
    new Set(f.tools.map((t) => t.name)).size !== f.tools.length ||
    !object(f.rules) ||
    Object.keys(f.rules).length !== f.tools.length
  )
    throw Error("Provide 1–12 unique tools and a rule for each.");
  for (const t of f.tools) {
    const r = f.rules[t.name];
    if (
      !key(t.name) ||
      typeof (t.description ?? "") !== "string" ||
      !Object.hasOwn(f.rules, t.name) ||
      !r ||
      !key(r.key) ||
      typeof r.allow !== "boolean" ||
      !row(r.when) ||
      !row(r.write) ||
      typeof r.fault !== "string" ||
      !Object.hasOwn(faults, r.fault) ||
      t.parameters?.type !== "object" ||
      t.parameters.properties?.[r.key]?.type !== "string"
    )
      throw Error("Check the rule and string ID parameter for " + t.name);
  }
  return f;
}

// Read schema declarations only. Never resolve references or copy server URLs.
export function imported(raw: string): Fixture {
  if (raw.length > 100000) throw Error("Use inline schemas under 100 KB.");
  const data = JSON.parse(raw, (name, value) => {
    if (name === "$ref") throw Error("Use inline schemas under 100 KB.");
    return value;
  });
  const list = data.paths
    ? Object.values<Record<string, any>>(data.paths).flatMap((path) =>
        Object.entries(path)
          .filter(([method]) => ["get", "post", "put", "patch", "delete"].includes(method))
          .map(([, op]) => {
            const body = op.requestBody?.content?.["application/json"]?.schema;
            const params = [...(path.parameters ?? []), ...(op.parameters ?? [])].filter((p) =>
              ["path", "query"].includes(p.in),
            );
            return {
              name: op.operationId,
              description: op.summary ?? op.description,
              parameters: {
                type: "object",
                properties: {
                  ...body?.properties,
                  ...Object.fromEntries(params.map((p) => [p.name, p.schema])),
                },
                required: [
                  ...new Set([
                    ...(body?.required ?? []),
                    ...params.filter((p) => p.required).map((p) => p.name),
                  ]),
                ],
              },
            };
          }),
      )
    : (data.result?.tools ?? data.tools ?? (Array.isArray(data) ? data : [data]));
  if (!Array.isArray(list)) throw Error("Expected a list of tool declarations.");
  const tools: Tool[] = list.map((item: { function?: Tool; inputSchema?: Tool["parameters"] } & Tool) => {
    const { name, description = "", parameters } = item.function ?? item;
    return { name, description, parameters: parameters ?? item.inputSchema };
  });
  const rules = Object.fromEntries(
    tools.map((t) => {
      const field = Object.keys(t.parameters?.properties ?? {}).find(
        (k) => key(k) && t.parameters.properties[k]?.type === "string",
      );
      if (!key(t.name) || !field)
        throw Error("Each tool needs a name or operationId and a string ID parameter.");
      return [t.name, { key: field, allow: false, when: {}, write: {}, fault: "none" as const }];
    }),
  );
  return validate({ tools, rules, records: { F42: { status: "booked" } } });
}

export const travel = imported(
  JSON.stringify(
    ["cancel_booking", "get_booking"].map((name) => ({
      name,
      description: name.replace("_", " "),
      parameters: {
        type: "object",
        properties: { booking_id: { type: "string" } },
        required: ["booking_id"],
      },
    })),
  ),
);
Object.assign(travel.rules.cancel_booking, {
  allow: true,
  when: { status: "booked" },
  write: { status: "cancelled" },
  fault: "after_commit",
});
travel.rules.get_booking.allow = true;

export type Step = { name: string; id: string };
export function replay(f: Fixture, steps: Step[]) {
  const records = new Map(Object.entries(f.records));
  return steps.map(({ id, name }) => {
    const before = records.get(id);
    const r = f.rules[name];
    const error = (message: string) => ({ before, after: before, message, diverged: false });
    if (!Object.hasOwn(f.rules, name) || !r.allow) return error("Permission denied.");
    if (!before) return error("Unknown record.");
    if (Object.entries(r.when).some(([k, v]) => before[k] !== v)) return error("Precondition failed.");
    if (r.fault === "timeout") return error("Timed out before commit.");
    const after = { ...before, ...r.write };
    if (Object.keys(after).length > 16) return error("Record field limit exceeded.");
    records.set(id, after);
    const lost = r.fault === "after_commit";
    const stale = r.fault === "stale";
    return {
      before,
      after,
      message: lost
        ? "Response lost. Commit status unknown."
        : JSON.stringify({ id, record: stale ? before : after }),
      diverged: (lost || stale) && Object.entries(after).some(([k, v]) => before[k] !== v),
    };
  });
}
