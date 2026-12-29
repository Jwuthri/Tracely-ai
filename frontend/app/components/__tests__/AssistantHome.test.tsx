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
