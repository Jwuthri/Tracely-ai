import { render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

const analytics = vi.hoisted(() => ({ init: vi.fn(), capture: vi.fn() }));
vi.mock("posthog-js", () => ({ default: analytics }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/trends",
  useSearchParams: () => new URLSearchParams("view=compare"),
}));

afterEach(() => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
  vi.resetModules();
});

it("skips unused flag requests while retaining proxied analytics and pageviews", async () => {
  vi.stubEnv("NEXT_PUBLIC_POSTHOG_KEY", "test-key");
  const { PostHogProvider } = await import("./PostHogProvider");
  render(<PostHogProvider>Trends</PostHogProvider>);

  expect(analytics.init).toHaveBeenCalledWith("test-key", expect.objectContaining({
    api_host: "/ingest",
    advanced_disable_feature_flags_on_first_load: true,
    advanced_disable_feature_flags: true,
    capture_pageview: false,
    capture_pageleave: true,
  }));
  expect(analytics.capture).toHaveBeenCalledTimes(1);
  expect(analytics.capture).toHaveBeenCalledWith("$pageview", {
    $current_url: window.origin + "/trends?view=compare",
  });
});

it("renders without sending analytics when the project key is absent", async () => {
  vi.stubEnv("NEXT_PUBLIC_POSTHOG_KEY", undefined);
  const { PostHogProvider } = await import("./PostHogProvider");
  const { getByText } = render(<PostHogProvider>Trends</PostHogProvider>);
  expect(getByText("Trends")).toBeInTheDocument();
  expect(analytics.init).not.toHaveBeenCalled();
  expect(analytics.capture).not.toHaveBeenCalled();
});
