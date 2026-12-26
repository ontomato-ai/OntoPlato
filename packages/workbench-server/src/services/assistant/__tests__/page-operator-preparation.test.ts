import express from "express";
import { once } from "node:events";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeEach, expect, it, vi } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { runtimeStartRunRequestSchema } from "@ontomato/contracts/agent-runtime";
import { codeLimitsSchema } from "@ontomato/contracts/agent-runtime-code";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { HttpError } from "../../../utils/errors";
import { overrideContentPaths } from "../../../content/layout";

const mocks = vi.hoisted(() => ({
  requirePanelEntry: vi.fn(),
  requireAgent: vi.fn(),
  openAgentCaller: vi.fn(),
  publishSkill: vi.fn(),
  publishSkillPackage: vi.fn(),
  listStoredProducts: vi.fn(),
  getStoredProducts: vi.fn(),
}));

vi.mock("../authorization", async original => ({
  ...await original<typeof import("../authorization")>(),
  requireAgent: mocks.requireAgent,
}));
vi.mock("../../agent-host/caller", async original => ({
  ...await original<typeof import("../../agent-host/caller")>(),
  openAgentCaller: mocks.openAgentCaller,
}));
vi.mock("../../product-panels/application-use", () => ({ requirePanelEntry: mocks.requirePanelEntry }));
vi.mock("../../agent-runtime/skills", async (original) => ({
  ...await original<typeof import("../../agent-runtime/skills")>(),
  publishSkill: mocks.publishSkill,
  publishSkillPackage: mocks.publishSkillPackage,
}));
vi.mock("../../../infrastructure/product-storage-client", () => ({
  listStoredProducts: mocks.listStoredProducts,
  getStoredProducts: mocks.getStoredProducts,
}));

function writeSkill(root: string, name: string, description: string, heading: string, config?: Record<string, unknown>) {
  const dir = path.join(root, name);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, "SKILL.md"),
    `---\nname: ${name}\ndescription: ${description}\n---\n# ${heading}\n\nBody.\n`,
    "utf8",
  );
  if (config) {
    fs.writeFileSync(path.join(dir, "ontoplato.json"), JSON.stringify(config), "utf8");
  }
}

const runtimeRoot = fs.mkdtempSync(path.join(os.tmpdir(), "page-operator-prepare-runtime-"));
const skillsRoot = fs.mkdtempSync(path.join(os.tmpdir(), "page-operator-prepare-public-"));
const enRoot = path.join(skillsRoot, "en");
const zhRoot = path.join(skillsRoot, "zh");
writeSkill(enRoot, "ontoplato-page-operator", "Operate pages", "Page Operator", { callbacks: ["page-control"] });
writeSkill(enRoot, "ontoplato-query", "Query ontology", "Ontology Query", { callbacks: ["retrieval"] });
writeSkill(enRoot, "ontoplato-knowledge-submit", "Submit knowledge", "Knowledge Submit", { callbacks: ["knowledge-submit"] });
writeSkill(enRoot, "ontoplato-knowledge-governance", "Govern knowledge", "Knowledge Governance", { callbacks: ["governance"] });
writeSkill(enRoot, "ontoplato-ops-diagnosis", "Diagnose operations", "Quality Diagnosis", {
  callbacks: ["diagnosis-evidence"],
  selectionScope: "system-only",
});
writeSkill(zhRoot, "ontoplato-page-operator", "操作页面", "页面操作", { callbacks: ["page-control"], surface: "internal" });
writeSkill(zhRoot, "retriever-only", "取数员", "取数员", { callbacks: ["retrieval-session"] });
writeSkill(zhRoot, "restricted-skill", "系统专用", "系统专用", { selectionScope: "system-only" });
for (const name of [
  "ontoplato-gewu-modeling",
  "ontoplato-gewu-questions",
  "ontoplato-gewu-semantics",
  "ontoplato-gewu-quality",
  "ontoplato-gewu-extraction",
  "ontoplato-gewu-import",
  "gewu-mapping-rule-design",
  "gewu-ontology-direct-mapping",
  "gewu-ontology-incremental-modeling",
  "gewu-ontology-modeling",
  "gewu-ontology-modeling-report",
]) {
  writeSkill(enRoot, name, "GeWu system skill", "GeWu", {
    selectionScope: "system-only",
    ...(name === "ontoplato-gewu-modeling" ? { callbacks: ["page-control"] } : {}),
  });
}

