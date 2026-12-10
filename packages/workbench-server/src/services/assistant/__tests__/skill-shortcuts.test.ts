import { describe, expect, it } from "vitest";
import { platformSkillRef, runtimeSkillKey } from "@ontomato/contracts/agent-runtime-skills";
import type { SkillEntry } from "../../../core/skills/types";
import { collectSkillShortcuts } from "../skills";

function entryFor(name: string, shortcuts: SkillEntry["config"]["shortcuts"]): SkillEntry {
  return {
    skill: platformSkillRef(name),
    manifest: { name, description: name },
    config: { callbacks: [], selectionScope: "all", shortcuts },
    source: { kind: "public", path: `/tmp/${name}` },
    provide: async () => { throw new Error("unused"); },
  };
}

describe("collectSkillShortcuts", () => {
  it("resolves localized shortcuts only from skills configured on the agent", () => {
    const report = entryFor("ontoplato-report", [
      {
        id: "create-ppt",
        label: { en: "Create PPT", "zh-CN": "制作 PPT" },
        prompt: { en: "Make PPT", "zh-CN": "制作 PPT" },
        promptWithLatestReport: {
          en: "Make PPT for {{latestReportPath}}",
          "zh-CN": "为 {{latestReportPath}} 制作 PPT",
        },
      },
    ]);
    const query = entryFor("ontoplato-query", []);
    const entries = new Map([
      [runtimeSkillKey(report.skill), report],
      [runtimeSkillKey(query.skill), query],
    ]);
    const registry = { getSkillByRef: (ref: Parameters<typeof runtimeSkillKey>[0]) => entries.get(runtimeSkillKey(ref)) ?? null };

    expect(collectSkillShortcuts([query.skill], registry, "zh-CN")).toEqual([]);
    expect(collectSkillShortcuts([query.skill, report.skill], registry, "zh-CN")).toEqual([
      {
        id: "ontoplato-report:create-ppt",
        label: "制作 PPT",
        prompt: "制作 PPT",
        promptWithLatestReport: "为 {{latestReportPath}} 制作 PPT",
      },
    ]);
    expect(collectSkillShortcuts([report.skill], registry, "en")).toEqual([
      {
        id: "ontoplato-report:create-ppt",
        label: "Create PPT",
        prompt: "Make PPT",
        promptWithLatestReport: "Make PPT for {{latestReportPath}}",
      },
    ]);
  });
});
