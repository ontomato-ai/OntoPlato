import { readFileSync } from "node:fs";

const report = JSON.parse(readFileSync("/tmp/taxis-report.json", "utf8"));
const cases = report.testResults.flatMap((suite) => suite.assertionResults);
for (const scenario of [
  "goal-criteria",
  "goal-period",
  "goal-wait",
  "goal-followup",
  "goal-stale",
  "goal-unblocked",
  "standalone",
  "switch",
  "mixed",
  "autonomy",
  "steering",
  "limits",
  "staffing",
  "hermes",
  "handover",
  "recovery",
  "effect-hold",
  "unblock",
  "ontoplato",
  "assisted-draft",
  "workspace-journey",
  "workspace-boundary",
  "project-lifecycle",
  "praxis",
]) {
  const results = cases.filter((test) => test.title.startsWith("[" + scenario + "]"));
  if (results.length !== 1 || results[0].status !== "passed") {
    throw new Error("Required AgentAdapter scenario missing, skipped or failed: " + scenario);
  }
}