const domainId = "domain";
const customGovernorRecord: StoredProductRecord = {
  domainId,
  kind: "SKILL",
  id: "custom-governor",
  ownerId: "user-1",
  name: "Custom Governor",
  status: "ACTIVE",
  revision: 1,
  scope: "domain" as const, storageVersion: "v1",
  createdAt: "2026-12-11T00:00:00.000Z",
  updatedAt: "2026-12-11T00:00:00.000Z",
  definition: {
    files: [
      {
        path: "SKILL.md",
        content: Buffer.from("---\nname: custom-governor\ndescription: Custom domain governor\n---\n# Custom Governor\n\nBody.\n", "utf8").toString("base64"),
      },
      {
        path: "ontoplato.json",
        content: Buffer.from(JSON.stringify({ callbacks: ["governance", "page-control"] }), "utf8").toString("base64"),
      },
    ],
  },
  references: [],
};

overrideContentPaths({
  runtimeRoot,
  prompts: [],
  skillsRoot,
  knowledgeRoot: process.cwd(),
  runtimeResources: [],
});

const { bindReferencedSkills, prepareAssistantSkills, validateAssistantSkills, validateCurrentPageContext } = await import("../skills");

const PAGE_OPERATOR_SKILL = platformSkillRef("ontoplato-page-operator");
const credentials = { token: "token", locale: "en" };
const placement = {
  applicationId: "app",
  entryKey: "entry",
  pageKey: "page",
  useId: "entry",
  panelId: "panel",
  path: "/applications/app/entry",
  memberPath: [],
};

afterAll(() => {
  fs.rmSync(runtimeRoot, { recursive: true, force: true });
  fs.rmSync(skillsRoot, { recursive: true, force: true });
});

beforeEach(() => {
  vi.clearAllMocks();
  mocks.publishSkill.mockImplementation(async (_root: string, skill: unknown) => ({ skill, digest: "a".repeat(64) }));
  mocks.publishSkillPackage.mockImplementation(async (pkg: { skill: unknown }) => ({ skill: pkg.skill, digest: "b".repeat(64) }));
  mocks.listStoredProducts.mockResolvedValue({ items: [customGovernorRecord], total: 1, nextCursor: null });
  mocks.getStoredProducts.mockResolvedValue(new Map([["custom-governor", customGovernorRecord]]));
});

it("gives page control to a custom agent only when a selected skill declares page-control", async () => {
  const without = await prepareAssistantSkills(domainId, { kind: "custom", skills: [] }, credentials);
  expect(without.pageControl).toBe(false);
  expect(without.callbacks.size).toBe(0);
  expect(without.skills).toEqual([]);

  const withOperator = await prepareAssistantSkills(domainId, { kind: "custom", skills: [PAGE_OPERATOR_SKILL] }, credentials);
  expect(withOperator.pageControl).toBe(true);
  expect([...withOperator.callbacks]).toEqual(["page-control"]);
  expect(withOperator.skills.map(({ skill }) => skill)).toEqual([PAGE_OPERATOR_SKILL]);
});

it("unions declared callbacks across platform and domain custom skills alike", async () => {
  const customGovernor = { namespace: { kind: "domain" as const, domainId }, name: "custom-governor" };
  const query = platformSkillRef("ontoplato-query");
  const submit = platformSkillRef("ontoplato-knowledge-submit");
  const prepared = await prepareAssistantSkills(
    domainId,
    { kind: "custom", skills: [query, submit, customGovernor] },
    credentials,
  );
  expect([...prepared.callbacks].sort()).toEqual(["governance", "knowledge-submit", "page-control", "retrieval"]);
  expect(prepared.pageControl).toBe(true);
  expect(mocks.publishSkill).toHaveBeenCalledTimes(2);
  expect(mocks.publishSkillPackage).toHaveBeenCalledTimes(1);
});

it("publishes locale-matched platform skills from skills/{zh,en} directly", async () => {
  const prepared = await prepareAssistantSkills(
    domainId,
    { kind: "custom", skills: [PAGE_OPERATOR_SKILL] },
    { token: "token", locale: "zh-CN" },
  );
  expect(prepared.skills).toEqual([{ skill: PAGE_OPERATOR_SKILL, digest: "a".repeat(64) }]);
  expect(mocks.publishSkill).toHaveBeenCalledWith(path.join(zhRoot, "ontoplato-page-operator"), PAGE_OPERATOR_SKILL);
});

