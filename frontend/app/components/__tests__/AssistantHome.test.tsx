import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Assistant } from "../Assistant";

let path = "/assistant";
vi.mock("next/navigation", () => ({ usePathname: () => path }));
afterEach(() => { path = "/assistant"; vi.unstubAllGlobals(); });

it("starts a fresh conversation, lets people edit a suggestion and keeps the chat across routes", async () => {
  const fetcher = vi.fn().mockImplementation(async (url: string) => url === "/api/assistant"
    ? new Response('data: {"type":"done","reply":"Here is your report","chat_id":"a","title":"Report"}\n\n')
    : Response.json([]));
  vi.stubGlobal("fetch", fetcher);
  const { rerender } = render(<Assistant />);
  expect(screen.queryByLabelText(/Open assistant/)).toBeNull();
  fireEvent.click(screen.getByText("Explain costs"));
  const box = screen.getByLabelText("Message the assistant");
  expect(box).toHaveValue("What drove my costs this week compared with last week?");
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.change(box, {target:{value:"What changed?"}});
  fireEvent.click(screen.getByLabelText("Send"));
  await screen.findByText("Here is your report");
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toMatchObject({message:"What changed?",path:"/assistant",chat_id:null});
  path = "/traces";
  rerender(<Assistant />);
  fireEvent.click(screen.getByLabelText(/Open assistant/));
  expect(screen.getByText("Here is your report")).toBeInTheDocument();
  path = "/assistant";
  rerender(<Assistant />);
  fireEvent.click(screen.getByLabelText("New conversation"));
  expect(screen.getByRole("heading", {name:"What would you like to do?"})).toBeInTheDocument();
});

it("shows a copyable full URL and a direct action for workspace directions", async () => {
  const reply = [
    "[Add evaluation column](/evaluators?new=1)",
    "Choose Manual.",
    "/traces",
    "[Outside](https://example.org/traces)",
    "```",
    "/issues",
    "```",
  ].join("\n");
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url === "/api/assistant"
    ? new Response(`data: ${JSON.stringify({ type: "done", reply, chat_id: "a", title: "Help" })}\n\n`)
    : Response.json([])));
  render(<Assistant />);
  fireEvent.change(screen.getByLabelText("Message the assistant"), { target: { value: "Where do I add an eval column?" } });
  fireEvent.click(screen.getByLabelText("Send"));
  const url = window.location.origin + "/evaluators?new=1";
  await screen.findByText("Choose Manual.", { exact: false });
  const link = screen.getByRole("link", { name: "Open editor" });
  expect(screen.getByRole("link", { name: "Show me how" })).toHaveAttribute("href", "/evaluators?new=1&mode=guide");
  expect(screen.getByRole("link", { name: "Create it for me" })).toHaveAttribute("href", "/evaluators?new=1&mode=ai");
  expect(link).toHaveAttribute("href", url);
  expect(screen.getByText(url)).toBeVisible();
  expect(screen.getByTitle(`Copy URL: ${url}`)).toBeVisible();
  expect(screen.getByRole("link", { name: "Open Traces" })).toHaveAttribute("href", window.location.origin + "/traces");
  expect(screen.getByRole("link", { name: "Outside" })).not.toHaveClass("btn-primary");
  expect(screen.queryByRole("link", { name: "Open Issues" })).toBeNull();
});

it("keeps a link inside a sentence and offers the full destination below it", async () => {
  const url = window.location.origin + "/settings/alerts/new";
  const reply = `Start in the [alert editor](${url}).\n\n\`/settings/api-keys#assistant-model\``;
  vi.stubGlobal("fetch", vi.fn(async (route: string) => route === "/api/assistant"
    ? new Response(`data: ${JSON.stringify({ type: "done", reply, chat_id: "b", title: "Setup" })}\n\n`)
    : Response.json([])));
  render(<Assistant />);
  expect(screen.getByRole("link", { name: "Guided workflows" })).toHaveAttribute("href", "/guide");
  fireEvent.click(screen.getByText("Explain costs"));
  fireEvent.click(screen.getByLabelText("Send"));
  expect(await screen.findByText(url)).toBeVisible();
  expect(screen.getByText(/Start in the/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Choose the assistant model" })).toHaveAttribute(
    "href", window.location.origin + "/settings/api-keys#assistant-model",
  );
});

it("offers key setup and guided help when a model is unavailable", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response('data: {"type":"disabled"}\n\n')));
  render(<Assistant />);
  fireEvent.click(screen.getByText("Find failures"));
  fireEvent.click(screen.getByLabelText("Send"));
  expect(await screen.findByRole("link", { name: "Set up OpenRouter" })).toHaveAttribute(
    "href", window.location.origin + "/settings/api-keys#openrouter-key",
  );
  expect(screen.getByRole("link", { name: "Guided workflows" })).toHaveAttribute("href", "/guide");
});

it.each(["Choose Manual.", "- [Create](/evaluators?new=1)\nChoose Manual."])(
  "offers one action group for different model replies: %s", async (reply) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url === "/api/assistant"
    ? new Response(`data: ${JSON.stringify({type:"done",reply,chat_id:"a",title:"Help"})}\n\n`)
    : Response.json([])));
  render(<Assistant />);
  fireEvent.change(screen.getByLabelText("Message the assistant"), { target: { value: "how to create new colum eval?" } });
  fireEvent.click(screen.getByLabelText("Send"));
  await screen.findByText("Choose Manual.");
  expect(screen.getByRole("link", { name: "Open editor" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Show me how" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Create it for me" })).toBeVisible();
});

it("keeps the walkthrough available without a configured model", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response('data: {"type":"disabled"}\n\n')));
  render(<Assistant />);
  fireEvent.change(screen.getByLabelText("Message the assistant"), { target: { value: "Where do I add an evaluator?" } });
  fireEvent.click(screen.getByLabelText("Send"));
  expect(await screen.findByRole("link", { name: "Show me how" })).toHaveAttribute("href", "/evaluators?new=1&mode=guide");
});

it("uses an explicitly selected personal model for typed turns without changing the workspace",async()=>{
  const fetcher=vi.fn(async(url:string,init?:RequestInit)=>{
    if(url==="/api/model-providers") return Response.json({chatgpt:{connected:true},local:true});
    if(url==="/api/model-providers/models?source=chatgpt") return Response.json({models:[{id:"example",label:"Example"}]});
    if(url==="/api/assistant") {
      expect(JSON.parse(String(init?.body)).connection).toEqual({provider:"chatgpt",model:"example"});
      return new Response('data: {"type":"done","reply":"Evidence found","chat_id":"a","title":"Report"}\n\n');
    }
    return Response.json([]);
  });
  vi.stubGlobal("fetch",fetcher);
  render(<Assistant/>);
  fireEvent.click(screen.getByText(/Workspace model/));
  fireEvent.click(await screen.findByText("ChatGPT plan"));
  fireEvent.change(await screen.findByLabelText("Choose provider model"),{target:{value:"example"}});
  expect(screen.getByText(/Using ChatGPT plan/)).toBeVisible();
  expect(screen.getByLabelText("Speech mode")).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Message the assistant"),{target:{value:"What failed?"}});
  fireEvent.click(screen.getByLabelText("Send"));
  expect(await screen.findByText("Evidence found")).toBeVisible();
  fireEvent.click(screen.getByText(/Using ChatGPT plan/));
  fireEvent.click(screen.getByText("Use workspace default"));
  expect(screen.getByLabelText("Speech mode")).toBeEnabled();
});
