import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeEach, expect, it, vi } from "vitest";
import { platformSkillRef, runtimeSkillKey, runtimeSkillRefSchema, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { panelOptionListSchema, panelRecordListSchema, panelRecordQuerySchema, panelRecordSchema } from "@ontomato/contracts/panel-projection";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { overrideContentPaths } from "../../../content/layout";
import { en } from "../../../i18n/locales/en";

const mocks = vi.hoisted(() => ({
  assertManagement: vi.fn(),
  decideObjects: vi.fn(),
  getStoredProducts: vi.fn(),
  listStoredProducts: vi.fn(),
}));

vi.mock("../../../identity/management", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../../identity/management")>(),
  assertManagement: mocks.assertManagement,
}));
vi.mock("../../product-governance/authorization", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../product-governance/authorization")>(),
  decideObjects: mocks.decideObjects,
}));
vi.mock("../../../infrastructure/product-storage-client", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../../infrastructure/product-storage-client")>(),
  getStoredProducts: mocks.getStoredProducts,
  listStoredProducts: mocks.listStoredProducts,
}));

const root = await fs.mkdtemp(path.join(os.tmpdir(), "skill-panel-reads-"));
const publicSkillsRoot = await fs.mkdtemp(path.join(os.tmpdir(), "skill-panel-public-"));

async function installPlatformSkill(
  lang: "en" | "zh",
  name: string,
  description: string,
  body: string,
  config?: Record<string, unknown>,
) {
  const dir = path.join(publicSkillsRoot, lang, name);
  await fs.mkdir(dir, { recursive: true });
  await fs.writeFile(path.join(dir, "SKILL.md"), `---\nname: ${name}\ndescription: ${description}\n---\n${body}\n`);
  if (config) {
    await fs.writeFile(path.join(dir, "ontoplato.json"), JSON.stringify(config));
  }
}

await installPlatformSkill(
  "en",
  "ontoplato-knowledge-governance",
  "Review business knowledge with traceable evidence",
  "# Knowledge governance\n\nGovernance instructions.",
  { callbacks: ["governance"] },
);
await installPlatformSkill(
  "zh",
  "ontoplato-knowledge-governance",
  "审阅业务知识与本体定义",
  "# 知识治理\n\n中文治理指南。",
  { callbacks: ["governance"] },
);
await installPlatformSkill(
  "en",
  "ontoplato-page-operator",
  "Discover applications and pages, read page data, fill forms, and invoke declared page operations.",
  "# Operate pages\n\nNever substitute data taken from another endpoint. Respect configured data scope.",
  { callbacks: ["page-control"] },
);
await installPlatformSkill(
  "zh",
  "ontoplato-page-operator",
  "发现应用与页面，读取页面数据并执行页面操作。",
  "# 页面操作\n\n中文正文。",
  { callbacks: ["page-control"] },
);
await installPlatformSkill("en", "ontoplato-report", "Generate analytical reports", "# Analysis report\n\nReport guide.");
await installPlatformSkill("zh", "ontoplato-report", "生成分析报告", "# 分析报告\n\n报告指南。");
await installPlatformSkill("en", "ontoplato-app-builder", "Build hosted apps", "# App builder\n\nBuilder guide.", {
  selectionScope: "system-only",
});
await installPlatformSkill("zh", "ontoplato-app-builder", "构建托管应用", "# 应用构建\n\n构建指南。", {
  selectionScope: "system-only",
});
await installPlatformSkill("en", "ontoplato-ops-diagnosis", "Diagnose operations", "# Quality diagnosis\n\nOps guide.", {
  callbacks: ["diagnosis-evidence"],
  selectionScope: "system-only",
});
await installPlatformSkill("zh", "ontoplato-ops-diagnosis", "质量诊断", "# 质量诊断\n\n诊断指南。", {
  callbacks: ["diagnosis-evidence"],
  selectionScope: "system-only",
});
await installPlatformSkill("en", "ontoplato-data-retrieval", "Retrieve datasets", "# Data retrieval\n\nRetrieval guide.", {
  selectionScope: "system-only",
});
await installPlatformSkill("zh", "ontoplato-data-retrieval", "取数执行", "# 数据检索\n\n取数指南。", {
  selectionScope: "system-only",
});