it("keeps registered skill descriptions out of the prepared run definition", async () => {
  mocks.publishSkill.mockResolvedValue({
    skill: PAGE_OPERATOR_SKILL,
    digest: "a".repeat(64),
    description: "Registered publication metadata",
  });
  const prepared = await prepareAssistantSkills(domainId, { kind: "custom", skills: [PAGE_OPERATOR_SKILL] }, credentials);
  const request = {
    language: "en",
    input: { role: "user", content: "Question", timestamp: 1 },
    definition: {
      systemPrompt: "Instructions",
      modelId: null,
      skills: prepared.skills,
      sandbox: { limits: codeLimitsSchema.parse({}) },
      externalMcp: [],
    },
  };
  expect(prepared.skills[0]).not.toHaveProperty("description");
  expect(() => runtimeStartRunRequestSchema.parse(request)).not.toThrow();
});

it("accepts the exact admitted current placement and rejects mismatches as forbidden", async () => {
  mocks.requirePanelEntry.mockResolvedValue({
    use: { id: "entry", names: { en: "entry" }, pageKey: "page", panelId: "panel", path: "/applications/app/entry" },
  });
  await expect(validateCurrentPageContext(domainId, credentials, placement, "user")).resolves.toEqual(placement);

  for (const changed of [
    { ...placement, pageKey: "other-page" },
    { ...placement, panelId: "other-panel" },
    { ...placement, path: "/applications/app/other" },
    { ...placement, useId: "other-entry" },
  ]) {
    await expect(validateCurrentPageContext(domainId, credentials, changed, "user"))
      .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
  }
});

it("keeps system-only skills in the catalogue but rejects selecting them for a custom agent", async () => {
  const opsSkill = platformSkillRef("ontoplato-ops-diagnosis");
  await expect(validateAssistantSkills(domainId, [opsSkill], credentials))
    .rejects.toMatchObject({ status: 400, code: "SKILL_NOT_FOUND" });

  const prepared = await prepareAssistantSkills(domainId, { kind: "custom", skills: [opsSkill] }, credentials);
  expect(prepared.skills).toEqual([]);
  expect(prepared.pageControl).toBe(false);
  expect(mocks.publishSkill).not.toHaveBeenCalledWith(expect.anything(), opsSkill);
});

it("authorizes AGENT/USE and projects only mounted, supported, visible skills through the HTTP route", async () => {
  const { default: router } = await import("../../../api/routes/assistant");
  const { assistantStore } = await import("../store");
  const agentId = "11111111-1111-4111-8111-111111111111";
  const agent = {
    id: agentId, enabled: true, kind: "custom",
    skills: [
      { ...PAGE_OPERATOR_SKILL, preload: true },
      platformSkillRef("retriever-only"),
      platformSkillRef("restricted-skill"),
      { namespace: { kind: "domain", domainId: "other-domain" }, name: "custom-governor" },
    ],
  } as Awaited<ReturnType<typeof assistantStore.agent>>;
  const read = vi.spyOn(assistantStore, "agent").mockResolvedValue(agent);
  const app = express();
  app.use(express.json());
  app.use((req, _res, next) => {
    Object.assign(req, { domainId, userId: "user-1", token: "token", locale: req.header("Accept-Language") });
    next();
  });
  app.use("/api/assistant", router);
  const server = app.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const address = server.address() as { port: number };
    const url = `http://127.0.0.1:${address.port}/api/assistant/agents/${agentId}/available-skills`;
    mocks.requireAgent.mockRejectedValueOnce(new HttpError(403, "Forbidden", "FORBIDDEN"));
    expect((await fetch(url)).status).toBe(403);
    expect(mocks.listStoredProducts).not.toHaveBeenCalled();
    const response = await fetch(url, { headers: { "Accept-Language": "zh-CN" } });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({
      skills: [{ skill: PAGE_OPERATOR_SKILL, title: "页面操作", description: "操作页面", preload: true, surface: "internal" }],
    });
    expect(mocks.requireAgent).toHaveBeenLastCalledWith(agent, "USE", expect.objectContaining({ locale: "zh-CN" }));
    expect(mocks.publishSkill).not.toHaveBeenCalled();
    const malformed = await fetch(`http://127.0.0.1:${address.port}/api/assistant/sessions/${agentId}/runs`, {
      method: "POST", headers: { "Content-Type": "application/json", "Accept-Language": "zh-CN", "Idempotency-Key": agentId },
      body: JSON.stringify({ message: "Question", referencedSkills: [{ name: "malformed" }] }),
    });
    expect(malformed.status).toBe(400);
    expect(await malformed.json()).toMatchObject({ error: { message: "请选择当前智能体可用的技能。" } });
  } finally {
    read.mockRestore();
    await new Promise<void>(resolve => server.close(() => resolve()));
  }
});

