import { describe, expect, it } from "vitest";
import { judgeTakeaway } from "./calibration";

const c = (o: Partial<Parameters<typeof judgeTakeaway>[0]>) => ({
  labeled: 10,
  agreement: 1,
  false_pass: 0,
  false_fail: 0,
  human_fail: 5,
  human_pass: 5,
  judge_pass: 5,
  ...o,
});

describe("judgeTakeaway", () => {
  it("says nothing until there are enough labels", () => {
    expect(judgeTakeaway(c({ labeled: 2, false_fail: 2 }))).toBeNull();
  });

  it("clears a judge that never disagreed", () => {
    expect(judgeTakeaway(c({}))?.tone).toBe("ok");
  });

  it("does not clear a judge when too few labeled runs were failures to see a miss", () => {
    const t = judgeTakeaway(c({ human_fail: 0, human_pass: 10 }));
    expect(t?.tone).toBe("warn");
    expect(t?.text).not.toContain("safe");
    // labels from the Fails queue only: every run the judge failed, so no miss could show up
    expect(judgeTakeaway(c({ human_fail: 10, human_pass: 0, judge_pass: 0 }))?.tone).toBe("warn");
  });

  it("states a miss rate over the runs you failed, not over every label", () => {
    const t = judgeTakeaway(c({ labeled: 20, false_pass: 1, human_fail: 2, human_pass: 18 }));
    expect(t?.text).toContain("1 of 2 runs you failed");
  });

  it("calls out missed failures as the dangerous direction", () => {
    const t = judgeTakeaway(c({ false_pass: 3, false_fail: 1 }));
    expect(t?.tone).toBe("fail");
    expect(t?.text).toContain("Misses failures");
  });

  it("calls out over-flags when that dominates", () => {
    const t = judgeTakeaway(c({ false_pass: 0, false_fail: 3 }));
    expect(t?.tone).toBe("warn");
    expect(t?.text).toContain("Over-flags");
  });
});
