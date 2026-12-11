import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import AdmZip from "adm-zip";
import type {
  ProductStorageDeleteRequest,
  ProductStorageUpsertRequest,
  StoredProductRecord,
} from "@ontomato/contracts/java-product-storage";
import { AGENT_DEFINITION, DELETE_SKILL, DOWNLOAD_SKILL_FILE, EXPORT_SKILL, IMPORT_SKILL, SKILL } from "@ontomato/contracts/panel-client-requests";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { HttpError } from "../../../utils/errors";
import { BackendResponseError } from "../../../utils/backend-client";
import { overrideContentPaths } from "../../../content/layout";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { AgentSkillReferenceCleanupError } from "../../assistant/skill-references";
import { panelServerOperation, describeServerOperation, type PanelOperationHost } from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";

const mocks = vi.hoisted(() => ({
  filterReadableAgentDefinitions: vi.fn(),
  listAnalysisAgentSkillReferences: vi.fn(),
  removeAnalysisAgentSkillReferences: vi.fn(),
  assertManagement: vi.fn(),
  getStoredProduct: vi.fn(),
  getStoredProducts: vi.fn(),
  listStoredProducts: vi.fn(),
  upsertStoredProduct: vi.fn(),
  deleteStoredProduct: vi.fn(),
}));

vi.mock("../../assistant/definitions", () => ({
  filterReadableAgentDefinitions: mocks.filterReadableAgentDefinitions,
}));
vi.mock("../../assistant/skill-references", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../assistant/skill-references")>();
  return {
    ...actual,
    listAnalysisAgentSkillReferences: mocks.listAnalysisAgentSkillReferences,
    removeAnalysisAgentSkillReferences: mocks.removeAnalysisAgentSkillReferences,
  };
});
vi.mock("../../../identity/management", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../../identity/management")>(),
  assertManagement: mocks.assertManagement,
}));
vi.mock("../../../infrastructure/product-storage-client", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../../infrastructure/product-storage-client")>(),
  getStoredProduct: mocks.getStoredProduct,
  getStoredProducts: mocks.getStoredProducts,
  listStoredProducts: mocks.listStoredProducts,
  upsertStoredProduct: mocks.upsertStoredProduct,
  deleteStoredProduct: mocks.deleteStoredProduct,
}));

const root = await fs.mkdtemp(path.join(os.tmpdir(), "skill-panel-ops-"));
const publicSkillsRoot = await fs.mkdtemp(path.join(os.tmpdir(), "skill-panel-ops-pub-"));
overrideContentPaths({ runtimeRoot: root, prompts: [], knowledgeRoot: root, runtimeResources: [], skillsRoot: publicSkillsRoot });

const deleteOp = panelServerOperation(DELETE_SKILL);
if (deleteOp.effect !== "write" || deleteOp.kind !== "action" || deleteOp.targetInput === undefined) throw new Error("Expected targeted skill deletion");
const importOp = panelServerOperation(IMPORT_SKILL);
if (importOp.effect !== "write" || importOp.kind !== "action" || importOp.targetInput !== undefined) throw new Error("Expected targetless skill import");
const skillExportOperation = panelServerOperation(EXPORT_SKILL);
if (skillExportOperation.effect !== "read") throw new Error("Expected skill export read");
const skillDownloadFileOperation = panelServerOperation(DOWNLOAD_SKILL_FILE);
if (skillDownloadFileOperation.effect !== "read") throw new Error("Expected skill file download read");

const domain = "skill-ops-domain";
const actor = { owner: { domainId: domain, userId: "operator" }, credentials: { token: "op-token", locale: "en" } };
const executor = { owner: { domainId: domain, userId: "executor" }, credentials: { token: "exec-token", locale: "en" } };
const host: PanelOperationHost = {
  locale: "en",
  initiator: actor,
  executor,
  async request() {
    throw new Error("Skill delete does not call data-query");
  },
  async requestWorkbench() {
    throw new Error("Skill delete does not call workbench HTTP");
  },
};

const allowed = { allowed: true };
const denied = { allowed: false, code: "PERMISSION_DENIED", reason: "Skill operation denied" };
const NOW = "2026-12-11T00:00:00.000Z";