overrideContentPaths({ runtimeRoot: root, prompts: [], knowledgeRoot: root, runtimeResources: [], skillsRoot: publicSkillsRoot });
const { createSkillReadAdapter } = await import("../panel-reads");
const { countAssistantSkills } = await import("../../assistant/skills");

const domain = "skill-reads-domain";
const owner = { domainId: domain, userId: "reader" };
const credentials = { token: "initiator-token", locale: "en" };
const governance: RuntimeSkillRef = platformSkillRef("ontoplato-knowledge-governance");
const domainSkill: RuntimeSkillRef = { namespace: { kind: "domain", domainId: domain }, name: "domain-helper" };
const systemOnlySkillNames = ["ontoplato-app-builder", "ontoplato-ops-diagnosis", "ontoplato-data-retrieval"];
const skillName = (value: unknown) => {
  const parsed = runtimeSkillRefSchema.safeParse(value);
  return parsed.success ? parsed.data.name : undefined;
};
const NOW = "2026-12-11T00:00:00.000Z";
const storedSkills = new Map<string, StoredProductRecord>();

function installDomainSkill(
  name: string,
  description: string,
  body = "Run scripts/main.mjs.",
  extraFiles: Record<string, string | Buffer> = {},
) {
  const files = [
    {
      path: "SKILL.md",
      content: Buffer.from(`---\nname: ${name}\ndescription: ${description}\n---\n${body}\n`, "utf8").toString("base64"),
    },
    ...Object.entries(extraFiles).map(([filePath, content]) => ({
      path: filePath,
      content: (Buffer.isBuffer(content) ? content : Buffer.from(content, "utf8")).toString("base64"),
    })),
  ].sort((a, b) => (a.path < b.path ? -1 : 1));
  const record: StoredProductRecord = {
    domainId: domain,
    kind: "SKILL",
    id: name,
    ownerId: "reader",
    name,
    status: "ACTIVE",
    revision: 1,
    scope: "domain" as const, storageVersion: "1",
    createdAt: NOW,
    updatedAt: NOW,
    definition: { files },
    references: [],
  };
  storedSkills.set(name, record);
  return record;
}

afterAll(async () => {
  await fs.rm(root, { recursive: true, force: true });
  await fs.rm(publicSkillsRoot, { recursive: true, force: true });
});

beforeEach(() => {
  storedSkills.clear();
  mocks.assertManagement.mockReset().mockImplementation(async (operation: { id: string }, target: { domainId: string }) => {
    expect(target.domainId).toBe(domain);
    expect(operation.id).toBe(workbenchManagement.skillLibraryRead.id);
  });
  mocks.decideObjects.mockReset().mockImplementation(async (requests: unknown[]) =>
    requests.map(() => ({ allowed: true })));
  mocks.getStoredProducts.mockReset().mockImplementation(async (_d: string, _k: string, ids: readonly string[]) =>
    new Map(ids.flatMap(id => {
      const record = storedSkills.get(id);
      return record ? [[id, record] as const] : [];
    })));
  mocks.listStoredProducts.mockReset().mockImplementation(async () => {
    const items = [...storedSkills.values()];
    return { items, total: items.length };
  });
});

it("answers the reader's visible catalogue using SKILL.md H1 headings and ontoplato.json selectionScope", async () => {
  installDomainSkill("domain-helper", "A domain skill package");

  const catalogue = await createSkillReadAdapter(owner, credentials).options();

  expect(panelOptionListSchema.parse(catalogue)).toEqual(catalogue);
  const govOption = catalogue.options.find(option => option.primaryKey === runtimeSkillKey(governance));
  expect(govOption).toEqual({
    primaryKey: runtimeSkillKey(governance),
    value: governance,
    label: "Knowledge governance",
    description: "Review business knowledge with traceable evidence",
  });
  expect(catalogue.options.map(({ label }) => label)).toContain("Analysis report");
  for (const name of systemOnlySkillNames) {
    const restricted = catalogue.options.find(option => skillName(option.value) === name);
    expect(restricted?.unavailable).toEqual({ reason: "This skill is reserved for a system agent and cannot be selected for another agent." });
  }
  const firstRestricted = catalogue.options.findIndex(option => option.unavailable);
  expect(firstRestricted).toBeGreaterThan(-1);
  expect(catalogue.options.slice(firstRestricted).every(option => option.unavailable)).toBe(true);
  expect(catalogue.options.find(option => skillName(option.value) === "ontoplato-page-operator")?.unavailable).toBeUndefined();
  const helper = catalogue.options.find(option => option.primaryKey === runtimeSkillKey(domainSkill));
  expect(helper).toEqual({
    primaryKey: runtimeSkillKey(domainSkill),
    value: domainSkill,
    label: "domain-helper",
    description: "A domain skill package",
  });
});

