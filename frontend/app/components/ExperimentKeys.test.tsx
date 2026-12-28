import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ExperimentKeys } from "./ExperimentKeys";

afterEach(() => vi.unstubAllGlobals());

it("uses local setup guidance instead of requesting personal keys in dev mode", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentKeys dev />);
  expect(screen.getByText(/local dev key/)).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
  expect(screen.queryByText("New key")).toBeNull();
});

it("retries a failed load before allowing changes", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(new Response(null, { status: 404 }))
    .mockResolvedValueOnce(Response.json([]));
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentKeys />);
  expect((await screen.findByRole("alert")).textContent).toContain("API server");
  expect(screen.queryByText("New key")).toBeNull();
  fireEvent.click(screen.getByText("Retry"));
  expect(await screen.findByText("New key")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("limits default access, shows the new secret once and confirms revocation", async () => {
  const body = { name: "Notebook", days: 7, scopes: ["read", "publish"] };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json([]))
    .mockResolvedValueOnce(Response.json({ ...body, id: "id/1", key: "test-secret", expires: 1800000000 }))
    .mockResolvedValueOnce(Response.json({ revoked: true }));
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentKeys />);
  fireEvent.click(await screen.findByText("New key"));
  expect(screen.getAllByRole("checkbox", { checked: true })).toEqual([
    screen.getByRole("checkbox", { name: /^Read/ }),
  ]);
  fireEvent.change(screen.getByLabelText("Key name"), { target: { value: " Notebook " } });
  fireEvent.change(screen.getByRole("combobox"), { target: { value: "7" } });
  fireEvent.click(screen.getByRole("checkbox", { name: /^Publish/ }));
  fireEvent.click(screen.getByText("Create key"));
  await screen.findByText("test-secret");
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(body);
  fireEvent.click(screen.getByText("Done"));
  expect(screen.queryByText("test-secret")).toBeNull();
  fireEvent.click(screen.getByText("Revoke"));
  expect(fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByText("Confirm revoke"));
  await waitFor(() => expect(screen.queryByText("Notebook")).toBeNull());
  expect(fetch).toHaveBeenLastCalledWith(
    "/api/experiment-keys/id%2F1",
    expect.objectContaining({ method: "DELETE" })
  );
});
