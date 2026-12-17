import AdmZip from "adm-zip";
import express from "express";
import fs from "node:fs/promises";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeAll, expect, it } from "vitest";
import { overrideContentPaths } from "../../../content/layout";
import { errorHandler } from "../../middleware";
import router from "../platform-skills";

let root: string;
let baseUrl: string;
let server: ReturnType<typeof createServer>;

async function writeSkill(language: string, id: string, title: string, extra: string) {
  const dir = path.join(root, language, id);
  await fs.mkdir(path.join(dir, "scripts"), { recursive: true });
  await fs.writeFile(path.join(dir, "SKILL.md"), `---\nname: ${id}\ndescription: ${title}\n---\n# ${title}\n`);
  await fs.writeFile(path.join(dir, "scripts/run.mjs"), extra);
  await fs.writeFile(path.join(dir, "application.yml"), "envUrl: http://host:3000\n");
}

beforeAll(async () => {
  root = await fs.mkdtemp(path.join(os.tmpdir(), "platform-skills-"));
  await writeSkill("zh", "ontoplato-example", "示例", "console.log('zh');\n");
  await writeSkill("en", "ontoplato-example", "Example", "console.log('en');\n");
  await writeSkill("zh", "ontoplato-query", "本体查询", "console.log('query-zh');\n");
  await writeSkill("en", "ontoplato-query", "OntoPlato Query", "console.log('query-en');\n");
  overrideContentPaths({ skillsRoot: root });
  const app = express();
  app.use((req, res, next) => {
    if (req.headers["x-test-auth"] === "anonymous") {
      res.status(401).json({ success: false, error: { code: "UNAUTHORIZED" } });
      return;
    }
    // Ordinary signed-in member with no skill-management permissions.
    Object.assign(req, { userId: "member-1", domainId: "domain-1", token: "member-token", locale: "en" });
    next();
  });
  app.use(router);
  app.use(errorHandler);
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
  const zhIds = zh.skills.map((skill: { id: string }) => skill.id).sort();
  expect(zhIds).toEqual(["ontoplato-example", "ontoplato-query"]);
  const zhExample = zh.skills.find((skill: { id: string }) => skill.id === "ontoplato-example");
  const enExample = en.skills.find((skill: { id: string }) => skill.id === "ontoplato-example");
  expect(zhExample).toEqual({ id: "ontoplato-example", digest: expect.stringMatching(/^[a-f0-9]{64}$/) });
  expect(enExample.digest).not.toBe(zhExample.digest);

  const pkg = await (await fetch(`${baseUrl}/ontoplato-example?language=zh`)).json();
  const files = Object.fromEntries(pkg.files.map((file: { path: string; content: string }) =>
    [file.path, Buffer.from(file.content, "base64").toString("utf8")]));
  expect(files["scripts/run.mjs"]).toBe("console.log('zh');\n");
  expect(files["SKILL.md"]).toContain("# 示例");
});

it("packs all built-in skills for one language with a single prefilled root application.yml for any signed-in member", async () => {
  const zhResponse = await fetch(`${baseUrl}/bundle?language=zh`, {
    headers: {
      "x-forwarded-proto": "https",
      "x-forwarded-host": "ontoplato.example.com",
      "x-forwarded-prefix": "/team",
    },
  });
  expect(zhResponse.status).toBe(200);
  expect(zhResponse.headers.get("content-type")).toContain("application/zip");
  expect(zhResponse.headers.get("content-disposition")).toContain('filename="ontoplato-skills-zh.zip"');
  expect(zhResponse.headers.get("cache-control")).toBe("no-store");

  const zhZip = new AdmZip(Buffer.from(await zhResponse.arrayBuffer()));
  expect(zhZip.getEntries().map((entry) => entry.entryName).sort()).toEqual([
    "application.yml",
    "ontoplato-example/SKILL.md",
    "ontoplato-example/scripts/run.mjs",
    "ontoplato-query/SKILL.md",
    "ontoplato-query/scripts/run.mjs",
  ]);
  expect(zhZip.readAsText("ontoplato-example/SKILL.md")).toContain("# 示例");
  expect(zhZip.readAsText("ontoplato-query/scripts/run.mjs")).toBe("console.log('query-zh');\n");
  const zhConfig = zhZip.readAsText("application.yml");
  expect(zhConfig).toContain("envUrl: https://ontoplato.example.com/team");
  expect(zhConfig).toContain("# apiKey:");
  expect(zhConfig).toContain("实例升级后");
  expect(zhConfig).toContain("吊销");

  const enResponse = await fetch(`${baseUrl}/bundle?language=en`);
  expect(enResponse.status).toBe(200);
  expect(enResponse.headers.get("content-disposition")).toContain('filename="ontoplato-skills-en.zip"');
  const enZip = new AdmZip(Buffer.from(await enResponse.arrayBuffer()));
  expect(enZip.readAsText("ontoplato-example/SKILL.md")).toContain("# Example");
  expect(enZip.readAsText("ontoplato-query/scripts/run.mjs")).toBe("console.log('query-en');\n");
  const enConfig = enZip.readAsText("application.yml");
  expect(enConfig).toContain(`envUrl: ${baseUrl}`);
  expect(enConfig).toContain("# apiKey:");
  expect(enConfig).toContain("revoke it anytime");
});

it("rejects an unknown language, reports a missing skill, and honors the auth boundary", async () => {
  expect((await fetch(`${baseUrl}/?language=fr`)).status).toBe(400);
  expect((await fetch(`${baseUrl}/bundle?language=fr`)).status).toBe(400);
  expect((await fetch(`${baseUrl}/bundle`)).status).toBe(400);
  expect((await fetch(`${baseUrl}/ontoplato-missing?language=en`)).status).toBe(404);
  expect((await fetch(`${baseUrl}/bundle?language=zh`, { headers: { "x-test-auth": "anonymous" } })).status).toBe(401);
});

it("fails when the requested bundle language tree is missing instead of falling back to the opposite language", async () => {
  const zhOnlyRoot = await fs.mkdtemp(path.join(os.tmpdir(), "platform-skills-zh-only-"));
  try {
    const dir = path.join(zhOnlyRoot, "zh", "ontoplato-query");
    await fs.mkdir(dir, { recursive: true });
    await fs.writeFile(path.join(dir, "SKILL.md"), "---\nname: ontoplato-query\ndescription: 查询\n---\n# 查询\n");
    overrideContentPaths({ skillsRoot: zhOnlyRoot });
    expect((await fetch(`${baseUrl}/bundle?language=zh`)).status).toBe(200);
    expect((await fetch(`${baseUrl}/bundle?language=en`)).status).toBe(404);
  } finally {
    overrideContentPaths({ skillsRoot: root });
    await fs.rm(zhOnlyRoot, { recursive: true, force: true });
  }
});