it("binds localized references once, rejects unavailable references, and rechecks the current selection at prepare", async () => {
  const skills = [PAGE_OPERATOR_SKILL];
  const agent = { kind: "custom", skills };
  const references = await bindReferencedSkills(domainId, agent, credentials, "user-1",
    [PAGE_OPERATOR_SKILL, PAGE_OPERATOR_SKILL]);
  expect(references).toEqual([{ skill: PAGE_OPERATOR_SKILL, title: "Page Operator" }]);

  const unmounted = platformSkillRef("ontoplato-query");
  const wrongNamespace = { namespace: { kind: "domain" as const, domainId: "other-domain" }, name: PAGE_OPERATOR_SKILL.name };
  for (const ref of [unmounted, wrongNamespace]) {
    await expect(bindReferencedSkills(domainId, agent, credentials, "user-1", [ref])).rejects.toMatchObject({
      status: 403, code: "FORBIDDEN", message: "Select only skills available to this agent.",
    });
  }

  const prepared = await prepareAssistantSkills(domainId, agent, credentials, undefined, "user-1", [...references, ...references]);
  expect(prepared.skills).toEqual([{ skill: PAGE_OPERATOR_SKILL, digest: "a".repeat(64), preload: true, explicitlyReferenced: true }]);
  expect(skills).toEqual([PAGE_OPERATOR_SKILL]);
  expect((await prepareAssistantSkills(domainId, agent, credentials)).skills).toEqual([
    { skill: PAGE_OPERATOR_SKILL, digest: "a".repeat(64) },
  ]);
  await expect(prepareAssistantSkills(domainId, { ...agent, skills: [] }, credentials, undefined, "user-1", references))
    .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
});

it("sends resolved titles with the runtime input and refuses unavailable references before admission", async () => {
  const { assistantService } = await import("../service");
  const id = "22222222-2222-4222-8222-222222222222";
  const sessionRef = { providerId: "workbench", sessionId: id };
  const owner = { userId: "user-1", domainId };
  const actor = { id, domainId };
  const request = vi.fn(async (_path: string, _method: string, body: { input?: object }) => body.input ? {
    delivery: { messageId: id, sessionRef, runId: id, delivery: "run", status: "starting" },
    input: { id, runId: null, messageSeq: 1, contextSeq: null, message: body.input },
    pendingQuestions: [],
    replayed: false,
  } : {});
  const session = vi.spyOn(assistantService, "usableSession").mockResolvedValue({
    session: { agent_id: id }, agent: { kind: "custom", skills: [PAGE_OPERATOR_SKILL], class_names: [] },
    appId: undefined, client: { request },
  } as unknown as Awaited<ReturnType<typeof assistantService.usableSession>>);
  mocks.openAgentCaller.mockResolvedValue(actor);
  try {
    const message = { message: "Question", referencedSkills: [PAGE_OPERATOR_SKILL, PAGE_OPERATOR_SKILL] };
    const denied = { ...message, referencedSkills: [platformSkillRef("ontoplato-query")] };
    await expect(assistantService.send(id, id, denied, owner, credentials, "human")).rejects.toMatchObject({ status: 403 });
    expect(request).not.toHaveBeenCalled();
    const accepted = await assistantService.send(id, id, message, owner, credentials, "human");
    const referencedSkills = [{ skill: PAGE_OPERATOR_SKILL, title: "Page Operator" }];
    expect(request).toHaveBeenLastCalledWith(`/v1/channel/sessions/${id}/runs`, "POST",
      expect.objectContaining({ input: expect.objectContaining({ referencedSkills }) }), id);
    expect(accepted.input.message).toMatchObject({ referencedSkills });
  } finally {
    session.mockRestore();
  }
});

it("loads GeWu system-only built-in skills for the owning system agent", async () => {
  const prepared = await prepareAssistantSkills(domainId, { kind: "gewu-modeling", skills: [] }, credentials);
  expect(prepared.skills.map(entry => entry.skill.name)).toContain("ontoplato-gewu-modeling");
  expect(prepared.skills.map(entry => entry.skill.name)).toContain("ontoplato-gewu-import");
  expect(prepared.pageControl).toBe(true);
});
