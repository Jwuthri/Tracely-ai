import { existsSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";
import { clipFor } from "./watch";

const app = join(__dirname, "..", "(app)");
const files = join(__dirname, "..", "..", "public", "watch");
const routes = readdirSync(app, { recursive: true, encoding: "utf8" })
  .filter(f => f.endsWith("page.tsx")).map(f => "/" + f.replace(/\/?page\.tsx$/, ""))
  .flatMap(r => r === "/reliability/[study]" ? ["/reliability/chaos", "/reliability/metamorphic"] : [r]);

it("has a video on disk for every page except these", () => {
  const missing = routes.filter(r => {
    const clip = clipFor(r);
    return !clip || !existsSync(join(files, clip + ".mp4"));
  });
  expect(missing.sort()).toEqual([
    "/clusters", "/clusters/[clusterId]", // redirect to Issues
    "/prompts", "/prompts/playground", // no video recorded yet
    "/settings/account", "/settings/github", "/settings/llm",
  ]);
});

it("picks the video for the open tab", () => {
  const pick = (url: string) => { const u = new URL(url, "http://x"); return clipFor(u.pathname, u.search); };
  expect(pick("/audits?tab=rules&demo=1")).toBe("audits-rules");
  expect(pick("/audits?tab=audits&new=1")).toBe("new-audit");
  expect(pick("/assurance?tab=world&studio=1")).toBe("scenario-studio");
  expect(pick("/assurance?tab=nonsense")).toBe("assurance");
  expect(pick("/trends?view=costs")).toBe("trends-costs");
  expect(pick("/gates?guardian=1")).toBe("release-guardian");
  expect(pick("/gates?demo=1&confidence=1")).toBe("gates");
  expect(pick("/gates/abc")).toBe("gates");
  expect(pick("/calibration?view=benchmark")).toBe("judge-benchmark");
  expect(pick("/audits/verify?demo=1")).toBe("verify-fix");
  expect(pick("/audits/playground")).toBe("new-audit");
  expect(pick("/audits/playground?demo=1")).toBe("playground");
});

it("ships no video that no page plays", () => {
  const source = clipNames();
  expect(readdirSync(files).map(f => f.replace(".mp4", "")).filter(f => !source.includes(f))).toEqual([]);
});

function clipNames() {
  const queries = ["", ...["audits", "findings", "defences", "rules", "memory", "automation", "coverage", "quality",
    "adaptive", "world", "policy"].map(t => "tab=" + t), ...["performance", "compare", "monitor", "benchmark"].map(v => "view=" + v),
    "new=1", "demo=1", "guardian=1", "tab=world&studio=1", "tab=world&recordings=1"];
  return [...routes, "/demo"].flatMap(r => queries.map(q => clipFor(r, q)));
}
