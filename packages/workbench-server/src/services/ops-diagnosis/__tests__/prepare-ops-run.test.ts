import express from "express";
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { spawn } from "node:child_process";
import path from "node:path";
import { afterAll, beforeEach, expect, it, vi } from "vitest";
import { runtimeStartRunRequestSchema } from "@ontomato/contracts/agent-runtime";
import { OPS_DIAGNOSIS_KIND } from "@ontomato/contracts/ops-diagnosis";
import { workbenchServerResourceRoot } from "../../../content/resources";
import type { AgentRow, SessionRow, TurnRow } from "../../assistant/store";

const mocks = vi.hoisted(() => ({
  publishPlatformSkillsForLocale: vi.fn(),
  validateCurrentPageContext: vi.fn(),
}));

vi.mock("../../assistant/skills", () => ({
  prepareSystemAgentSkills: async (
    _domainId: string,
    builtInSkills: unknown[],
    _extraSkills: unknown[],
    _credentials: unknown,
    pageSkillContext: unknown,
  ) => {
    const published = await mocks.publishPlatformSkillsForLocale(builtInSkills);
    const pageControl = published.callbacks.has("page-control");
    const currentPage = pageControl && pageSkillContext ? await mocks.validateCurrentPageContext(pageSkillContext) : null;
    return { ...published, pageControl, currentPage };
  },
  publishPlatformSkillsForLocale: mocks.publishPlatformSkillsForLocale,
  validateCurrentPageContext: mocks.validateCurrentPageContext,
}));
vi.mock("../../../config/environment", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../config/environment")>();
  return {
    ...actual,
    environment: {
      ...actual.environment,
      agentRuntime: () => ({ token: "test-callback-secret", callbackUrl: "http://workbench.test" }),
      queryTimeout: () => 30_000,
    },
  };
});
vi.mock("../../../config/query-settings", () => ({ getQueryTimeoutMs: () => 900_000 }));
vi.mock("../../../core/prompts/loader", () => ({ renderPrompt: () => "Diagnosis system prompt" }));
vi.mock("../../../i18n", () => ({
  resolveLocale: (locale?: string) => locale ?? "en",
  getOutputLanguageInstruction: () => "Reply in English",
}));

import { prepareOpsDiagnosisRun } from "../prepare";
import { unwrapCallbackCredential } from "../../agent-runtime/callback-credential";

const opsScript = path.resolve(workbenchServerResourceRoot, "../../skills/en/ontoplato-ops-diagnosis/scripts/ops.mjs");
const servers: Server[] = [];

