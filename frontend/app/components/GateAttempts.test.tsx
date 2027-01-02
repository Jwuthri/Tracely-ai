import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { GateAttempts } from "./GateAttempts";

it("shows a flaky pass and links every attempt", () => {
  const html = renderToStaticMarkup(
    <GateAttempts
      detail={{
        attempts: [
          { conversation_id: "c1", verdict: "FAIL" },
          { conversation_id: "c2", verdict: "PASS" },
          { conversation_id: "c3", verdict: "PASS" },
        ],
      }}
    />,
  );
  expect(html).toContain("Passed 2 of 3");
  for (const id of ["c1", "c2", "c3"]) expect(html).toContain(`/sessions/${id}`);
});

it("says nothing about a scenario that ran once", () => {
  expect(renderToStaticMarkup(<GateAttempts detail={{}} />)).toBe("");
});
