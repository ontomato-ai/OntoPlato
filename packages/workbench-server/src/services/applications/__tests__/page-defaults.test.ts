import { expect, it } from "vitest";
import { presetAgents } from "../../assistant/preset-definitions";
import { readBuiltinApplications } from "./fixtures";

/** Built-in entries never point at withdrawn presets; entries without a registration naturally fall back to regular. */
it("registers no default agent for withdrawn presets and keeps the remaining page defaults valid", () => {
  const presetKinds = new Set(presetAgents.map(preset => preset.kind));
  const registrations = new Map<string, string>();
  const problems: string[] = [];
  for (const app of readBuiltinApplications()) {
    const source = `applications/${app.id}.json`;
    for (const entry of app.declaration.panelUses ?? []) {
      if (!("panelId" in entry) || !entry.defaultAgent) continue;
      const { defaultAgent } = entry;
      if (defaultAgent.kind !== "preset" || !defaultAgent.agentKind || !presetKinds.has(defaultAgent.agentKind)) {
        problems.push(`${source}: ${entry.pageKey} registers ${JSON.stringify(defaultAgent)}, which is not a platform assistant`);
        continue;
      }
      if (["modeling", "product-layer", "admin"].includes(defaultAgent.agentKind))
        problems.push(`${source}: ${entry.pageKey} still registers withdrawn preset ${defaultAgent.agentKind}`);
      const previous = registrations.get(entry.pageKey);
      if (previous) problems.push(`${entry.pageKey} is registered twice: ${previous}, ${defaultAgent.agentKind}`);
      registrations.set(entry.pageKey, defaultAgent.agentKind);
    }
  }
  expect(problems).toEqual([]);
  expect(registrations.get("business-knowledge")).toBe("knowledge-governance");
  expect(registrations.get("ops-turn-evidence")).toBe("ops-diagnosis");
  expect(registrations.get("ops-autotest-case-artifact")).toBe("ops-diagnosis");
  expect([...registrations.values()]).not.toContain("app-builder");
});
