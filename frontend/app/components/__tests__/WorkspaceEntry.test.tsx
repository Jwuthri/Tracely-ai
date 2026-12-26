import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MissingLlmKeyBanner } from "../MissingLlmKeyBanner";

let path = "/setup";
vi.mock("next/navigation", () => ({ usePathname: () => path }));

describe("Workspace entry", () => {
  it.each(["/overview", "/setup", "/setup/demo", "/settings/ingestion"])(
    "does not ask for an optional model key on %s", url => {
      path = url;
      render(<MissingLlmKeyBanner configured={false} />);
      expect(screen.queryByRole("link")).toBeNull();
    },
  );

  it("still explains missing model credentials for evaluators", () => {
    path = "/evaluators";
    const { rerender } = render(<MissingLlmKeyBanner configured={false} />);
    expect(screen.getByRole("link", { name: "Add a key" })).toHaveAttribute("href", "/settings/llm");
    rerender(<MissingLlmKeyBanner configured />);
    expect(screen.queryByRole("link")).toBeNull();
  });
});
