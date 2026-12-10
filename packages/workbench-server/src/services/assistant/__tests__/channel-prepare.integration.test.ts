import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { randomUUID } from "node:crypto";
import express from "express";
import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from "vitest";
import type { AgentPrepareRequest } from "@ontomato/contracts/agent-channel";
import { HttpError } from "../../../utils/errors";
import { config } from "../../../config/application";
import { createFakeJavaProductStorage } from "../../../__tests__/fixtures/java-product-storage";

const state = vi.hoisted(() => ({ pool: undefined as pg.Pool | undefined, schema: "", runtimeSessions: new Set<string>() }));
vi.mock("../../../infrastructure/postgres", () => ({ getPostgresPool: () => state.pool, qualifiedTable: (name: string) => `"${state.schema}"."${name}"` }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class {
    async session(id: string) {
      if (!state.runtimeSessions.has(id)) throw new HttpError(404, "Session not found", "NOT_FOUND");
      return { session: { id }, latestRun: null, messages: [], pendingQuestions: [] };
    }
    async createSession(id: string) { state.runtimeSessions.add(id); }
  },
}));
vi.mock("../../../core/skills/registry/manager", () => ({ skillRegistryManager: {} }));
vi.mock("../authorization", () => ({ requireAgent: vi.fn() }));
vi.mock("../../skills/skill-manager", () => ({ skillManager: {}, skillReference: vi.fn() }));
vi.mock("../../skills/operations", () => ({ withDomainSkills: async (_domain: string, work: () => Promise<unknown>) => work() }));
// Admission is exercised through the real store and claim helper, without model preparation.
vi.mock("../prepare", () => ({
  prepareAnalystRun: async ({ a, input }: { a: { id: string }; input: unknown }) => ({
    language: "en", definition: { agentId: a.id }, input,
  }),
}));
vi.mock("../../ops-diagnosis/prepare", () => ({
  prepareOpsDiagnosisRun: async ({ a, input }: { a: { id: string }; input: unknown }) => ({
    language: "en", definition: { agentId: a.id }, input,
  }),
}));
import { ensureAssistantSchema } from "../../../infrastructure/postgres-migrations/20261028-assistant/schema";
import { ensureWorkspacesSchema } from "../../../infrastructure/postgres-migrations/20261109-workspaces/schema";
import { assistantStore } from "../store";
import { assistantService } from "../service";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");
const owner = { domainId: "domain", userId: "owner" };
const agentId = randomUUID();
const diagnosisId = randomUUID();
const previousQueryUrl = config.dataQuery.baseUrl;
const fakeStorage = createFakeJavaProductStorage();
let storageServer: Server;

beforeAll(async () => {
  state.schema = "channel_prepare_" + randomUUID().replaceAll("-", "");
  state.pool = new pg.Pool({ connectionString: database });
  await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
  await ensureAssistantSchema(state.pool);
  await ensureWorkspacesSchema(state.pool);

  const app = express();
  app.use(express.json());
  fakeStorage.mount(app, { token: "channel-prepare-token" });
  storageServer = app.listen(0, "127.0.0.1");
  await once(storageServer, "listening");
  config.dataQuery.baseUrl = `http://127.0.0.1:${(storageServer.address() as AddressInfo).port}`;
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "channel-prepare-token");

  for (const [id, kind, name] of [
    [agentId, "custom", "Agent"],
    [diagnosisId, "ops-diagnosis", "Diagnosis"],
  ] as const) {
    fakeStorage.seed({
      domainId: owner.domainId,
      kind: "AGENT",
      id,
      ownerId: null,
      name,
      status: "ACTIVE",
      definition: {
        kind,
        name,
        description: "",
        icon: null,
        enabled: true,
        systemPrompt: "",
        engine: "pi",
        modelSelection: { modelId: null },
        skills: [],
        classNames: [],
        enabledMcpServiceIds: [],
        delegationTargets: null,
        sortOrder: 0,
        applicationId: "agents",
        executionUserId: null,
        modelReferenceMigrated: true,
      },
    });
  }
});

