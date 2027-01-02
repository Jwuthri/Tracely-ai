const assert = require("node:assert/strict");
const { test } = require("node:test");

test("require and import load the same module", async () => {
  const required = require("@tracely/sdk");
  const imported = await import("@tracely/sdk");
  const names = Object.keys(required).sort();
  assert.deepEqual(names, [
    "error", "flush", "init", "observe", "setIO", "setMetadata", "setUsage", "shutdown", "trace",
    "wrapAnthropic", "wrapOpenAI",
  ]);
  for (const name of names) assert.equal(imported[name], required[name]);
});
