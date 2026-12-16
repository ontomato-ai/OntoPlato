import express from "express";
import fs from "node:fs/promises";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeAll, expect, it } from "vitest";
import { overrideContentPaths } from "../../../content/layout";
import router from "../platform-skills";

let root: string;
let baseUrl: string;
let server: ReturnType<typeof createServer>;

async function writeSkill(language: string, title: string, extra: string) {
  const dir = path.join(root, language, "ontoplato-example");
  await fs.mkdir(path.join(dir, "scripts"), { recursive: true });
  await fs.writeFile(path.join(dir, "SKILL.md"), `---\nname: ontoplato-example\ndescription: Example\n---\n# ${title}\n`);
  await fs.writeFile(path.join(dir, "scripts/run.mjs"), extra);
}

beforeAll(async () => {
  root = await fs.mkdtemp(path.join(os.tmpdir(), "platform-skills-"));
  await writeSkill("zh", "示例", "console.log('zh');\n");
  await writeSkill("en", "Example", "console.log('en');\n");
  overrideContentPaths({ skillsRoot: root });
  const app = express();
  app.use(router);
  server = createServer(app);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterAll(async () => {
  overrideContentPaths(null);
  await new Promise<void>((resolve) => server.close(() => resolve()));
  await fs.rm(root, { recursive: true, force: true });
});

it("serves each language's built-in skill digests and packages", async () => {
  const zh = await (await fetch(`${baseUrl}/?language=zh`)).json();
  const en = await (await fetch(`${baseUrl}/?language=en`)).json();
  expect(zh.skills).toEqual([{ id: "ontoplato-example", digest: expect.stringMatching(/^[a-f0-9]{64}$/) }]);
  expect(en.skills[0].digest).not.toBe(zh.skills[0].digest);

  const pkg = await (await fetch(`${baseUrl}/ontoplato-example?language=zh`)).json();
  const files = Object.fromEntries(pkg.files.map((file: { path: string; content: string }) =>
    [file.path, Buffer.from(file.content, "base64").toString("utf8")]));
  expect(files["scripts/run.mjs"]).toBe("console.log('zh');\n");
  expect(files["SKILL.md"]).toContain("# 示例");
});

it("rejects an unknown language and reports a missing skill", async () => {
  expect((await fetch(`${baseUrl}/?language=fr`)).status).toBe(400);
  expect((await fetch(`${baseUrl}/ontoplato-missing?language=en`)).status).toBe(404);
});
