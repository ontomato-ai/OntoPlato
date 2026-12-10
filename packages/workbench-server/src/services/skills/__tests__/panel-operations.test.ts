import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import AdmZip from "adm-zip";
import { AGENT_DEFINITION, DELETE_SKILL, EXPORT_SKILL, IMPORT_SKILL, SKILL } from "@ontomato/contracts/panel-client-requests";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { HttpError } from "../../../utils/errors";
import { overrideContentPaths } from "../../../content/layout";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelServerOperation, describeServerOperation, type PanelOperationHost } from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";

const mocks = vi.hoisted(() => ({
  filterReadableAgentDefinitions: vi.fn(),
  listAnalysisAgentSkillReferences: vi.fn(),
  removeAnalysisAgentSkillReferences: vi.fn(),
}));

vi.mock("../../assistant/definitions", () => ({
  filterReadableAgentDefinitions: mocks.filterReadableAgentDefinitions,
}));
vi.mock("../../assistant/skill-references", () => ({
  listAnalysisAgentSkillReferences: mocks.listAnalysisAgentSkillReferences,
  removeAnalysisAgentSkillReferences: mocks.removeAnalysisAgentSkillReferences,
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

/** The delete refusal for one skill as the reader, its library-change decision read answering `decision`. */
async function deleteRefusal(primaryKey: string, decision: object = allowed, locale = "en") {
  const context = { owner: actor.owner, credentials: { ...actor.credentials, locale }, locale };
  const { refusals: [refusal], reads } = await refusalsOf(deleteOp, [{ kind: "object", objectType: SKILL, primaryKey }],
    () => ready(decision), { context });
  expect(reads).toEqual([{ call: { type: SKILL, name: "deleteAccess", parameters: {} } }]);
  return refusal;
}

async function installDomainSkill(name: string, description = "Domain skill") {
  const dir = path.join(root, "data", "domain-skills", domain, name);
  await fs.mkdir(dir, { recursive: true });
  await fs.writeFile(path.join(dir, "SKILL.md"), `---\nname: ${name}\ndescription: ${description}\n---\nBody\n`);
  return dir;
}

beforeAll(async () => {
  for (const [name, config] of [
    ["builtin-skill", undefined],
    ["ontoplato-knowledge-governance", { callbacks: ["governance"] }],
    ["ontoplato-ops-diagnosis", { callbacks: ["diagnosis-evidence"], selectionScope: "system-only" }],
    ["ontoplato-page-operator", { callbacks: ["page-control"] }],
  ] as const) {
    const pubDir = path.join(publicSkillsRoot, name);
    await fs.mkdir(pubDir, { recursive: true });
    await fs.writeFile(path.join(pubDir, "SKILL.md"), `---\nname: ${name}\ndescription: Builtin ${name}\n---\n# ${name}\n`);
    if (config) {
      await fs.writeFile(path.join(pubDir, "ontoplato.json"), JSON.stringify(config));
    }
  }
});

afterAll(async () => {
  await fs.rm(root, { recursive: true, force: true });
  await fs.rm(publicSkillsRoot, { recursive: true, force: true });
});

const { skillLibraryRead, skillLibraryChange } = workbenchManagement;
let refused: string | undefined;
beforeEach(() => {
  refused = undefined;
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service-token");
  mocks.filterReadableAgentDefinitions.mockReset();
  mocks.listAnalysisAgentSkillReferences.mockReset().mockResolvedValue([]);
  mocks.removeAnalysisAgentSkillReferences.mockReset().mockResolvedValue(0);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: NonNullable<Parameters<typeof fetch>[1]>) => {
    if (url.endsWith("/internal/workbench-management/require")) {
      const { operationId, domainId } = JSON.parse(String(init.body));
      expect(domainId).toBe(domain);
      expect([skillLibraryRead.id, skillLibraryChange.id]).toContain(operationId);
      return operationId === refused
        ? Response.json({ message: "Skill operation denied" }, { status: 403 })
        : new Response(null, { status: 204 });
    }
    throw new Error(`Unexpected upstream: ${url}`);
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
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
    await installDomainSkill("custom-skill");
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
    const dir = await installDomainSkill("removable-skill");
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
    await expect(fs.stat(dir)).rejects.toThrow();
  });

  it.each([false, true])("returns only Skill refresh when no links are visible (hidden links: %s)", async (hasHiddenLinks) => {
    const primaryKey = hasHiddenLinks ? "hidden-agent-references" : "no-agent-references";
    await installDomainSkill(primaryKey);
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

  it("restores the package directory if cleaning agent references fails", async () => {
    const dir = await installDomainSkill("delete-failed-skill");
    mocks.filterReadableAgentDefinitions.mockResolvedValue(new Set());
    const failure = new Error("Reference update failed");
    mocks.removeAnalysisAgentSkillReferences.mockRejectedValue(failure);
    await expect(deleteOp.execute(host, { kind: "object", objectType: SKILL, primaryKey: "delete-failed-skill" }, {}, "intent"))
      .rejects.toBe(failure);
    await expect(fs.readFile(path.join(dir, "SKILL.md"), "utf8")).resolves.toContain("name: delete-failed-skill");
  });

  it("refuses deletion without change permission or for read-only public packages", async () => {
    const domainSkill = await installDomainSkill("protected-check");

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
    await expect(fs.stat(domainSkill)).resolves.toBeDefined();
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
    const zip = (name: string, body = "Body", files: Record<string, string> = {}) => {
      const archive = new AdmZip();
      archive.addFile(`${name}/SKILL.md`, Buffer.from(`---\nname: ${name}\ndescription: Imported\n---\n${body}\n`));
      for (const [file, content] of Object.entries(files)) archive.addFile(`${name}/${file}`, Buffer.from(content));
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
      const installed = path.join(root, "data", "domain-skills", domain, "imported-skill", "SKILL.md");
      expect(await fs.readFile(installed, "utf8")).toContain("Revised");
      await expect(fs.stat(path.join(path.dirname(installed), "references", "old.md"))).rejects.toMatchObject({ code: "ENOENT" });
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