beforeEach(async () => {
  vi.spyOn(assistantService, "admitAgent").mockResolvedValue({ agent: await assistantStore.agent(agentId, owner) });
});
afterEach(() => { vi.restoreAllMocks(); });
afterAll(async () => {
  config.dataQuery.baseUrl = previousQueryUrl;
  vi.unstubAllEnvs();
  storageServer?.closeAllConnections();
  if (storageServer) await new Promise<void>(resolve => storageServer.close(() => resolve()));
  if (state.pool) {
    await state.pool.query(`DROP SCHEMA "${state.schema}" CASCADE`);
    await state.pool.end();
  }
});

function prepared(sessionId: string): AgentPrepareRequest {
  const parent = { session: { providerId: "workbench", sessionId: randomUUID() }, runId: randomUUID() };
  return {
    mode: "run", language: "en", agent: { providerId: "workbench", agentId }, sessionId, runId: randomUUID(),
    actor: { id: randomUUID(), domainId: owner.domainId }, inputId: randomUUID(),
    input: { role: "notification", kind: "agent-message", source: parent, content: "Delegated work", timestamp: Date.now() },
    authority: { classNames: [], executionKind: "live" }, requestedBy: parent, root: parent,
  };
}
it("first channel preparation accepts the runtime's existing session and creates the assistant index", async () => {
  const id = randomUUID(), body = prepared(id); state.runtimeSessions.add(id);
  const result = await assistantService.prepare(body, owner, {});
  expect(result.definition.agentId).toBe(agentId);
  const session = await assistantStore.session(id, owner);
  expect(session.agent_id).toBe(agentId); expect(session.latest_run_id).toBe(body.runId); expect(session.origin).toBe("delegated");
});
it("trusted preparation still refuses a session already indexed for another owner", async () => {
  const id = randomUUID(); state.runtimeSessions.add(id);
  await state.pool!.query(`INSERT INTO "${state.schema}".assistant_sessions(id,domain_id,owner_id,agent_id) VALUES($1,$2,$3,$4)`, [id, owner.domainId, "other-owner", agentId]);
  await expect(assistantService.prepare(prepared(id), owner, {})).rejects.toMatchObject({ status: 404, code: "NOT_FOUND" });
  await expect(assistantStore.session(id, owner)).rejects.toMatchObject({ status: 404 });
});
it("client and scheduler creation remain strict for an existing runtime session", async () => {
  const id = randomUUID(); state.runtimeSessions.add(id);
  await expect(assistantService.create(id, owner, { agentId }, {})).rejects.toMatchObject({ status: 409, code: "IDEMPOTENCY_CONFLICT" });
  await expect(assistantService.create(id, owner, { agentId }, {}, "scheduled")).rejects.toMatchObject({ status: 409, code: "IDEMPOTENCY_CONFLICT" });
  await expect(assistantStore.session(id, owner)).rejects.toMatchObject({ status: 404 });
});
it("diagnosis agent uses the same unified assistant trusted-claim rule while client creation stays strict", async () => {
  vi.spyOn(assistantService, "admitAgent").mockResolvedValue({ agent: await assistantStore.agent(diagnosisId, owner) });
  const accepted = randomUUID(), client = randomUUID(); state.runtimeSessions.add(accepted); state.runtimeSessions.add(client);
  const body = { ...prepared(accepted), agent: { providerId: "workbench", agentId: diagnosisId } };
  const result = await assistantService.prepare(body, owner, { token: "initiator" });
  expect(result.definition.agentId).toBe(diagnosisId);
  const session = await assistantStore.session(accepted, owner);
  expect(session.agent_id).toBe(diagnosisId);
  await expect(assistantService.create(client, owner, { agentId: diagnosisId }, {})).rejects.toMatchObject({ status: 409, code: "IDEMPOTENCY_CONFLICT" });
});