async function deleteRefusal(primaryKey: string, decision: object = allowed, locale = "en") {
  const context = { owner: actor.owner, credentials: { ...actor.credentials, locale }, locale };
  const { refusals: [refusal], reads } = await refusalsOf(deleteOp, [{ kind: "object", objectType: SKILL, primaryKey }],
    () => ready(decision), { context });
  expect(reads).toEqual([{ call: { type: SKILL, name: "deleteAccess", parameters: {} } }]);
  return refusal;
}

const storedSkills = new Map<string, StoredProductRecord>();
const { skillLibraryRead, skillLibraryChange } = workbenchManagement;
let refused: string | undefined;

function installDomainSkill(name: string, description = "Domain skill", extraFiles: Record<string, string | Buffer> = {}) {
  const files = [
    {
      path: "SKILL.md",
      content: Buffer.from(`---\nname: ${name}\ndescription: ${description}\n---\nBody\n`, "utf8").toString("base64"),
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
    ownerId: "operator",
    name,
    status: "ACTIVE",
    revision: 1,
    storageVersion: "1",
    createdAt: NOW,
    updatedAt: NOW,
    definition: { files },
    references: [],
  };
  storedSkills.set(name, record);
  return record;
}

beforeAll(async () => {
  for (const [name, skillConfig] of [
    ["builtin-skill", undefined],
    ["ontoplato-knowledge-governance", { callbacks: ["governance"] }],
    ["ontoplato-ops-diagnosis", { callbacks: ["diagnosis-evidence"], selectionScope: "system-only" }],
    ["ontoplato-page-operator", { callbacks: ["page-control"] }],
  ] as const) {
    const pubDir = path.join(publicSkillsRoot, name);
    await fs.mkdir(pubDir, { recursive: true });
    await fs.writeFile(path.join(pubDir, "SKILL.md"), `---\nname: ${name}\ndescription: Builtin ${name}\n---\n# ${name}\n`);
    if (skillConfig) {
      await fs.writeFile(path.join(pubDir, "ontoplato.json"), JSON.stringify(skillConfig));
    }
  }
});

afterAll(async () => {
  await fs.rm(root, { recursive: true, force: true });
  await fs.rm(publicSkillsRoot, { recursive: true, force: true });
});

beforeEach(() => {
  refused = undefined;
  storedSkills.clear();
  mocks.filterReadableAgentDefinitions.mockReset();
  mocks.listAnalysisAgentSkillReferences.mockReset().mockResolvedValue([]);
  mocks.removeAnalysisAgentSkillReferences.mockReset().mockResolvedValue(0);
  mocks.assertManagement.mockReset().mockImplementation(async (operation: { id: string }, target: { domainId: string }) => {
    expect(target.domainId).toBe(domain);
    expect([skillLibraryRead.id, skillLibraryChange.id]).toContain(operation.id);
    if (operation.id === refused) throw new HttpError(403, "Skill operation denied", "PERMISSION_DENIED");
  });
  mocks.getStoredProduct.mockReset().mockImplementation(async (_d: string, _k: string, id: string) => storedSkills.get(id));
  mocks.getStoredProducts.mockReset().mockImplementation(async (_d: string, _k: string, ids: readonly string[]) =>
    new Map(ids.flatMap(id => {
      const record = storedSkills.get(id);
      return record ? [[id, record] as const] : [];
    })));
  mocks.listStoredProducts.mockReset().mockImplementation(async () => {
    const items = [...storedSkills.values()];
    return { items, total: items.length };
  });
  mocks.upsertStoredProduct.mockReset().mockImplementation(async (req: ProductStorageUpsertRequest) => {
    const prev = storedSkills.get(req.id);
    const record: StoredProductRecord = {
      domainId: req.domainId,
      kind: req.kind,
      id: req.id,
      ownerId: prev ? prev.ownerId : req.ownerId,
      name: req.name,
      status: req.status ?? "ACTIVE",
      revision: prev ? prev.revision + 1 : 1,
      storageVersion: String(prev ? prev.revision + 1 : 1),
      createdAt: prev?.createdAt ?? NOW,
      updatedAt: NOW,
      definition: structuredClone(req.definition),
      references: structuredClone(req.references),
    };
    storedSkills.set(req.id, record);
    return { record, created: !prev };
  });
  mocks.deleteStoredProduct.mockReset().mockImplementation(async (req: ProductStorageDeleteRequest) => {
    const existing = storedSkills.get(req.id);
    if (!existing) throw new BackendResponseError(404, JSON.stringify({ code: "OBJECT_NOT_FOUND", message: "Not found" }));
    storedSkills.delete(req.id);
    return { deleted: [{ kind: req.kind, id: req.id, revision: existing.revision }], retainedProjectionIdsWithoutEdit: [] };
  });
});

describe("skill panel server operations", () => {
  it("declares skills.delete metadata and target schema", () => {
    expect(deleteOp).toMatchObject({
      handlerRef: DELETE_SKILL,
      labelKey: "panels.skill.delete",
      kind: "action",
      binding: { kind: "PlatformOperation", id: DELETE_SKILL },
      effect: "write",
      batch: false,
      targetType: SKILL,
      targetInput: "skill",
    });
    expect(deleteOp.inspectImpact?.handlerRef).toBe(`${DELETE_SKILL}.inspect-impact`);
    expect(deleteOp.targetSchema.safeParse({ kind: "object", objectType: SKILL, primaryKey: "my-skill" }).success).toBe(true);
    expect(deleteOp.targetSchema.safeParse({ kind: "draft" }).success).toBe(false);
  });

  it("inspects readable agent references and reads the skill title", async () => {
    refused = skillLibraryRead.id;
    installDomainSkill("custom-skill");
    const agent1 = "11111111-1111-4111-8111-111111111111";
    const agent2 = "22222222-2222-4222-8222-222222222222";
    mocks.listAnalysisAgentSkillReferences.mockResolvedValue([
      { id: agent1, name: "Readable agent", usesAnalysis: true, usesVisualization: false },
      { id: agent2, name: "Hidden agent", usesAnalysis: true, usesVisualization: false },
    ]);
    mocks.filterReadableAgentDefinitions.mockResolvedValue(new Set([agent1]));

    const target = { kind: "object" as const, objectType: SKILL, primaryKey: "custom-skill" };
    expect(await deleteRefusal("custom-skill")).toBeUndefined();
    expect(await deleteOp.targetLabel(host, target)).toBe("custom-skill");
    expect(await deleteOp.inspectImpact!.inspect(host, [{ target, input: {} }])).toEqual({
      summary: "This deletes the selected skill and removes its references from 1 agent(s).",
      objects: [{ target: { objectType: AGENT_DEFINITION, primaryKey: agent1 }, label: "Readable agent" }],
      total: 1,
    });
    expect(mocks.filterReadableAgentDefinitions).toHaveBeenCalledWith(actor.owner, actor.credentials, [agent1, agent2]);
  });

  it("deletes a writable domain skill and returns affected skill and readable agents", async () => {
    refused = skillLibraryRead.id;
    installDomainSkill("removable-skill");
    const agent1 = "11111111-1111-4111-8111-111111111111";
    const agent2 = "22222222-2222-4222-8222-222222222222";
    const hidden = "33333333-3333-4333-8333-333333333333";
    mocks.listAnalysisAgentSkillReferences.mockResolvedValue([
      { id: agent1, name: "First agent", usesAnalysis: true, usesVisualization: false },
      { id: agent2, name: "Second agent", usesAnalysis: false, usesVisualization: true },
      { id: hidden, name: "Hidden agent", usesAnalysis: true, usesVisualization: false },
    ]);
    mocks.filterReadableAgentDefinitions.mockResolvedValue(new Set([agent1, agent2]));

    const outcome = await deleteOp.execute(
      host,
      { kind: "object", objectType: SKILL, primaryKey: "removable-skill" }, {}, "intent",
    );

    expect(mocks.filterReadableAgentDefinitions).toHaveBeenCalledWith(executor.owner, executor.credentials, [agent1, agent2, hidden]);
    expect(mocks.removeAnalysisAgentSkillReferences).toHaveBeenCalledWith(domain, "removable-skill");
    expect(outcome).toEqual({
      kind: "success",
      data: {},
      affected: {
        objects: [
          { objectType: SKILL, primaryKey: "removable-skill" },
          { objectType: AGENT_DEFINITION, primaryKey: agent1 },
          { objectType: AGENT_DEFINITION, primaryKey: agent2 },
        ],
        objectTypes: [SKILL, AGENT_DEFINITION],
        removed: [{ objectType: SKILL, primaryKey: "removable-skill" }],
      },
    });
    expect(storedSkills.get("removable-skill")).toBeUndefined();
  });

  it.each([false, true])("returns only Skill refresh when no links are visible (hidden links: %s)", async (hasHiddenLinks) => {
    const primaryKey = hasHiddenLinks ? "hidden-agent-references" : "no-agent-references";
    installDomainSkill(primaryKey);
    if (hasHiddenLinks) mocks.listAnalysisAgentSkillReferences.mockResolvedValue([
      { id: "33333333-3333-4333-8333-333333333333", name: "Hidden agent", usesAnalysis: true, usesVisualization: false },
    ]);
    mocks.filterReadableAgentDefinitions.mockResolvedValue(new Set());
    const identity = { objectType: SKILL, primaryKey };
    const target = { kind: "object" as const, ...identity };
    expect(await deleteOp.inspectImpact!.inspect(host, [{ target, input: {} }])).toMatchObject({ total: 0, objects: [] });
    expect(await deleteOp.execute(host, target, {}, "intent")).toEqual({
      kind: "success", data: {}, affected: { objects: [identity], objectTypes: [SKILL], removed: [identity] },
    });
  });

  it("leaves the stored skill intact and reports partial progress when cleaning agent references fails", async () => {
    installDomainSkill("delete-failed-skill");
    mocks.filterReadableAgentDefinitions.mockResolvedValue(new Set());
    const failure = new Error("Reference update failed");
    mocks.removeAnalysisAgentSkillReferences.mockRejectedValueOnce(failure);
    await expect(deleteOp.execute(host, { kind: "object", objectType: SKILL, primaryKey: "delete-failed-skill" }, {}, "intent"))
      .rejects.toBe(failure);
    expect(storedSkills.get("delete-failed-skill")).toBeDefined();

    mocks.removeAnalysisAgentSkillReferences.mockRejectedValueOnce(
      new AgentSkillReferenceCleanupError(
        "delete-failed-skill",
        [{ id: "a1", name: "Agent One" }],
        { id: "a2", name: "Agent Two" },
        "Revision mismatch",
      ),
    );
    const refusal = await deleteOp.execute(
      host,
      { kind: "object", objectType: SKILL, primaryKey: "delete-failed-skill" },
      {},
      "intent",
    );
    expect(refusal).toEqual({
      kind: "refusal",
      code: "SKILL_AGENT_CLEANUP_FAILED",
      message: "Could not delete skill delete-failed-skill: removed its reference from Agent One, then failed on agent “Agent Two” (Revision mismatch). The skill was not deleted.",
      details: {
        skillId: "delete-failed-skill",
        cleanedAgents: [{ id: "a1", name: "Agent One" }],
        failedAgent: { id: "a2", name: "Agent Two" },
        reason: "Revision mismatch",
      },
    });
    expect(storedSkills.get("delete-failed-skill")).toBeDefined();
  });

  it("refuses deletion without change permission or for read-only public packages", async () => {
    installDomainSkill("protected-check");

    refused = skillLibraryChange.id;
    const target = { kind: "object" as const, objectType: SKILL, primaryKey: "protected-check" };
    await expect(deleteOp.inspectImpact!.inspect(host, [{ target, input: {} }]))
      .rejects.toMatchObject({ status: 403, code: "PERMISSION_DENIED" });
    expect(await deleteRefusal("protected-check", denied)).toEqual({ reason: "Skill operation denied" });
    expect(await deleteOp.execute(host, target, {}, "intent")).toEqual({
      kind: "refusal",
      code: "PERMISSION_DENIED",
      message: "Skill operation denied",
    });
    expect(storedSkills.get("protected-check")).toBeDefined();
    refused = undefined;

    const zhHost: PanelOperationHost = {
      ...host,
      locale: "zh-CN",
      executor: { owner: actor.owner, credentials: { token: "op-token", locale: "zh-CN" } },
    };

    expect(await deleteRefusal("protected-check", allowed, "zh-CN")).toBeUndefined();
    expect(await deleteRefusal("builtin-skill", allowed, "zh-CN")).toEqual({ reason: "内置技能随产品提供，不能删除" });
    expect(await deleteRefusal("ontoplato-knowledge-governance", allowed, "zh-CN")).toEqual({ reason: "内置技能随产品提供，不能删除" });
    expect(await deleteRefusal("missing-skill")).toBeUndefined();

    for (const primaryKey of ["builtin-skill", "ontoplato-knowledge-governance", "ontoplato-ops-diagnosis"]) {
      expect(await deleteOp.execute(
        zhHost,
        { kind: "object", objectType: SKILL, primaryKey }, {}, "intent",
      )).toEqual({
        kind: "refusal",
        code: "PUBLIC_SKILL_READ_ONLY",
        message: "内置技能随产品提供，不能删除",
      });
    }

    expect(await deleteOp.execute(
      host,
      { kind: "object", objectType: SKILL, primaryKey: "missing-skill" }, {}, "intent",
    )).toEqual({
      kind: "refusal",
      code: "SKILL_NOT_FOUND",
      message: "Skill not found",
    });
  });

  it("reports a provider's restriction with the same name in library reads and write refusals", async () => {
    const { skillDeleteRefusal } = await import("../panel-operation-owner");
    const { skillManager } = await import("../skill-manager");
    const details = { providerId: "synthetic-provider", providerName: "Synthetic provider" };
    const reason = "Provided by Synthetic provider and cannot be deleted here";
    const failure = new HttpError(403, "Provider rejected write", "SKILL_PROVIDER_READ_ONLY", details);
    expect(skillDeleteRefusal({ kind: "provider", ...details }, "en")).toEqual({ reason });
    const deletion = vi.spyOn(skillManager, "deleteSkill").mockRejectedValueOnce(failure);
    try {
      await expect(deleteOp.execute(host, { kind: "object", objectType: SKILL, primaryKey: "provider-skill" }, {}, "intent"))
        .resolves.toEqual({ kind: "refusal", code: failure.code, message: reason });
    } finally {
      deletion.mockRestore();
    }
  });

  describe("skills.import", () => {
    const zip = (name: string, body = "Body", files: Record<string, string | Buffer> = {}) => {
      const archive = new AdmZip();
      archive.addFile(`${name}/SKILL.md`, Buffer.from(`---\nname: ${name}\ndescription: Imported\n---\n${body}\n`));
      for (const [file, content] of Object.entries(files)) {
        archive.addFile(`${name}/${file}`, Buffer.isBuffer(content) ? content : Buffer.from(content));
      }
      const bytes = archive.toBuffer();
      return { name: `${name}.zip`, mime: "application/zip", size: bytes.length, bytes };
    };
    const executeImport = (input: Record<string, unknown>) => importOp.execute(host, null, input, "intent");
    const call = (file: ReturnType<typeof zip>, overwrite?: boolean) => ({ file, ...(overwrite !== undefined && { overwrite }) });

    it("takes a staged skill ZIP of at most 20 MB and acts on no selected skill", () => {
      expect(importOp).toMatchObject({
        kind: "action", effect: "write", batch: false, targetType: SKILL,
        uploads: [{ input: "/file", accept: [{ mime: "application/zip", extension: ".zip" }], maxBytes: 20 * 1024 * 1024 }],
      });
      expect(importOp.targetInput).toBeUndefined();
      expect(importOp.targetSchema.safeParse(null).success).toBe(true);
      expect(importOp.inputSchema.safeParse({ file: { kind: "upload", uploadId: "00000000-0000-4000-8000-000000000001" } }).success).toBe(true);
      expect(importOp.inputSchema.safeParse({ file: { uploadId: "00000000-0000-4000-8000-000000000001" } }).success).toBe(false);
      expect(importOp.inputSchema.safeParse({ file: { kind: "upload", uploadId: "not-a-uuid" } }).success).toBe(false);
      expect(importOp.inputSchema.safeParse({ file: zip("boundary-skill") }).success).toBe(false);
    });

    it("imports a new skill, refuses an existing name with its id, and overwrites only after the named confirmation", async () => {
      refused = skillLibraryRead.id;
      const first = zip("imported-skill", "Body", { "references/old.md": "Old reference" });
      expect(await importOp.inspectImpact!.inspect(host, [{ target: null, input: call(first, true) }])).toBeNull();
      expect(await executeImport(call(first))).toEqual({
        kind: "success", message: "Imported skill imported-skill.", data: { id: "imported-skill", title: "imported-skill" },
        affected: { objects: [{ objectType: SKILL, primaryKey: "imported-skill" }], objectTypes: [SKILL] },
      });

      const second = zip("imported-skill", "Revised");
      expect(await executeImport(call(second))).toEqual({
        kind: "refusal", code: "SKILL_EXISTS", message: "A skill named imported-skill already exists.", details: { skillId: "imported-skill" },
      });
      expect(await importOp.inspectImpact!.inspect(host, [{ target: null, input: call(second) }])).toBeNull();
      expect(await importOp.inspectImpact!.inspect(host, [{ target: null, input: call(second, true) }])).toEqual({
        summary: "This replaces the existing skill imported-skill with the uploaded package.",
        objects: [{ target: { objectType: SKILL, primaryKey: "imported-skill" }, label: "imported-skill" }],
        total: 1,
      });
      expect(await executeImport(call(second, true))).toMatchObject({ kind: "success" });
      const stored = storedSkills.get("imported-skill");
      expect(stored?.revision).toBe(2);
      expect(stored?.ownerId).toBe(executor.owner.userId);
      const storedFiles = (stored?.definition as { files: { path: string; content: string }[] }).files;
      expect(storedFiles.map(file => file.path)).toEqual(["SKILL.md"]);
      expect(Buffer.from(storedFiles[0]!.content, "base64").toString("utf8")).toContain("Revised");
    });

    it("imports, exports, and downloads binary files verbatim without corruption", async () => {
      const docxBytes = Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x14, 0x00, 0xff, 0xfe, 0x00, 0x42]);
      const pngBytes = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x01]);
      const uploaded = zip("binary-assets-skill", "# Binary Assets", {
        "templates/report.docx": docxBytes,
        "assets/logo.png": pngBytes,
      });

      expect(await executeImport(call(uploaded))).toEqual({
        kind: "success",
        message: "Imported skill Binary Assets.",
        data: { id: "binary-assets-skill", title: "Binary Assets" },
        affected: { objects: [{ objectType: SKILL, primaryKey: "binary-assets-skill" }], objectTypes: [SKILL] },
      });

      const storedFiles = (storedSkills.get("binary-assets-skill")?.definition as { files: { path: string; content: string }[] }).files;
      expect(storedFiles.map(file => file.path)).toEqual(["SKILL.md", "assets/logo.png", "templates/report.docx"]);
      expect(storedFiles.every(file => !("encoding" in file))).toBe(true);
      expect(Buffer.from(storedFiles[1]!.content, "base64").equals(pngBytes)).toBe(true);
      expect(Buffer.from(storedFiles[2]!.content, "base64").equals(docxBytes)).toBe(true);

      const target = { kind: "object" as const, objectType: SKILL, primaryKey: "binary-assets-skill" };
      const downloaded = await skillDownloadFileOperation.execute(host, {
        target,
        input: { path: "templates/report.docx" },
      });
      if (downloaded.kind !== "file" || !(downloaded.bytes instanceof Uint8Array)) throw new Error("Expected file bytes");
      expect(downloaded.suggestedName).toBe("report.docx");
      expect(downloaded.mime).toBe("application/octet-stream");
      expect(Buffer.from(downloaded.bytes).equals(docxBytes)).toBe(true);
      expect(skillDownloadFileOperation.resultSchema.parse({
        kind: "file",
        name: downloaded.suggestedName,
        mime: downloaded.mime,
      })).toEqual(panelDownloadReceiptSchema.parse({
        kind: "file",
        name: "report.docx",
        mime: "application/octet-stream",
      }));

      const exported = await skillExportOperation.execute(host, { target, input: {} });
      if (exported.kind !== "file" || !(exported.bytes instanceof Uint8Array)) throw new Error("Expected ZIP bytes");
      const exportedZip = new AdmZip(Buffer.from(exported.bytes));
      expect(exportedZip.getEntry("templates/report.docx")?.getData().equals(docxBytes)).toBe(true);
      expect(exportedZip.getEntry("assets/logo.png")?.getData().equals(pngBytes)).toBe(true);
    });

    it("refuses to overwrite built-in platform skills with a same-named upload", async () => {
      for (const name of ["ontoplato-knowledge-governance", "ontoplato-page-operator"]) {
        const uploaded = zip(name, "Replacement");
        expect(await executeImport(call(uploaded, true))).toEqual({
          kind: "refusal",
          code: "PUBLIC_SKILL_READ_ONLY",
          message: "Built-in skills come with the product and cannot be deleted",
        });
      }
    });

    it("rejects domain skill imports with selectionScope: system-only or invalid ontoplato.json, while accepting declared callbacks", async () => {
      const systemOnly = zip("custom-system-only", "# Custom System Only", {
        "ontoplato.json": JSON.stringify({ callbacks: ["governance"], selectionScope: "system-only" }),
      });
      expect(await executeImport(call(systemOnly))).toMatchObject({
        kind: "refusal",
        code: "INVALID_SKILL_PACKAGE",
      });

      const invalidCallback = zip("custom-bad-callback", "# Bad Callback", {
        "ontoplato.json": JSON.stringify({ callbacks: ["not-a-real-callback"] }),
      });
      expect(await executeImport(call(invalidCallback))).toMatchObject({
        kind: "refusal",
        code: "INVALID_SKILL_PACKAGE",
      });

      const allowedCallbacks = zip("custom-callbacks-skill", "# Custom Callbacks Skill", {
        "ontoplato.json": JSON.stringify({
          callbacks: ["retrieval", "knowledge-submit", "governance", "page-control", "diagnosis-evidence"],
          selectionScope: "all",
        }),
      });
      expect(await executeImport(call(allowedCallbacks))).toMatchObject({
        kind: "success",
        data: { id: "custom-callbacks-skill", title: "Custom Callbacks Skill" },
      });
    });

    it("refuses an unreadable package and an import without permission", async () => {
      const broken = { name: "broken.zip", mime: "application/zip", size: 3, bytes: Buffer.from("zip") };
      expect(await importOp.inspectImpact!.inspect(host, [{ target: null, input: { file: broken, overwrite: true } }])).toBeNull();
      expect(await executeImport({ file: broken })).toEqual({
        kind: "refusal", code: "INVALID_SKILL_PACKAGE", message: "This file is not a valid skill package: Cannot read skill ZIP",
      });
      refused = skillLibraryChange.id;
      const uploaded = zip("denied-skill");
      for (const overwrite of [false, true]) {
        await expect(importOp.inspectImpact!.inspect(host, [{ target: null, input: call(uploaded, overwrite) }]))
          .rejects.toMatchObject({ status: 403, code: "PERMISSION_DENIED" });
      }
      expect(await executeImport(call(uploaded))).toEqual({
        kind: "refusal", code: "PERMISSION_DENIED", message: "Skill operation denied",
      });
    });

    it("exports built-in platform skills as complete ZIP archives", async () => {
      const description = await describeServerOperation(skillExportOperation, "en");
      expect(description.resultSchema).toMatchObject({
        properties: { kind: { const: "file" }, name: { type: "string" }, mime: { type: "string" } },
        required: ["kind", "name", "mime"],
        additionalProperties: false,
      });
      for (const primaryKey of ["ontoplato-knowledge-governance", "ontoplato-page-operator"]) {
        const target = { kind: "object" as const, objectType: SKILL, primaryKey };
        const result = await skillExportOperation.execute(host, { target, input: {} });
        if (result.kind !== "file" || !(result.bytes instanceof Uint8Array)) throw new Error("Expected ZIP bytes");
        const receipt = { kind: "file", name: result.suggestedName, mime: result.mime };
        expect(receipt).toEqual({ kind: "file", name: `${primaryKey}.zip`, mime: "application/zip" });
        expect(skillExportOperation.resultSchema.parse(receipt)).toEqual(panelDownloadReceiptSchema.parse(receipt));
        const archive = new AdmZip(Buffer.from(result.bytes));
        expect(archive.getEntries().map((entry) => entry.entryName).sort()).toEqual(["SKILL.md", "ontoplato.json"]);
      }
    });
  });
});