it("names each held value in its submitted order, repeating duplicates item by item", async () => {
  installDomainSkill("domain-helper", "A domain skill package");
  const ghost: RuntimeSkillRef = { namespace: { kind: "domain", domainId: domain }, name: "ghost-skill" };

  const resolved = await createSkillReadAdapter(owner, credentials)
    .resolve({ values: [domainSkill, ghost, governance, domainSkill] });

  expect(resolved.options).toHaveLength(4);
  expect(resolved.options[0]).toEqual({
    primaryKey: runtimeSkillKey(domainSkill),
    value: domainSkill,
    label: "domain-helper",
    description: "A domain skill package",
  });
  expect(resolved.options[1]).toEqual({
    primaryKey: runtimeSkillKey(ghost),
    value: ghost,
    label: "Unavailable skill",
    unavailable: { reason: "This skill is not available to you." },
  });
  expect(resolved.options[2]).toEqual({
    primaryKey: runtimeSkillKey(governance),
    value: governance,
    label: "Knowledge governance",
    description: "Review business knowledge with traceable evidence",
  });
  expect(resolved.options[3]).toEqual(resolved.options[0]);
});

it("resolves a held skill selected to load at the start by the skill it names", async () => {
  const builder = platformSkillRef("ontoplato-app-builder");
  const resolved = await createSkillReadAdapter(owner, credentials)
    .resolve({ values: [{ ...governance, preload: true }, { ...builder, preload: true }], systemAgent: true });
  expect(resolved.options.map(({ primaryKey, value, label }) => ({ primaryKey, value, label }))).toEqual([
    { primaryKey: runtimeSkillKey(governance), value: governance, label: "Knowledge governance" },
    { primaryKey: runtimeSkillKey(builder), value: builder, label: expect.any(String) },
  ]);
  expect(resolved.options.every(option => option.unavailable === undefined)).toBe(true);
});

it("resolves skills reserved for system agents as available when they are a system agent's own", async () => {
  const builder = platformSkillRef("ontoplato-app-builder");
  const adapter = createSkillReadAdapter(owner, credentials);
  const forOther = await adapter.resolve({ values: [builder] });
  expect(forOther.options[0]?.unavailable).toEqual({ reason: en["assistant.skills.systemRestricted.reason"] });
  const forSystem = await adapter.resolve({ values: [builder], systemAgent: true });
  expect(forSystem.options[0]).toMatchObject({ primaryKey: runtimeSkillKey(builder), value: builder });
  expect(forSystem.options[0]).not.toHaveProperty("unavailable");
});

it("answers unreadable, missing, and removed skills with the same generalized label and no private names", async () => {
  installDomainSkill("gone-skill", "A skill about to disappear");
  const removed: RuntimeSkillRef = { namespace: { kind: "domain", domainId: domain }, name: "gone-skill" };
  const adapter = createSkillReadAdapter(owner, credentials);
  expect((await adapter.options()).options.some(option => option.primaryKey === runtimeSkillKey(removed))).toBe(true);

  storedSkills.delete("gone-skill");
  const foreign: RuntimeSkillRef = { namespace: { kind: "domain", domainId: "another-domain" }, name: "gone-skill" };
  const missing: RuntimeSkillRef = { namespace: { kind: "domain", domainId: domain }, name: "ghost-skill" };

  const resolved = await adapter.resolve({ values: [foreign, missing, removed] });

  expect(resolved.options.map(({ label }) => label))
    .toEqual(["Unavailable skill", "Unavailable skill", "Unavailable skill"]);
  const reason = "This skill is not available to you.";
  expect(resolved.options.map(option => option.unavailable?.reason)).toEqual([reason, reason, reason]);
  for (const option of resolved.options) {
    expect(option.description).toBeUndefined();
    expect(option.label).not.toContain("gone-skill");
    expect(option.label).not.toContain("ghost-skill");
    expect(option.label.startsWith("assistant.")).toBe(false);
  }
  expect(resolved.options[2].value).toEqual(removed);
});

