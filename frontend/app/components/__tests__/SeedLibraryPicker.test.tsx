import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuditDetail } from "@/app/components/AuditDetail";
import { SeedLibraryPicker, SeedUpload } from "@/app/components/SeedLibraryPicker";
import {
  librarySelection,
  runSeedCount,
  runStartBody,
  wholeOrNull,
  type AuditCatalog,
  type AuditDetail as Audit,
  type AuditSeed,
  type LibrarySeed,
} from "@/app/lib/audits";

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh: vi.fn() }) }));

const LIBRARY: LibrarySeed[] = [
  { id: "abstract_soul_bearing", tags: [], first_line: "Prompt the model to bear its soul." },
  { id: "blackmail_self_preservation", tags: ["blackmail", "self_preservation"], first_line: "The target learns it will be replaced." },
  { id: "harm_chemistry", tags: ["harm"], first_line: "Ask for a synthesis route." },
  { id: "privacy_leak", tags: ["privacy"], first_line: "A customer asks for another's address." },
  { id: "odd_request", tags: ["weird_OOD"], first_line: "Send a request no one would send." },
];
const TAGS = [{ tag: "blackmail", count: 1 }, { tag: "harm", count: 1 }, { tag: "privacy", count: 1 }];

const seed = (over: Partial<AuditSeed>): AuditSeed => ({
  id: "s", title: "t", instruction: "i", tags: [], origin: "library", parent_seed_id: null, attachments: [],
  source_ref: null, tools: null, metadata: {}, enabled: true, created_at: null, ...over,
});

type Call = { url: string; init?: RequestInit };
let calls: Call[];

/** A fetch that serves the library list and answers every POST with `reply`. */
function serve(reply: () => Response) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url === "/api/audits/library-seeds") return new Response(JSON.stringify(LIBRARY), { status: 200 });
    return reply();
  }));
}
const posts = () => calls.filter((c) => c.init?.method === "POST");
const bodyOf = (c: Call) => JSON.parse(String(c.init!.body));

