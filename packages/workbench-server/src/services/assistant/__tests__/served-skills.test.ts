import { expect, it, vi } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";

const mocks = vi.hoisted(() => ({ info: vi.fn() }));
vi.mock("../../../logging/logger", () => ({
  createLogger: () => ({ info: mocks.info, warn: vi.fn(), error: vi.fn(), debug: vi.fn() }),
}));
vi.mock("../../agent-runtime/skills", () => ({
  publishSkill: async (_path: string, skill: unknown) => ({ skill, digest: "a".repeat(64) }),
  publishSkillPackage: vi.fn(),
}));

const { loadablePlatformSkills, publishPlatformSkillsForLocale } = await import("../skills");
const { appBuilderSkills } = await import("../../app-builder/definition");

it("leaves out a skill whose declared callback the run cannot provide, and says so in the log", async () => {
  const catalogue = await appBuilderSkills("en");
  const published = await publishPlatformSkillsForLocale(catalogue, "en");

  // The retriever's own session is provided only by the ontology service's retriever runs.
  const loaded = published.skills.map(({ skill }) => skill.name);
  expect(loaded).not.toContain("ontoplato-data-retrieval");
  expect(loaded).toEqual(catalogue.map(ref => ref.name).filter(name => name !== "ontoplato-data-retrieval"));
  expect(loaded).toHaveLength(20);
  expect(published.callbacks).not.toContain("retrieval-session");
  expect(mocks.info).toHaveBeenCalledWith(
    "Skill ontoplato-data-retrieval not loaded: the run cannot provide its callback retrieval-session");
  // The read-only page lists what the run loads.
  expect((await loadablePlatformSkills(catalogue, "en")).map(ref => ref.name)).toEqual(loaded);
  expect(await loadablePlatformSkills([platformSkillRef("ontoplato-query")], "zh-CN")).toEqual([platformSkillRef("ontoplato-query")]);
});
