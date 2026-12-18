import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProjectModelsPanel } from "@/app/components/ProjectModelsPanel";

const qwen = {
  id: "qwen/qwen3.7-vl", name: "Qwen: Qwen3.7 VL", vendor: "qwen", context_length: 262144,
  prompt_per_mtok: 0.2, completion_per_mtok: 0.8,
  input_modalities: ["text", "image", "video"], output_modalities: ["text"],
};
const voxtral = {
  id: "mistralai/voxtral-small", name: "Mistral: Voxtral Small", vendor: "mistralai", context_length: 32000,
  prompt_per_mtok: 0.1, completion_per_mtok: 0.3,
  input_modalities: ["text", "audio"], output_modalities: ["text"],
};
const luna = {
  id: "openai/gpt-6-luna", name: "OpenAI: GPT-6 Luna", vendor: "openai", context_length: 1050000,
  prompt_per_mtok: 0.1, completion_per_mtok: 0.5, input_modalities: ["text", "image"], output_modalities: ["text"],
};
const flux = {
  id: "black-forest-labs/flux-3", name: "FLUX.3", vendor: "black-forest-labs", context_length: 4096,
  prompt_per_mtok: null, completion_per_mtok: null, input_modalities: ["text", "image"], output_modalities: ["image"],
};
const hit = <T extends object>(m: T, extra: { built_in?: boolean; outputs_text?: boolean } = {}) => ({
  ...m, built_in: false, outputs_text: true, ...extra,
});

type Init = RequestInit | undefined;

function stubFetch({ reachable = true, key = false } = {}) {
  let added: { id: string }[] = [];
  const state = () => ({ models: added.map((m) => ({ ...m, in_catalog: true })), key_configured: key, catalog_reachable: reachable });
  const fetchMock = vi.fn(async (url: string, init?: Init) => {
    if (url.startsWith("/api/models/catalog")) {
      if (!reachable) return new Response(JSON.stringify({ reachable: false, total: 0, models: [] }), { status: 200 });
      const params = new URL(url, "http://x").searchParams;
      const all = [hit(luna, { built_in: true }), hit(qwen), hit(voxtral), hit(flux, { outputs_text: false })];
      const q = (params.get("q") ?? "").toLowerCase();
      const mod = params.get("modality") ?? "";
      const models = all.filter(
        (m) => (!q || `${m.id} ${m.name}`.toLowerCase().includes(q)) && (!mod || m.input_modalities.includes(mod)),
      );
      return new Response(JSON.stringify({ reachable: true, total: models.length, models }), { status: 200 });
    }
    if (url === "/api/project/models" && init?.method === "POST") {
      const { model_id } = JSON.parse(String(init.body));
      added = [...added, [qwen, voxtral].find((m) => m.id === model_id)!];
      return new Response(JSON.stringify(state()), { status: 200 });
    }
    if (url.startsWith("/api/project/models/") && init?.method === "DELETE") {
      const id = url.slice("/api/project/models/".length);
      added = added.filter((m) => m.id !== id);
      return new Response(JSON.stringify(state()), { status: 200 });
    }
    return new Response(JSON.stringify(state()), { status: 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("ProjectModelsPanel", () => {
  beforeEach(() => vi.unstubAllGlobals());

  it("searches, adds a model, and removes it again", async () => {
    const fetchMock = stubFetch();
    render(<ProjectModelsPanel />);
    expect(await screen.findByText(/No added models yet/)).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Search OpenRouter models"), { target: { value: "qwen" } });
    const add = await screen.findByRole("button", { name: "Add qwen/qwen3.7-vl" });
    expect(screen.queryByText("Mistral: Voxtral Small")).toBeNull();
    // vendor, context, price and the inputs besides text are all on the row
    expect(screen.getAllByText(/262k context/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/\$0\.20 \/ \$0\.80 per 1M/).length).toBeGreaterThan(0);

    fireEvent.click(add);
    await waitFor(() => expect(screen.getByText(/Every model picker offers it/)).toBeTruthy());
    const post = fetchMock.mock.calls.find(([, init]) => (init as Init)?.method === "POST");
    expect(JSON.parse(String((post![1] as RequestInit).body))).toEqual({ model_id: "qwen/qwen3.7-vl" });
    expect(screen.getByText("Added")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Remove qwen/qwen3.7-vl" }));
    await waitFor(() => expect(screen.getByText(/Removed qwen\/qwen3.7-vl/)).toBeTruthy());
    expect(fetchMock.mock.calls.some(([url, init]) => url === "/api/project/models/qwen/qwen3.7-vl" && (init as Init)?.method === "DELETE")).toBe(true);
  });

  it("finds audio models by input type, and never offers to add a built-in or image-only model", async () => {
    stubFetch();
    render(<ProjectModelsPanel />);
    await screen.findByRole("button", { name: "Add qwen/qwen3.7-vl" });
    expect(screen.getByText("Built in")).toBeTruthy();
    expect(screen.getByText("No text output")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add openai/gpt-6-luna" })).toBeNull();

    fireEvent.change(screen.getByLabelText("Input type"), { target: { value: "audio" } });
    await waitFor(() => expect(screen.queryByText("Qwen: Qwen3.7 VL")).toBeNull());
    expect(screen.getByRole("button", { name: "Add mistralai/voxtral-small" })).toBeTruthy();
  });

  it("says when the catalog is unreachable and when no key is set", async () => {
    stubFetch({ reachable: false, key: false });
    render(<ProjectModelsPanel />);
    expect(await screen.findByText(/catalog is unreachable right now/)).toBeTruthy();
    expect(screen.getByText(/Models you already added keep working/)).toBeTruthy();
    const link = screen.getByRole("link", { name: "set the OpenRouter key" });
    expect(link.getAttribute("href")).toBe("#openrouter-key");
  });
});
