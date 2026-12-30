import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import type { RuntimeSkillSelection } from "@ontomato/contracts/agent-runtime-skills";
import { describe, expect, it } from "vitest";
import { presetAgentDefinitions } from "../preset-definitions";

const skillsRoot = path.resolve("../../skills/zh");

function officialPlatformSkills() {
  return readdirSync(skillsRoot, { withFileTypes: true })
    .filter(entry => entry.isDirectory() && entry.name.startsWith("ontoplato-"))
    .map(entry => {
      const root = path.join(skillsRoot, entry.name);
      const configPath = path.join(root, "ontoplato.json");
      const config = existsSync(configPath)
        ? JSON.parse(readFileSync(configPath, "utf8")) as { selectionScope?: string }
        : {};
      return { name: entry.name, systemOnly: config.selectionScope === "system-only" };
    })
    .filter(skill => existsSync(path.join(skillsRoot, skill.name, "SKILL.md")));
}

describe("preset agent factory skills", () => {
  it("gives the regular assistant every official skill selectable by a non-system agent", () => {
    const official = officialPlatformSkills();
    const selectable = official.filter(skill => !skill.systemOnly).map(skill => skill.name);
    const actual = presetAgentDefinitions.regular.skills.map(skill => skill.name);

    expect(selectable.length).toBeGreaterThan(0);
    expect(new Set(actual)).toEqual(new Set(selectable));
    expect(actual).toHaveLength(selectable.length);
    expect(presetAgentDefinitions.regular.skills.every(skill => skill.namespace.kind === "provider"
      && skill.namespace.provider === "platform")).toBe(true);
    const regularSkills = presetAgentDefinitions.regular.skills as readonly RuntimeSkillSelection[];
    expect(regularSkills.filter(skill => skill.preload).map(skill => skill.name))
      .toEqual(["ontoplato-analyst"]);
  });

  it("keeps system-only official skills on their owning system agents", () => {
    const reserved = officialPlatformSkills().filter(skill => skill.systemOnly).map(skill => skill.name);
    const regular = new Set(presetAgentDefinitions.regular.skills.map(skill => skill.name));

    expect(reserved).toEqual(expect.arrayContaining([
      "ontoplato-app-builder",
      "ontoplato-capability-builder",
      "ontoplato-data-retrieval",
      "ontoplato-ops-diagnosis",
      "ontoplato-panel-builder",
    ]));
    expect(reserved.filter(name => regular.has(name))).toEqual([]);
  });
});