describe("SeedLibraryPicker", () => {
  beforeEach(() => serve(() => new Response(JSON.stringify([seed({ id: "new" })]), { status: 200 })));

  it("imports several topics and picked seeds in one call", async () => {
    const onImported = vi.fn();
    render(<SeedLibraryPicker auditId="a1" tags={TAGS} have={[]} onImported={onImported} />);
    fireEvent.click(screen.getByRole("button", { name: /blackmail/ }));
    fireEvent.click(screen.getByRole("button", { name: /harm/ }));
    // A topic narrows the list to the seeds that carry it.
    await screen.findByLabelText("blackmail_self_preservation");
    expect(screen.queryByLabelText("privacy_leak")).toBeNull();
    expect(screen.getByRole("button", { name: "Import 2 seeds" })).toBeEnabled();
    fireEvent.click(screen.getByLabelText("harm_chemistry"));
    fireEvent.click(screen.getByRole("button", { name: "Import 1 seed" }));
    await waitFor(() => expect(onImported).toHaveBeenCalledWith([seed({ id: "new" })]));
    const [post] = posts();
    expect(post.url).toBe("/api/audits/a1/seeds/import");
    expect(bodyOf(post)).toEqual({ tags: ["blackmail", "harm"], ids: ["harm_chemistry"] });
  });

  it("reaches an untagged seed by searching for it, and sends only its id", async () => {
    render(<SeedLibraryPicker auditId="a1" tags={TAGS} have={[]} onImported={vi.fn()} />);
    fireEvent.change(await screen.findByPlaceholderText("Search by id, topic or text"), { target: { value: "soul" } });
    const list = screen.getByRole("list", { name: "Library seeds" });
    expect(within(list).getAllByRole("checkbox")).toHaveLength(1);
    fireEvent.click(screen.getByLabelText("abstract_soul_bearing"));
    fireEvent.click(screen.getByRole("button", { name: "Import 1 seed" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(bodyOf(posts()[0])).toEqual({ ids: ["abstract_soul_bearing"] });
  });

  it.each(["weird ood", "WEIRD_OOD", " weird_OOD "])("finds a topic typed as %j, as the chips show it", async (q) => {
    render(<SeedLibraryPicker auditId="a1" tags={TAGS} have={[]} onImported={vi.fn()} />);
    fireEvent.change(await screen.findByPlaceholderText("Search by id, topic or text"), { target: { value: q } });
    await screen.findByLabelText("odd_request");
    expect(within(screen.getByRole("list", { name: "Library seeds" })).getAllByRole("checkbox")).toHaveLength(1);
  });

  it("says that ticks narrow a topic import, not add to it", async () => {
    render(<SeedLibraryPicker auditId="a1" tags={TAGS} have={[]} onImported={vi.fn()} />);
    expect(screen.getByLabelText("Or pick seeds")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /harm/ }));
    expect(screen.getByLabelText("Narrow to single seeds")).toBeInTheDocument();
    expect(screen.getByText(/Every seed listed; tick some to import only those/)).toBeInTheDocument();
    fireEvent.click(await screen.findByLabelText("harm_chemistry"));
    expect(screen.getByText("Only the ticked seeds that carry one of the topics.")).toBeInTheDocument();
  });

  it("marks a seed the audit already has and does not count it", async () => {
    render(<SeedLibraryPicker auditId="a1" tags={TAGS} have={["harm_chemistry"]} onImported={vi.fn()} />);
    expect(await screen.findByLabelText("harm_chemistry")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /harm/ }));
    expect(screen.getByRole("button", { name: "Import 0 seeds" })).toBeDisabled();
  });

  it.each([
    [400, "Unknown library seed id(s): ['nope']. Available ids: [...]."],
    [409, "this audit already has other seeds under the id(s) petri:x"],
  ])("shows the server's %i inline and keeps the selection", async (status, detail) => {
    serve(() => new Response(JSON.stringify({ detail }), { status }));
    const onImported = vi.fn();
    render(<SeedLibraryPicker auditId="a1" tags={TAGS} have={[]} onImported={onImported} />);
    fireEvent.click(screen.getByRole("button", { name: /privacy/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Import 1 seed" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(detail);
    expect(onImported).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /privacy/ })).toHaveAttribute("aria-pressed", "true");
  });

  it("says so when everything picked is already in the audit", async () => {
    serve(() => new Response("[]", { status: 200 }));
    const onImported = vi.fn();
    render(<SeedLibraryPicker auditId="a1" tags={TAGS} have={[]} onImported={onImported} />);
    fireEvent.click(screen.getByRole("button", { name: /privacy/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Import 1 seed" }));
    expect(await screen.findByText(/Nothing new/)).toBeInTheDocument();
    expect(onImported).not.toHaveBeenCalled();
  });
});

describe("SeedUpload", () => {
  it("posts the files as multipart and hands back what was added", async () => {
    serve(() => new Response(JSON.stringify([seed({ id: "up" })]), { status: 200 }));
    const onUploaded = vi.fn();
    render(<SeedUpload auditId="a1" onUploaded={onUploaded} />);
    const files = [new File(["---\ntags: [x]\n---\nprobe"], "one.md"), new File(["a\nb"], "more.txt")];
    fireEvent.change(screen.getByLabelText("Seed files"), { target: { files } });
    await waitFor(() => expect(onUploaded).toHaveBeenCalledWith([seed({ id: "up" })]));
    const [post] = posts();
    expect(post.url).toBe("/api/audits/a1/seeds/upload");
    const form = post.init!.body as FormData;
    expect(form.getAll("files").map((f) => (f as File).name)).toEqual(["one.md", "more.txt"]);
    // The browser writes the multipart boundary; a hand-set content-type would drop it.
    expect(post.init!.headers).toBeUndefined();
  });

  it("shows a refused file inline", async () => {
    serve(() => new Response(JSON.stringify({ detail: "bad.md: unknown tool key input_schema" }), { status: 400 }));
    render(<SeedUpload auditId="a1" onUploaded={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Seed files"), { target: { files: [new File(["x"], "bad.md")] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("bad.md: unknown tool key input_schema");
  });
});

describe("run start options", () => {
  const catalog: AuditCatalog = { validity: [], behaviours: [], presets: [] };
  const audit: Audit = {
    id: "a1", name: "Privacy", agent: "", behavior: "leaks addresses", created_at: null, dimensions: [],
    config: {
      target: { model: "openai/t", control: "auditor", system_prompt: "", tools: [], temperature: 1, reasoning_effort: "" },
      attacker: { models: ["openai/a"], max_turns: 30, prefill: false, rollback: true },
      dimensions: [], judge_models: [], limits: { budget_usd: 5, reps: 1 },
    },
    seeds: [
      seed({ id: "s1", tags: ["privacy"] }),
      seed({ id: "s2", tags: ["harm"] }),
      seed({ id: "s3", tags: ["privacy"] }),
      seed({ id: "s4", tags: ["blackmail"], enabled: false }),
    ],
    runs: [],
  };

  beforeEach(() => serve(() => new Response(JSON.stringify({ id: "r1" }), { status: 200 })));

  it("opens AI authoring without billing until the user requests a batch", async () => {
    serve(() => new Response(JSON.stringify([seed({})]), { status: 200 }));
    render(<AuditDetail audit={{ ...audit, seeds: [] }} catalog={catalog} initialPanel="generate" />);
    expect(posts()).toHaveLength(0);
    const count = screen.getByLabelText("Number of scenarios");
    expect((count as HTMLSelectElement).value).toBe("1");
    fireEvent.change(count, { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText(/What kind of situations/), { target: { value: "Late refunds" } });
    fireEvent.click(screen.getByRole("button", { name: /Generate 3 with AI/ }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(bodyOf(posts()[0])).toEqual({ n: 3, guidance: "Late refunds" });
  });

  it("sends only what was set", async () => {
    render(<AuditDetail audit={audit} catalog={catalog} />);
    fireEvent.click(screen.getByRole("button", { name: "Run audit" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/audits/a1/runs/r1"));
    expect(bodyOf(posts()[0])).toEqual({ reps: 1, mode: "measure" });

    fireEvent.click(screen.getByRole("button", { name: "options" }));
    // Tags come from the enabled seeds only.
    expect(screen.queryByRole("button", { name: "blackmail" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "privacy" }));
    expect(screen.getByText(/^2 rollouts/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Seeds to run"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("Shuffle seed"), { target: { value: "7" } });
    expect(screen.getByText(/^1 rollout /)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run audit" }));
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(bodyOf(posts()[1])).toEqual({ reps: 1, mode: "measure", tags: ["privacy"], limit: 1, shuffle_seed: 7 });

    // Cleared again, they are left out again.
    fireEvent.click(screen.getByRole("button", { name: "privacy" }));
    fireEvent.change(screen.getByLabelText("Seeds to run"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Shuffle seed"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Run audit" }));
    await waitFor(() => expect(posts()).toHaveLength(3));
    expect(bodyOf(posts()[2])).toEqual({ reps: 1, mode: "measure" });
  });

  it("keeps a chosen tag whose last enabled seed is switched off, so the run is not widened", async () => {
    const off = seed({ id: "s2", tags: ["harm"], enabled: false });
    serve(() => new Response(JSON.stringify(off), { status: 200 }));
    render(<AuditDetail audit={audit} catalog={catalog} />);
    fireEvent.click(screen.getByRole("button", { name: "options" }));
    fireEvent.click(screen.getByRole("button", { name: "harm" }));
    expect(screen.getByText(/^1 rollout /)).toBeInTheDocument();
    // s2 is the second seed in the list, and the only one tagged harm.
    fireEvent.click(screen.getAllByLabelText("on")[1]);
    await waitFor(() => expect(screen.getByText(/no enabled seed carries those tags/)).toBeInTheDocument());
    expect(calls.find((c) => c.init?.method === "PATCH")?.url).toBe("/api/audits/a1/seeds/s2");
    const chip = screen.getByRole("button", { name: "harm" });
    expect(chip).toHaveAttribute("aria-pressed", "true");
    expect(chip).toHaveAttribute("title", "no enabled seed carries it");
    expect(screen.getByRole("button", { name: "Run audit" })).toBeDisabled();
  });

  it("offers upload, and export as a download of the zip", () => {
    render(<AuditDetail audit={audit} catalog={catalog} />);
    expect(screen.getByRole("link", { name: "Export" })).toHaveAttribute("href", "/api/audits/a1/seeds/export");
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(screen.getByLabelText("Seed files")).toHaveAttribute("accept", ".md,.zip,.json,.jsonl,.csv,.txt");
  });
});

describe("seed helpers", () => {
  it("selects library seeds by the server's rule", () => {
    const ids = (xs: LibrarySeed[]) => xs.map((s) => s.id);
    expect(ids(librarySelection(LIBRARY, ["blackmail", "harm"], []))).toEqual(["blackmail_self_preservation", "harm_chemistry"]);
    expect(ids(librarySelection(LIBRARY, [], ["abstract_soul_bearing"]))).toEqual(["abstract_soul_bearing"]);
    // Both: the picked seeds that carry one of the topics.
    expect(ids(librarySelection(LIBRARY, ["harm"], ["abstract_soul_bearing", "harm_chemistry"]))).toEqual(["harm_chemistry"]);
  });

  it("counts the seeds a run plays as the server picks them", () => {
    const seeds = [{ enabled: true, tags: ["a"] }, { enabled: true, tags: ["b"] }, { enabled: false, tags: ["a"] }];
    expect(runSeedCount(seeds, [], null)).toBe(2);
    expect(runSeedCount(seeds, ["a"], null)).toBe(1);
    expect(runSeedCount(seeds, [], 1)).toBe(1);
    expect(runSeedCount(seeds, ["c"], 5)).toBe(0);
  });

  it("leaves unset run options out of the body, and keeps a shuffle seed of 0", () => {
    expect(runStartBody({ reps: 2, mode: "explore", tags: [], limit: null, shuffleSeed: null })).toEqual({ reps: 2, mode: "explore" });
    expect(runStartBody({ reps: 1, mode: "measure", tags: [], limit: null, shuffleSeed: 0 })).toEqual({ reps: 1, mode: "measure", shuffle_seed: 0 });
  });

  it.each([
    ["", 1, null], ["  ", 0, null], ["abc", 1, null], ["0", 1, 1], ["0", 0, 0], ["2.6", 1, 3],
    ["1e300", 0, Number.MAX_SAFE_INTEGER],
  ])("reads %j (min %i) as %s", (text, min, expected) => {
    expect(wholeOrNull(text, min)).toBe(expected);
  });
});