afterAll(async () => {
  for (const server of servers.splice(0)) {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

const agentId = "33333333-3333-4333-8333-333333333333";
const sessionId = "11111111-1111-4111-8111-111111111111";
const runId = "22222222-2222-4222-8222-222222222222";
const agent: AgentRow = {
  id: agentId,
  domain_id: "domain-1",
  kind: OPS_DIAGNOSIS_KIND,
  name: "Quality diagnosis",
  description: "Read evidence and diagnose faults",
  icon: "wrench",
  enabled: true,
  owner_id: null, execution_user_id: null,
  system_prompt: null,
  model_selection: { modelId: "diagnosis-model" },
  skills: [{ namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-ops-diagnosis" }],
  class_names: [],
  enabled_mcp_service_ids: [],
  delegation_targets: [],
  sort_order: 3,
  application_id: "operations",
};
const session: SessionRow = {
  id: sessionId,
  domain_id: "domain-1",
  owner_id: "user-1",
  agent_id: agentId,
  workspace_id: null,

  title: "",
  origin: "user",
  latest_run_id: null,
  application_id: "operations",
  created_at: new Date(),
  updated_at: new Date(),
};
const turn: TurnRow = {
  id: runId,
  session_id: sessionId,
  request_seq: 0,
  retrieval_scope_id: null,
  governance_record_id: null,
  input_hash: "hash",
  class_names: [],
  admitted: false,
  settled: false,
  quality_pending: false,
  created_at: new Date(),
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.publishPlatformSkillsForLocale.mockImplementation(async (refs: unknown[]) => ({
    skills: refs.map((skill) => ({ skill, digest: "a".repeat(64) })),
    callbacks: new Set(["diagnosis-evidence", "page-control"]),
  }));
  mocks.validateCurrentPageContext.mockResolvedValue(null);
});

it("prepares a diagnosis run on assistant_sessions using the agent row model and narrowed evidence callback", async () => {
  const prepared = runtimeStartRunRequestSchema.parse(await prepareOpsDiagnosisRun({
    a: agent,
    session,
    turn,
    message: "Diagnose Turn",
    input: { role: "user", content: "Diagnose Turn", timestamp: 1 },
    inputId: "44444444-4444-4444-8444-444444444444",
    ontologyContext: null,
    owner: { domainId: "domain-1", userId: "user-1" },
    credentials: { token: "secret-token", locale: "en" },
    executionUserId: null,
    executionCredentials: { token: "secret-token", locale: "en" },

  }));

  expect(prepared.definition.agentId).toBe(agentId);
  expect(prepared.definition.delegationTargets).toEqual([]);
  expect(prepared.definition.modelId).toBe("diagnosis-model");
  expect(prepared.definition.systemPrompt).toContain("Page operations:");
  expect(prepared).not.toHaveProperty("environment");
  expect(JSON.stringify(prepared)).not.toContain("secret-token");
  expect(Object.keys(prepared.businessCallbacks ?? {}).sort()).toEqual(["diagnosisEvidence", "panelOperations"]);
  expect(prepared.businessCallbacks?.diagnosisEvidence).toMatchObject({
    baseUrl: "http://workbench.test/api/observe/evidence",
    credential: expect.stringMatching(/^wbc2\./),
  });
});

it("validates and narrates the current placement when invoked from an operations panel", async () => {
  mocks.validateCurrentPageContext.mockResolvedValue({ panelId: "builtin-product-ops-turn-evidence" });

  const prepared = runtimeStartRunRequestSchema.parse(await prepareOpsDiagnosisRun({
    a: agent,
    session,
    turn,
    message: "Diagnose selected turn",
    input: { role: "user", content: "Diagnose selected turn", timestamp: 1 },
    inputId: "44444444-4444-4444-8444-444444444444",
    ontologyContext: null,
    owner: { domainId: "domain-1", userId: "user-1" },
    credentials: { token: "secret-token", locale: "en" },
    executionUserId: null,
    executionCredentials: { token: "secret-token", locale: "en" },

    pageSkillContext: {
      applicationId: "operations", entryKey: "ops-turn-evidence", pageKey: "ops-turn-evidence",
      useId: "ops-turn-evidence", panelId: "builtin-product-ops-turn-evidence", path: "/operations/turn-evidence", memberPath: [],
    },
  }));

  expect(prepared.definition.systemPrompt).toContain("Page operations:");
  expect(prepared.definition.skills.map(({ skill }) => skill.name)).toEqual([
    "ontoplato-ops-diagnosis",
    "ontoplato-chart",
    "ontoplato-page-operator",
  ]);
  expect(prepared.definition.systemPrompt).toContain("builtin-product-ops-turn-evidence");
  expect(prepared.businessCallbacks?.panelOperations).toMatchObject({
    baseUrl: `http://workbench.test/api/assistant/executions/${runId}/panels`,
    credential: expect.stringMatching(/^wbc2\./),
  });
});

it("seals panelOperations with initiator credentials while diagnosisEvidence uses executionCredentials", async () => {
  const app = express();
  app.use(unwrapCallbackCredential);
  app.all("*", (req, res) => { res.json({ tk: req.headers.tk ?? null, apiKey: req.headers["x-api-key"] ?? null }); });
  const server = app.listen(0, "127.0.0.1");
  servers.push(server);
  await new Promise<void>((resolve) => server.once("listening", resolve));
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

  const prepared = runtimeStartRunRequestSchema.parse(await prepareOpsDiagnosisRun({
    a: agent,
    session,
    turn,
    message: "Diagnose with separate executor",
    input: { role: "user", content: "Diagnose with separate executor", timestamp: 1 },
    inputId: "44444444-4444-4444-8444-444444444444",
    ontologyContext: null,
    owner: { domainId: "domain-1", userId: "initiator-1" },
    credentials: { token: "initiator-token", locale: "en" },
    executionUserId: "executor-1",
    executionCredentials: { token: "executor-token", locale: "en" },
  }));

  const evidenceUnwrapped = await (await fetch(`${base}/api/observe/evidence/logs/workbench`, {
    headers: { "X-Ontomato-Callback-Credential": prepared.businessCallbacks!.diagnosisEvidence!.credential, "X-Ontomato-Run-Id": runId },
  })).json();
  expect(evidenceUnwrapped).toEqual({ tk: "executor-token", apiKey: null });

  const panelsUnwrapped = await (await fetch(`${base}/api/assistant/executions/${runId}/panels/read`, {
    headers: { "X-Ontomato-Callback-Credential": prepared.businessCallbacks!.panelOperations!.credential, "X-Ontomato-Run-Id": runId },
  })).json();
  expect(panelsUnwrapped).toEqual({ tk: "initiator-token", apiKey: null });
});

it("seals callback credentials from executionCredentials (initiator on live runs, bound actor on preview runs)", async () => {
  const app = express();
  app.use(unwrapCallbackCredential);
  app.all("*", (req, res) => { res.json({ tk: req.headers.tk ?? null, apiKey: req.headers["x-api-key"] ?? null }); });
  const server = app.listen(0, "127.0.0.1");
  servers.push(server);
  await new Promise<void>((resolve) => server.once("listening", resolve));
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  const evidence = async (credential: string) => (await fetch(`${base}/api/observe/evidence/logs/workbench`, {
    headers: { "X-Ontomato-Callback-Credential": credential, "X-Ontomato-Run-Id": runId },
  })).json();

  const livePrepared = runtimeStartRunRequestSchema.parse(await prepareOpsDiagnosisRun({
    a: agent, session, turn, message: "Check live",
    input: { role: "user", content: "Check live", timestamp: 1 },
    inputId: "44444444-4444-4444-8444-444444444444",
    ontologyContext: null,
    owner: { domainId: "domain-1", userId: "user-1" },
    credentials: { apiKey: "caller-api-key", locale: "en" },
    executionUserId: null,
    executionCredentials: { apiKey: "caller-api-key", locale: "en" },
  }));
  expect(await evidence(livePrepared.businessCallbacks!.diagnosisEvidence!.credential))
    .toEqual({ tk: null, apiKey: "caller-api-key" });

  const previewPrepared = runtimeStartRunRequestSchema.parse(await prepareOpsDiagnosisRun({
    a: agent, session, turn, message: "Check preview",
    input: { role: "user", content: "Check preview", timestamp: 1 },
    inputId: "44444444-4444-4444-8444-444444444445",
    ontologyContext: null,
    owner: { domainId: "domain-1", userId: "user-1" },
    credentials: { token: "initiator-token", locale: "en" },
    executionUserId: "preview-executor",
    executionCredentials: { apiKey: "preview-executor-key", locale: "en" },
  }));
  expect(await evidence(previewPrepared.businessCallbacks!.diagnosisEvidence!.credential))
    .toEqual({ tk: null, apiKey: "preview-executor-key" });
});

it("ops.mjs uses forwarded path and callback credential in platform mode, and /api/observe/evidence + tk outside", async () => {
  const seen: { url: string; headers: IncomingMessage["headers"] }[] = [];
  const server = createServer((req, res) => {
    seen.push({ url: req.url ?? "", headers: req.headers });
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ ok: true }));
  });
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

  async function runCli(env: Record<string, string>) {
    return new Promise<{ code: number | null; stdout: string; stderr: string }>((resolve, reject) => {
      const child = spawn(process.execPath, [opsScript, "health", "{}"], { env: { PATH: process.env.PATH ?? "", ...env } });
      let stdout = "", stderr = "";
      child.stdout.on("data", (d) => { stdout += d; });
      child.stderr.on("data", (d) => { stderr += d; });
      child.on("error", reject);
      child.on("close", (code) => resolve({ code, stdout, stderr }));
    });
  }

  const platformResult = await runCli({
    ONTOMATO_SKILL_SCENARIO: "platform",
    ONTOMATO_DIAGNOSIS_EVIDENCE_URL: `${base}/diagnosisEvidence`,
    ONTOMATO_EXECUTION_CALLBACK: "session-callback-placeholder",
    ONTOMATO_TK: "session-callback-placeholder",
    ONTOMATO_SESSION_ID: sessionId,
    ONTOMATO_LANGUAGE: "zh-CN",
  });
  expect(platformResult.code, platformResult.stderr).toBe(0);
  expect(seen[0]).toMatchObject({
    url: "/diagnosisEvidence/health?",
    headers: {
      "x-ontomato-callback-credential": "session-callback-placeholder",
      "x-ontomato-session-id": sessionId,
      "accept-language": "zh-CN",
    },
  });
  expect(seen[0].headers.tk).toBeUndefined();
  expect(seen[0].headers["x-ontomato-run-id"]).toBeUndefined();

  const externalResult = await runCli({
    ONTOMATO_WORKBENCH_URL: base,
    ONTOMATO_TK: "external-user-tk",
  });
  expect(externalResult.code, externalResult.stderr).toBe(0);
  expect(seen[1]).toMatchObject({
    url: "/api/observe/evidence/health?",
    headers: { tk: "external-user-tk" },
  });
});
