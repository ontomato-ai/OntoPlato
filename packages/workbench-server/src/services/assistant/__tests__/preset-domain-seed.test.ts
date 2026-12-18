import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";
import { platformSkillRef, runtimeSkillKey } from "@ontomato/contracts/agent-runtime-skills";
import { defaultAssistantSkills } from "../../../config/assistant-defaults";
import { SkillScanner } from "../../../core/skills/discovery/scanner";
import { RUN_SKILL_CALLBACKS } from "../execution-callback";
import { presetAgents, presetAgentsForDomainSeed } from "../preset-definitions";

const platformSkills = fileURLToPath(new URL("../../../../../../skills/en", import.meta.url));

it("seeds only the new-domain regular preset with every public skill its host can load", async () => {
  const seeds = await presetAgentsForDomainSeed(platformSkills);
  const regular = seeds.find(preset => preset.kind === "regular")!;
  const skills = await new SkillScanner(platformSkills, true).scan();
  const eligible = skills.filter(({ config }) =>
    config.selectionScope === "all" && config.callbacks.every(callback => RUN_SKILL_CALLBACKS.has(callback)));
  const keys = regular.skills.map(runtimeSkillKey);
  expect(new Set(keys).size).toBe(keys.length);
  expect(keys.sort()).toEqual(eligible.map(({ id }) => runtimeSkillKey(platformSkillRef(id))).sort());
  expect(regular.skills.map(skill => skill.name)).toEqual([
    "ontoplato-analyst",
    ...eligible.map(({ id }) => id).filter(id => id !== "ontoplato-analyst").sort(),
  ]);
  expect(regular.skills.filter(skill => Object.hasOwn(skill, "preload")))
    .toEqual([{ ...platformSkillRef("ontoplato-analyst"), preload: true }]);
  expect(regular.skills).toEqual(expect.arrayContaining(
    ["ontoplato-capability-builder", "ontoplato-panel-builder", "ontoplato-ops-diagnosis"].map(platformSkillRef),
  ));
  expect(regular.skills).not.toContainEqual(platformSkillRef("ontoplato-data-retrieval"));
  expect(regular.skills).not.toContainEqual(platformSkillRef("ontoplato-app-builder"));

  const surfaces = new Map(skills.map(({ id, config }) => [id, config.surface]));
  expect(regular.skills.filter(skill => !skill.preload && surfaces.get(skill.name) === "intent").map(skill => skill.name))
    .toEqual([
      "ontoplato-capability-builder", "ontoplato-chart", "ontoplato-report",
      "ontoplato-workflow-admin", "ontoplato-workflow-operator",
    ]);
  expect(seeds.filter(preset => preset.kind !== "regular"))
    .toEqual(presetAgents.filter(preset => preset.kind !== "regular"));
  expect(presetAgents.find(preset => preset.kind === "regular")?.skills)
    .toEqual([...defaultAssistantSkills, platformSkillRef("ontoplato-workflow-operator")]);
});

it("picks up a new public skill and excludes one with a callback the Workbench host cannot load", async () => {
  const root = await mkdtemp(join(tmpdir(), "preset-domain-seed-"));
  try {
    for (const [name, callbacks] of [
      ["new-public-skill", ["retrieval"]],
      ["specialized-skill", ["retrieval", "retrieval-session"]],
    ] as const) {
      const dir = join(root, name);
      await mkdir(dir);
      await writeFile(join(dir, "SKILL.md"), `---\nname: ${name}\ndescription: Test skill\n---\n# Test skill\n`);
      await writeFile(join(dir, "ontoplato.json"), JSON.stringify({ selectionScope: "all", callbacks }));
    }
    const seeds = await presetAgentsForDomainSeed(root);
    expect(seeds.find(preset => preset.kind === "regular")?.skills).toEqual([platformSkillRef("new-public-skill")]);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
