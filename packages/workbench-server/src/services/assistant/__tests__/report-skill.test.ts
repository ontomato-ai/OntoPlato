import { describe, expect, it } from "vitest";
import { platformSkillRef, runtimeSkillKey } from "@ontomato/contracts/agent-runtime-skills";
import type { SkillEntry } from "../../../core/skills/types";
import { hasReportSkill } from "../skills";

function entryFor(name: string): SkillEntry {
  return {
    skill: platformSkillRef(name),
    manifest: { name, description: `${name} description` },
    config: { callbacks: [], selectionScope: "all", surface: "intent" },
    source: { kind: "public", path: `/skills/${name}` },
    provide: async () => ({ skill: platformSkillRef(name), files: [] }),
  };
}

describe("hasReportSkill", () => {
  it("returns true only when the agent carries the platform ontoplato-report skill present in the registry", () => {
    const query = entryFor("ontoplato-query");
    const report = entryFor("ontoplato-report");
    const byKey = new Map([
      [runtimeSkillKey(query.skill), query],
      [runtimeSkillKey(report.skill), report],
    ]);
    const registry = {
      getSkillByRef: (ref: SkillEntry["skill"]) => byKey.get(runtimeSkillKey(ref)) ?? null,
    };

    expect(hasReportSkill({ kind: "custom", skills: [query.skill] }, registry)).toBe(false);
    expect(hasReportSkill({ kind: "custom", skills: [query.skill, report.skill] }, registry)).toBe(true);
    expect(
      hasReportSkill(
        { kind: "custom", skills: [{ namespace: { kind: "domain", domainId: "d1" }, name: "ontoplato-report" }] },
        registry,
      ),
    ).toBe(false);
    expect(hasReportSkill({ kind: "app-builder", skills: [] }, registry)).toBe(true);
    expect(
      hasReportSkill({ kind: "custom", skills: [report.skill] }, { getSkillByRef: () => null }),
    ).toBe(false);
  });
});
