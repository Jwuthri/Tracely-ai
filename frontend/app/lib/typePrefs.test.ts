import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { saveUiPref } from "./uiPrefs";
import { useHiddenTypes } from "./typePrefs";

vi.mock("./uiPrefs", () => ({ saveUiPref: vi.fn() }));

const PREFS_KEY = "tracely.traceTable.prefs";

// The save resolves only when the test says so, so a toggle can land while it is in flight.
function pendingSave(): (ok: boolean) => Promise<void> {
  let settle: (ok: boolean) => void = () => {};
  vi.mocked(saveUiPref).mockReturnValueOnce(new Promise<boolean>((r) => { settle = r; }));
  return async (ok: boolean) => {
    await act(async () => settle(ok));
  };
}

function storedHidden(): unknown {
  const raw = localStorage.getItem(PREFS_KEY);
  return raw ? (JSON.parse(raw) as { hiddenTypes?: unknown }).hiddenTypes : undefined;
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem(PREFS_KEY, JSON.stringify({ hiddenTypes: ["TOOL"] }));
  // The workspace default starts empty; only the local override hides TOOL.
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ prefs: {} }) })));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(saveUiPref).mockReset();
});

describe("useHiddenTypes.saveAsWorkspaceDefault", () => {
  it("keeps a toggle made while the save is in flight as the local override", async () => {
    const settle = pendingSave();
    const { result } = renderHook(() => useHiddenTypes());
    await waitFor(() => expect(result.current.source).toBe("local"));

    act(() => result.current.saveAsWorkspaceDefault());
    expect(saveUiPref).toHaveBeenCalledWith("hiddenTypes", ["TOOL"]);
    act(() => result.current.toggle("LLM"));
    await settle(true);

    expect(result.current.source).toBe("local");
    expect([...result.current.hidden].sort()).toEqual(["LLM", "TOOL"]);
    expect(storedHidden()).toEqual(["TOOL", "LLM"]);
    // The workspace now holds what was saved: dropping the override shows it.
    act(() => result.current.useWorkspaceDefault());
    expect([...result.current.hidden]).toEqual(["TOOL"]);
  });

  it("drops the local override when nothing changed during the save", async () => {
    const settle = pendingSave();
    const { result } = renderHook(() => useHiddenTypes());
    await waitFor(() => expect(result.current.source).toBe("local"));

    act(() => result.current.saveAsWorkspaceDefault());
    await settle(true);

    expect(result.current.source).toBe("workspace");
    expect([...result.current.hidden]).toEqual(["TOOL"]);
    expect(storedHidden()).toBeUndefined();
  });

  it("keeps the local override when the save fails", async () => {
    const settle = pendingSave();
    const { result } = renderHook(() => useHiddenTypes());
    await waitFor(() => expect(result.current.source).toBe("local"));

    act(() => result.current.saveAsWorkspaceDefault());
    await settle(false);

    expect(result.current.source).toBe("local");
    expect([...result.current.hidden]).toEqual(["TOOL"]);
    expect(storedHidden()).toEqual(["TOOL"]);
  });
});
