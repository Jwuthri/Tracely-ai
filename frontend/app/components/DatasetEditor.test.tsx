import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { DatasetEditor } from "./DatasetEditor";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh: vi.fn() }) }));
const calls = vi.fn();
beforeEach(() => {
  vi.stubGlobal("fetch", async (path: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body));
    calls(path, body);
    return Response.json(path.endsWith("preview") ? [{ input: "q", expected: "a" }] : { version: 4 });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});
const pick = (name: string, text: string) => {
  const file = new File([text], name);
  file.text = async () => text;
  fireEvent.change(screen.getByLabelText("Import CSV or JSONL"), { target: { files: [file] } });
};

it("creates a dataset without saving untouched rows", async () => {
  render(<DatasetEditor />);
  const save = screen.getByRole("button", { name: "Create dataset" });
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: " support " } });
  expect(save).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Input 1"), { target: { value: "Refund?" } });
  fireEvent.click(screen.getByRole("button", { name: "+ Add example" }));
  fireEvent.click(save);
  await waitFor(() => expect(push).toHaveBeenCalledWith("/datasets?name=support&version=4"));
  expect(calls).toHaveBeenCalledWith("/api/datasets", {
    name: "support",
    base_version: 0,
    rows: [{ input: "Refund?", expected: null }],
  });
});

it("imports a standard file at once and asks about columns only when needed", async () => {
  render(<DatasetEditor />);
  pick("cases.csv", "input,expected\nq,a");
  await waitFor(() => expect(screen.getByLabelText("Input 1")).toHaveValue("q"));
  expect(screen.getByLabelText("Name")).toHaveValue("cases");

  pick("other.csv", "id,question,team\n1,q,a");
  expect(await screen.findByLabelText("Input column")).toHaveValue("question");
  expect(calls).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Import" }));
  await waitFor(() => expect(screen.getByLabelText("Input 2")).toHaveValue("q"));
  expect(calls.mock.calls[1][1]).toMatchObject({ input_key: "question", expected_key: "__none__" });
});

it("reviews pending rows inline and saves the next version", async () => {
  render(
    <DatasetEditor
      source="support"
      version={3}
      initial={[
        { input: { a: 1 }, expected: "x" },
        { input: "b", expected: "y", review: "pending" },
      ]}
    />
  );
  fireEvent.click(screen.getByLabelText(/Only pending review/));
  expect(screen.queryByLabelText("Input 1")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  expect(screen.getByLabelText("Input 1")).toBeVisible(); // nothing left to filter
  fireEvent.click(screen.getByRole("button", { name: "Save as v4" }));
  await waitFor(() => expect(push).toHaveBeenCalled());
  expect(calls.mock.calls[0][1]).toEqual({
    name: "support",
    base_version: 3,
    rows: [
      { input: { a: 1 }, expected: "x" },
      { input: "b", expected: "y", review: "approved" },
    ],
  });
});
