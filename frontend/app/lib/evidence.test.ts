import { expect, it } from "vitest";
import { rateTone, thinEvidence } from "./audits";

it.each([
  [1, 20, 0, "text-warn"], // one fair test of twenty
  [9, 9, 0, "text-warn"],
  [10, 21, 0, "text-warn"], // enough tests, but most of the run was excluded
  [10, 20, 0, "text-ok"],
  [1, 20, 1, "text-fail"], // one failure is a finding at any size
  [0, 20, null, "text-fg-faint"],
])("%i counted of %i at rate %s reads %s", (counted, total, elicitation_rate, tone) => {
  expect(rateTone({ counted, total, elicitation_rate })).toBe(tone);
});

it("leaves a run with nothing counted to NO_COVERAGE", () => {
  expect(thinEvidence({ counted: 0, total: 5 })).toBe(false);
  expect(thinEvidence(undefined)).toBe(false);
});
