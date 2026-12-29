import { readFileSync } from "node:fs";
import { deepStrictEqual } from "node:assert/strict";
import { regression } from "../frontend/app/lib/productionReplay.ts";

try {
  const data=JSON.parse(readFileSync(process.argv[2],"utf8"));
  deepStrictEqual(regression(data.timeline,data.edit),data);
  console.log("Replay matches the saved simulation.");
} catch {
  console.error("Invalid regression or changed replay outcome.");
  process.exitCode=1;
}
