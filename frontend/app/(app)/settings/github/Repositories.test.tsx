import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { Repositories } from "./Repositories";

const agents = [{ id: "a1", slug: "support" }];
const row = { agent_id: "a1", agent: "support", host: "https://github.com", repo: "acme/shop", path: "agents", token_expires: "2027-06-01 00:00:00 UTC" };

afterEach(() => vi.unstubAllGlobals());

it("connects a repository and does not keep the token on screen", async () => {
  const request = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ ...row, branch: "main", readable: 12 }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ repositories: [row], agents }) });
  vi.stubGlobal("fetch", request);
  render(<Repositories initial={{ repositories: [], agents }} canManage />);
  await userEvent.type(screen.getByLabelText("Repository"), "acme/shop");
  await userEvent.type(screen.getByLabelText("Fine-grained token"), "github_pat_1");
  await userEvent.click(screen.getByRole("button", { name: "Connect repository" }));
  expect(await screen.findByText(/Tracely can read 12 files on main/)).toBeVisible();
  expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({ agent_id: "a1", repo: "acme/shop", path: "", host: "", token: "github_pat_1" });
  expect(screen.getByText(/Token expires 2027-06-01/)).toBeVisible();
  expect(screen.getByLabelText("Fine-grained token")).toHaveValue("");
});

it("shows a member what is connected without the controls", () => {
  render(<Repositories initial={{ repositories: [row], agents }} canManage={false} />);
  expect(screen.getByText("support → acme/shop/agents")).toBeVisible();
  expect(screen.queryByRole("button")).toBeNull();
});
