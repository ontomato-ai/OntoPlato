import { mkdtemp, readFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it, vi } from "vitest";
import { SkillRegistry, type RuntimeHost } from "../skills";
import { digest, type RuntimeStore } from "../store";

const tempDirs: string[] = [];

afterEach(async () => {
  for (const dir of tempDirs.splice(0)) {
    await rm(dir, { recursive: true, force: true });
  }
});

function createFakeStore() {
  const rows = new Map<string, { description: string }>();
  const query = vi.fn(async (sql: string, params: unknown[]) => {
    if (sql.includes("INSERT INTO")) {
      const [identity, hash, registered] = params as [string, string, { description: string }];
      rows.set(`${identity}:${hash}`, { description: registered.description });
      return { rows: [] };
    }
    const [identity, hash] = params as [string, string];
    const hit = rows.get(`${identity}:${hash}`);
    return { rows: hit ? [hit] : [] };
  });
  return {
    pool: { query },
    table: (name: string) => name,
  } as unknown as RuntimeStore;
}

const host: RuntimeHost = {
  id: "workbench",
  token: "token",
  providers: ["platform"],
  publishProviders: ["platform"],
  domainSkills: true,
};

it("unpacks binary skill files verbatim as exact raw bytes and resolves SKILL.md as UTF-8", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "skill-registry-binary-"));
  tempDirs.push(root);
  const registry = new SkillRegistry(createFakeStore(), root);
  const skill = { namespace: { kind: "domain" as const, domainId: "dom-1" }, name: "report-template" };
  const skillMd = "---\nname: report-template\ndescription: Uses binary Word and PNG templates\n---\n# Report Template\n";
  const docxBytes = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x14, 0x00, 0xff, 0xfe, 0x00, 0x99]);
  const pngBytes = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d]);

  const registered = await registry.register(host, "dom-1", {
    skill,
    files: [
      { path: "SKILL.md", content: Buffer.from(skillMd, "utf8").toString("base64") },
      { path: "templates/report.docx", content: docxBytes.toString("base64") },
      { path: "assets/logo.png", content: pngBytes.toString("base64") },
    ],
  });

  expect(registered.description).toBe("Uses binary Word and PNG templates");

  const installed = await registry.resolve(host, "dom-1", { skill, digest: registered.digest });
  expect(installed.skillDocument).toBe(skillMd);
  expect(installed.directory).toBe(path.join(root, digest(skill.namespace), skill.name, registered.digest));

  const diskDocx = await readFile(path.join(installed.directory, "templates/report.docx"));
  const diskPng = await readFile(path.join(installed.directory, "assets/logo.png"));
  expect(diskDocx.equals(docxBytes)).toBe(true);
  expect(diskPng.equals(pngBytes)).toBe(true);
});

it("rejects non-UTF-8 SKILL.md and extra encoding fields during registration", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "skill-registry-reject-"));
  tempDirs.push(root);
  const registry = new SkillRegistry(createFakeStore(), root);
  const skill = { namespace: { kind: "domain" as const, domainId: "dom-1" }, name: "bad-skill" };

  await expect(
    registry.register(host, "dom-1", {
      skill,
      files: [{ path: "SKILL.md", content: Buffer.from([0xff, 0xfe, 0x00]).toString("base64") }],
    }),
  ).rejects.toMatchObject({ status: 400, code: "INVALID_REQUEST" });

  await expect(
    registry.register(host, "dom-1", {
      skill,
      files: [{
        path: "SKILL.md",
        content: Buffer.from("---\nname: bad-skill\ndescription: bad\n---\n", "utf8").toString("base64"),
        encoding: "base64",
      }],
    }),
  ).rejects.toThrow();
});

it("allows same-domain skills by default when domainSkills is omitted and rejects cross-domain or opted-out hosts", async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), "skill-registry-default-domain-"));
  tempDirs.push(root);
  const registry = new SkillRegistry(createFakeStore(), root);
  const skill = { namespace: { kind: "domain" as const, domainId: "dom-1" }, name: "custom-rule" };
  const body = {
    skill,
    files: [{ path: "SKILL.md", content: Buffer.from("---\nname: custom-rule\ndescription: Domain rule\n---\n# Rule\n", "utf8").toString("base64") }],
  };
  const ontologyHost: RuntimeHost = { id: "ontology", token: "tok", providers: ["platform"], publishProviders: ["platform"] };
  const optedOutHost: RuntimeHost = { ...ontologyHost, domainSkills: false };

  const registered = await registry.register(ontologyHost, "dom-1", body);
  expect((await registry.resolve(ontologyHost, "dom-1", { skill, digest: registered.digest })).skillDocument).toContain("# Rule");

  await expect(registry.register(ontologyHost, "dom-2", body)).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
  await expect(registry.register(optedOutHost, "dom-1", body)).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
});
