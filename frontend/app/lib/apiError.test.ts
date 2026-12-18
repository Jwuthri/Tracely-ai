import { describe, expect, it } from "vitest";
import { errorDetail } from "./apiError";

describe("errorDetail", () => {
  it("passes a router's sentence through", () => {
    expect(errorDetail({ detail: "monitor not found" }, "fallback")).toBe("monitor not found");
  });

  it("turns a FastAPI 422 list into one line of text", () => {
    const body = {
      detail: [
        { type: "string_too_long", loc: ["body", "name"], msg: "String should have at most 120 characters" },
        { type: "string_too_long", loc: ["body", "description"], msg: "String should have at most 400 characters" },
      ],
    };
    expect(errorDetail(body, "fallback")).toBe(
      "name: String should have at most 120 characters; description: String should have at most 400 characters",
    );
  });

  it("falls back on anything else", () => {
    for (const body of [null, {}, { detail: "" }, { detail: [] }, { detail: { a: 1 } }, { detail: [{}] }]) {
      expect(errorDetail(body, "Could not save (HTTP 422).")).toBe("Could not save (HTTP 422).");
    }
  });
});
