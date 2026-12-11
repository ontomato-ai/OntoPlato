import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it, vi } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { publishSkill } from "../skills";

const tempDirs: string[] = [];

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  for (const dir of tempDirs.splice(0)) {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

it("publishes a platform skill package verbatim without injecting overlays or chart themes", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "publish-skill-test-"));
  tempDirs.push(dir);
  const skillDir = path.join(dir, "ontoplato-report");
  fs.mkdirSync(skillDir, { recursive: true });
  const skillMd = "---\nname: ontoplato-report\ndescription: Report generator\n---\n# Report\n";
  const pngBytes = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0xff]);
  fs.writeFileSync(path.join(skillDir, "SKILL.md"), skillMd, "utf8");
  fs.mkdirSync(path.join(skillDir, "assets"), { recursive: true });
  fs.writeFileSync(path.join(skillDir, "assets", "logo.png"), pngBytes);

  vi.stubEnv("AGENT_RUNTIME_URL", "http://runtime.test");
  vi.stubEnv("AGENT_RUNTIME_SERVICE_TOKEN", "runtime-token");
  const skill = platformSkillRef("ontoplato-report");
  const fetchRequest = vi.fn<Parameters<typeof fetch>, ReturnType<typeof fetch>>(
    async () => Response.json({ skill, digest: "a".repeat(64), description: "Report generator" }),
  );
  vi.stubGlobal("fetch", fetchRequest);

  const published = await publishSkill(skillDir, skill);

  expect(published).toEqual({ skill, digest: "a".repeat(64), description: "Report generator" });
  const request = new Request(...fetchRequest.mock.calls[0]);
  expect(await request.json()).toEqual({
    skill,
    files: [
      { path: "SKILL.md", content: Buffer.from(skillMd, "utf8").toString("base64") },
      { path: "assets/logo.png", content: pngBytes.toString("base64") },
    ],
  });
});
