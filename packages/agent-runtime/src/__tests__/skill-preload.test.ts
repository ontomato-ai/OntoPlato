import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, expect, it } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { createCodexPlugin } from "../adapters/codex";
import { preloadedSkillDocument } from "../skills";
import { cleanupPiRuns, startPiSession } from "./fixtures/pi-runtime-run";

afterEach(cleanupPiRuns);

it("prepends the mounted location to the SKILL.md body without its frontmatter", () => {
  const document = "---\nname: fixture-skill\ndescription: Fixture\n---\nUse scripts/run.mjs.\n";
  expect(preloadedSkillDocument("fixture-skill", "/skills/fixture-skill", document)).toBe(
    'Skill "fixture-skill" is already loaded below. Its files are in /skills/fixture-skill, and paths in it are relative to that directory. Do not read its SKILL.md again.\n\nUse scripts/run.mjs.\n',
  );
});

it("writes the mounted directory where the skill says <this-skill>", () => {
  const document = "---\nname: fixture-skill\n---\nRun `node <this-skill>/scripts/run.mjs` from the workspace root.\n";
  expect(preloadedSkillDocument("fixture-skill", "/skills/fixture-skill", document)).toContain(
    "Run `node /skills/fixture-skill/scripts/run.mjs` from the workspace root.",
  );
});

it("uses the Codex skill catalog location rather than its source mount", () => {
  expect(createCodexPlugin().skillCatalogDirectory?.(
    { workspace: "/workspace", state: "/native", skills: [] },
    "fixture-skill",
  )).toBe("/native/home/.agents/skills/fixture-skill");
});

it("sends the skill body and explicit instruction to PI only on the selected turn", async () => {
  const directory = await mkdtemp(join(tmpdir(), "runtime-explicit-skill-"));
  const name = "fixture-skill";
  const skillDocument = "---\nname: fixture-skill\ndescription: Fixture\n---\nUse the turn-only method.\n";
  try {
    await writeFile(join(directory, "SKILL.md"), skillDocument);
    const mounted = { skill: platformSkillRef(name), digest: "a".repeat(64), description: "Fixture", directory, skillDocument };
    const session = await startPiSession({ language: "en", gateway: () => ({ kind: "answer", text: "Done" }) });
    await session.runTurn("First", [mounted]);
    await session.runTurn("Second", [{ ...mounted, preload: true, explicitlyReferenced: true }]);
    await session.runTurn("Third", [mounted]);

    const prompts = session.requests.map(({ messages }) => messages.find(({ role }) => role === "system")?.content);
    expect(prompts).toHaveLength(3);
    expect(prompts[0]).not.toContain("Use the turn-only method");
    expect(prompts[1]).toContain("The user explicitly selected this skill for this turn.");
    expect(prompts[1]).toContain("Use the turn-only method");
    expect(prompts[2]).toBe(prompts[0]);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});
