import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeEach, expect, it, vi } from "vitest";
import { encodeSkillFileUtf8, platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { overrideContentPaths } from "../../../content/layout";
import type { DomainSkillStorageReader } from "../registry-manager";

vi.mock("../../../logging/logger", () => ({ createLogger: () => ({ debug() {}, info() {}, warn() {}, error() {} }) }));

const storageReader: {
  listDomainSkillIds: ReturnType<typeof vi.fn>;
  getDomainSkills: ReturnType<typeof vi.fn>;
  getRegisteredDomainSkillIds: ReturnType<typeof vi.fn>;
} = {
  listDomainSkillIds: vi.fn(),
  getDomainSkills: vi.fn(),
  getRegisteredDomainSkillIds: vi.fn(),
};

const root = await fs.mkdtemp(path.join(os.tmpdir(), "platform-skills-registry-"));
const skillsDir = path.join(root, "skills");
for (const [lang, heading] of [["en", "Chart Builder"], ["zh", "图表生成"]] as const) {
  const chartDir = path.join(skillsDir, lang, "ontoplato-chart");
  await fs.mkdir(chartDir, { recursive: true });
  await fs.writeFile(
    path.join(chartDir, "SKILL.md"),
    `---\nname: ontoplato-chart\ndescription: Chart skill (${lang})\n---\n# ${heading}\n\nBody.\n`,
  );
  const opsDir = path.join(skillsDir, lang, "ontoplato-ops-diagnosis");
  await fs.mkdir(opsDir, { recursive: true });
  await fs.writeFile(
    path.join(opsDir, "SKILL.md"),
    `---\nname: ontoplato-ops-diagnosis\ndescription: Ops skill (${lang})\n---\n# Ops (${lang})\n`,
  );
  await fs.writeFile(
    path.join(opsDir, "ontoplato.json"),
    JSON.stringify({ callbacks: ["diagnosis-evidence"], selectionScope: "all", surface: "internal" }),
  );
}

overrideContentPaths({ runtimeRoot: root, prompts: [], knowledgeRoot: root, runtimeResources: [], skillsRoot: skillsDir });
const { DomainSkillRegistryManager } = await import("../registry-manager");
const manager = new DomainSkillRegistryManager(undefined, storageReader as unknown as DomainSkillStorageReader);

beforeEach(() => {
  vi.clearAllMocks();
  storageReader.listDomainSkillIds.mockResolvedValue([]);
  storageReader.getDomainSkills.mockResolvedValue(new Map());
  storageReader.getRegisteredDomainSkillIds.mockResolvedValue([]);
});

afterAll(async () => {
  await fs.rm(root, { recursive: true, force: true });
});

it("lists platform skills under provider platform and domain skills from storage with H1 titles and ontoplato.json metadata", async () => {
  const domainSkillRecord: StoredProductRecord = {
    domainId: "first",
    kind: "SKILL",
    id: "custom-domain-skill",
    ownerId: "user-1",
    name: "Domain Helper",
    status: "ACTIVE",
    revision: 3,
    scope: "domain" as const, storageVersion: "v3",
    createdAt: "2026-12-11T00:00:00.000Z",
    updatedAt: "2026-12-11T00:00:00.000Z",
    definition: {
      files: [
        {
          path: "SKILL.md",
          content: encodeSkillFileUtf8("---\nname: custom-domain-skill\ndescription: Custom helper\n---\n# Domain Helper\n\nInstructions.\n"),
        },
        {
          path: "templates/report.docx",
          content: Buffer.from([0x50, 0x4b, 0x03, 0x04, 0xff, 0xfe]).toString("base64"),
        },
      ],
    },
    references: [],
  };

  storageReader.listDomainSkillIds.mockImplementation(async (domainId: string) =>
    domainId === "first" ? ["custom-domain-skill"] : [],
  );
  storageReader.getDomainSkills.mockImplementation(async (domainId: string) =>
    domainId === "first" ? new Map([["custom-domain-skill", domainSkillRecord]]) : new Map(),
  );

  for (const domain of ["first", "second"]) {
    const enRegistry = await manager.forDomain(domain, "en");
    const enChart = enRegistry.getSkillByRef(platformSkillRef("ontoplato-chart"));
    expect(enChart?.source.kind).toBe("public");
    expect(enChart?.displayTitle).toBe("Chart Builder");
    expect(enChart?.config).toEqual({ callbacks: [], selectionScope: "all", surface: "intent" });
    expect(enChart?.selectionRestricted).toBeUndefined();

    const enOps = enRegistry.getSkillById("ontoplato-ops-diagnosis");
    expect(enOps?.config).toEqual({ callbacks: ["diagnosis-evidence"], selectionScope: "all", surface: "internal" });
    expect(enOps?.selectionRestricted).toBeUndefined();

    const custom = enRegistry.getSkillById("custom-domain-skill");
    if (domain === "first") {
      expect(custom?.source).toEqual({ kind: "domain", revision: 3 });
      expect(custom?.displayTitle).toBe("Domain Helper");
      const pkg = await custom!.provide();
      expect(pkg.files.map(f => f.path)).toEqual(["SKILL.md", "templates/report.docx"]);
      expect(Buffer.from(pkg.files[1]!.content, "base64")).toEqual(Buffer.from([0x50, 0x4b, 0x03, 0x04, 0xff, 0xfe]));
    } else {
      expect(custom).toBeNull();
    }

    const zhRegistry = await manager.forDomain(domain, "zh-CN");
    expect(zhRegistry.getSkillById("ontoplato-chart")?.displayTitle).toBe("图表生成");
  }
});