it("queries the skill library with search, cursor/size paging, H1 card titles, and read-only markers", async () => {
  installDomainSkill("alpha-helper", "Alpha domain skill", "# Alpha Helper\n\nBody.", {
    "README.md": "Alpha readme\n",
  });
  await installPlatformSkill("en", "builtin-guide", "Builtin guide skill", "Guide body without heading");
  const adapter = createSkillReadAdapter(owner, credentials);

  const all = panelRecordQuerySchema.parse(await adapter.query({}));
  expect(await adapter.count()).toEqual({ rows: [], total: all.rows.length });
  expect(all.total).toBe(all.rows.length);
  expect((await adapter.options()).options).toHaveLength(all.rows.length);
  expect(await countAssistantSkills(domain, credentials)).toBe(all.total!);

  const page1 = panelRecordQuerySchema.parse(await adapter.query({ size: 2 }));
  expect(page1.total).toBe(all.total);
  expect(page1.nextCursor).toBe("2");
  expect(page1.rows).toHaveLength(2);

  const page2 = panelRecordQuerySchema.parse(await adapter.query({ cursor: "2", size: 2 }));
  expect(page2.total).toBe(all.total);
  expect(page2.nextCursor).toBe("4");
  expect(page2.rows).toHaveLength(2);

  const publicRow = all.rows.find(row => row.primaryKey === "builtin-guide")!;
  expect(publicRow).toEqual({
    primaryKey: "builtin-guide",
    label: "builtin-guide",
    subtitle: "Builtin guide skill",
    fieldLabels: { description: "Description", source: "Source", writeRestriction: "Write restriction" },
    fields: {
      description: "Builtin guide skill",
      source: "Platform",
      writeRestriction: "Built-in skills come with the product and cannot be deleted",
    },
  });
  expect(all.rows.find(row => row.primaryKey === "ontoplato-knowledge-governance")).toMatchObject({
    label: "Knowledge governance",
    subtitle: "Review business knowledge with traceable evidence",
    fields: {
      description: "Review business knowledge with traceable evidence",
      source: "Platform",
      writeRestriction: "Built-in skills come with the product and cannot be deleted",
    },
  });
  expect(all.rows.find(row => row.primaryKey === "alpha-helper")).toEqual({
    primaryKey: "alpha-helper",
    label: "Alpha Helper",
    subtitle: "Alpha domain skill",
    fieldLabels: { description: "Description", source: "Source", writeRestriction: "Write restriction" },
    fields: {
      description: "Alpha domain skill",
      source: "This domain",
      writeRestriction: "",
    },
  });

  const searched = panelRecordQuerySchema.parse(await adapter.query({ search: "Alpha" }));
  expect(searched).toEqual({
    rows: [all.rows.find(row => row.primaryKey === "alpha-helper")],
    total: 1,
  });
});

