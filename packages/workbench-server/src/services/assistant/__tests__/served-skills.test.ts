import { expect, it, vi } from "vitest";

vi.mock("../../agent-runtime/skills", () => ({
  publishSkill: async (_path: string, skill: unknown) => ({ skill, digest: "a".repeat(64) }),
  publishSkillPackage: vi.fn(),
}));
vi.mock("../../../infrastructure/product-storage-client", () => ({
  listStoredProducts: async () => ({ items: [] }),
}));

const { availableAssistantSkills, prepareAssistantSkills } = await import("../skills");
const { APP_BUILDER_KIND, appBuilderSkills } = await import("../../app-builder/definition");

it("projects and loads only the platform skills whose callbacks App Builder can serve", async () => {
  const catalogue = await appBuilderSkills("en");
  const agent = { kind: APP_BUILDER_KIND, skills: [] };
  const credentials = { locale: "en" };
  const available = await availableAssistantSkills("domain", agent, credentials);
  const published = await prepareAssistantSkills("domain", agent, credentials);
  const loaded = published.skills.map(({ skill }) => skill.name);

  // The retriever's own session is provided only by the ontology service's retriever runs.
  expect(loaded).not.toContain("ontoplato-data-retrieval");
  expect(loaded).toEqual(catalogue.map(ref => ref.name).filter(name => name !== "ontoplato-data-retrieval"));
  expect(published.callbacks).not.toContain("retrieval-session");
  expect(available.map(({ skill }) => skill.name)).toEqual(loaded);
});
