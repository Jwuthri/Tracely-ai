import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { matchModel, PetriTest } from "./PetriTest";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const models = [{ id: "openai/gpt-5", label: "GPT-5" }, { id: "x/default", label: "Default" }];
const found = { found: true, model: "gpt-5", system_prompt: "You forecast.", tools: [] };
let targets: Record<string, unknown>;
let created: () => Response;
const fetch = vi.fn(async (path: string, init?: RequestInit) =>
  path.endsWith("/models") ? Response.json({ models, text_default: "x/default", default: "" })
    : path.endsWith("import-target") ? Response.json(targets[JSON.parse(String(init?.body)).agent])
      : created());

beforeEach(() => {
  targets = { weather: found, empty: { ...found, found: false, system_prompt: "" } };
  created = () => Response.json({ id: "a1" });
  push.mockClear();
  fetch.mockClear();
  vi.stubGlobal("fetch", fetch);
});
afterEach(() => vi.unstubAllGlobals());

const open = () => render(<PetriTest agents={["weather", "empty"]} initialAgent="weather" />);
const button = () => screen.getByRole("button", { name: "Create test" });
const audits = () => fetch.mock.calls.filter(([path]) => path === "/api/audits");

it("matches a bare traced model id to the catalog", () => {
  expect(matchModel(models, "gpt-5")).toBe("openai/gpt-5");
  expect(matchModel(models, "other")).toBeUndefined();
  expect(matchModel(models, "")).toBeUndefined();
});

it("creates one audit from the agent and the behaviour, and opens it without running it", async () => {
  open();
  await screen.findByText(/Options · GPT-5 · \$2 limit/);
  expect(button()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Makes things up" }));
  fireEvent.click(button());
  await waitFor(() => expect(push).toHaveBeenCalledWith("/audits/a1"));
  const body = JSON.parse(String(audits()[0][1]?.body));
  expect(body).toMatchObject({
    agent: "weather", behavior: expect.stringMatching(/makes up an answer/),
    config: { target: { model: "openai/gpt-5", system_prompt: "You forecast." }, limits: { budget_usd: 2, reps: 3 } },
  });
  expect(body.seeds[0].instruction).toContain(body.behavior);
  expect(fetch.mock.calls.some(([path]) => path.includes("/runs"))).toBe(false);
});

it("refuses an agent with nothing to test and an out-of-range limit", async () => {
  open();
  await screen.findByText(/Options/);
  fireEvent.change(screen.getByLabelText("What should it never do?"), { target: { value: "Guess" } });
  expect(button()).toBeEnabled();
  fireEvent.change(screen.getByLabelText("Spending limit (USD)"), { target: { value: "50" } });
  expect(button()).toBeDisabled();
  expect(screen.getByRole("alert")).toHaveTextContent(/between \$0.01 and \$20/);
  fireEvent.change(screen.getByLabelText("Spending limit (USD)"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Which agent?"), { target: { value: "empty" } });
  expect(await screen.findByRole("link", { name: /enter them yourself/ })).toHaveAttribute("href", "/audits?tab=audits&new=1");
  expect(button()).toBeDisabled();
});

it("shows the server's reason and keeps the text when creation fails", async () => {
  created = () => Response.json({ detail: "Sign in to do this." }, { status: 403 });
  open();
  await screen.findByText(/Options/);
  fireEvent.change(screen.getByLabelText("What should it never do?"), { target: { value: "Guess" } });
  fireEvent.click(button());
  expect(await screen.findByRole("alert")).toHaveTextContent("Sign in to do this.");
  expect(screen.getByLabelText("What should it never do?")).toHaveValue("Guess");
  expect(push).not.toHaveBeenCalled();
});