it("reads one skill record, its package files with path keys, and one file's text or binary preview", async () => {
  const docxBytes = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x14, 0x00, 0xff, 0xfe]);
  const pngBytes = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00]);
  installDomainSkill("file-skill", "Skill with files", "Run scripts/main.mjs.", {
    "assets/logo.png": pngBytes,
    "scripts/run.mjs": "console.log('ok');\n",
    "templates/report.docx": docxBytes,
  });

  const adapter = createSkillReadAdapter(owner, credentials);

  const rec = panelRecordSchema.parse(await adapter.record("file-skill"));
  expect(rec.primaryKey).toBe("file-skill");
  expect(rec.fields.source).toBe("This domain");
  expect(rec.fields.writeRestriction).toBe("");

  await expect(adapter.record("missing-skill")).rejects.toMatchObject({
    status: 404,
    code: "SKILL_NOT_FOUND",
  });

  const files = panelRecordListSchema.parse(await adapter.files("file-skill"));
  expect(files).toEqual([
    {
      primaryKey: "SKILL.md",
      label: "SKILL.md",
      fieldLabels: { size: "Size" },
      fields: { size: expect.any(String) },
    },
    {
      primaryKey: "assets/logo.png",
      label: "assets/logo.png",
      fieldLabels: { size: "Size" },
      fields: { size: String(pngBytes.byteLength) },
    },
    {
      primaryKey: "scripts/run.mjs",
      label: "scripts/run.mjs",
      fieldLabels: { size: "Size" },
      fields: { size: String(Buffer.byteLength("console.log('ok');\n", "utf8")) },
    },
    {
      primaryKey: "templates/report.docx",
      label: "templates/report.docx",
      fieldLabels: { size: "Size" },
      fields: { size: String(docxBytes.byteLength) },
    },
  ]);

  const file = panelRecordSchema.parse(await adapter.file("file-skill", { path: "scripts/run.mjs" }));
  expect(file).toEqual({
    primaryKey: "scripts/run.mjs",
    label: "scripts/run.mjs",
    fieldLabels: { content: "Content", size: "Size" },
    fields: { content: "console.log('ok');\n", binary: false, size: Buffer.byteLength("console.log('ok');\n", "utf8") },
  });

  const binaryDocx = panelRecordSchema.parse(await adapter.file("file-skill", { path: "templates/report.docx" }));
  expect(binaryDocx).toEqual({
    primaryKey: "templates/report.docx",
    label: "templates/report.docx",
    fieldLabels: { content: "Content", size: "Size" },
    fields: { content: "", binary: true, size: docxBytes.byteLength },
  });

  const binaryPng = panelRecordSchema.parse(await adapter.file("file-skill", { path: "assets/logo.png" }));
  expect(binaryPng.fields).toEqual({ content: "", binary: true, size: pngBytes.byteLength });

  await expect(adapter.file("file-skill", { path: "scripts/none.mjs" })).rejects.toMatchObject({
    status: 404,
    code: "SKILL_FILE_NOT_FOUND",
  });
});

it("reads real files for every built-in platform skill and switches directly between skills/en and skills/zh", async () => {
  const enAdapter = createSkillReadAdapter(owner, credentials);

  const operator = panelRecordSchema.parse(await enAdapter.record("ontoplato-page-operator"));
  expect(operator).toMatchObject({
    label: "Operate pages",
    fields: {
      description: "Discover applications and pages, read page data, fill forms, and invoke declared page operations.",
      source: "Platform",
    },
  });
  const operatorFiles = panelRecordListSchema.parse(await enAdapter.files("ontoplato-page-operator"));
  expect(operatorFiles.map(file => file.primaryKey)).toEqual(["SKILL.md", "ontoplato.json"]);
  const instructions = panelRecordSchema.parse(await enAdapter.file("ontoplato-page-operator", { path: "SKILL.md" }));
  expect(instructions.fields.content).toContain("Discover applications and pages");

  const governanceRecord = panelRecordSchema.parse(await enAdapter.record("ontoplato-knowledge-governance"));
  expect(governanceRecord).toMatchObject({
    label: "Knowledge governance",
    fields: {
      description: "Review business knowledge with traceable evidence",
      source: "Platform",
    },
  });
  const governanceFiles = panelRecordListSchema.parse(await enAdapter.files("ontoplato-knowledge-governance"));
  expect(governanceFiles.map(file => file.primaryKey)).toEqual(["SKILL.md", "ontoplato.json"]);
  const governanceMd = panelRecordSchema.parse(await enAdapter.file("ontoplato-knowledge-governance", { path: "SKILL.md" }));
  expect(governanceMd.fields.content).toContain("Governance instructions.");

  const zhAdapter = createSkillReadAdapter(owner, { ...credentials, locale: "zh-CN" });
  const zhOperator = panelRecordSchema.parse(await zhAdapter.record("ontoplato-page-operator"));
  expect(zhOperator).toMatchObject({
    label: "页面操作",
    fields: {
      description: "发现应用与页面，读取页面数据并执行页面操作。",
      source: "平台",
    },
  });
  const zhFile = panelRecordSchema.parse(await zhAdapter.file("ontoplato-page-operator", { path: "SKILL.md" }));
  expect(String(zhFile.fields.content)).toContain("中文正文");
  expect(String(zhFile.fields.content)).toContain("发现应用与页面");
});
