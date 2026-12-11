import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { randomUUID } from "node:crypto";
import express from "express";
import pg from "pg";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { config } from "../../../config/application";
import { createFakeJavaProductStorage } from "../../../__tests__/fixtures/java-product-storage";

const state = vi.hoisted(() => ({ pool: undefined as pg.Pool | undefined, schema: "" }));
vi.mock("../../../infrastructure/postgres", () => ({ getPostgresPool: () => state.pool, qualifiedTable: (name: string) => `"${state.schema}"."${name}"` }));

import { ensureAssistantSchema } from "../../../infrastructure/postgres-migrations/20261028-assistant/schema";
import { assistantStore } from "../store";
import { ensureProductPanelsSchema } from "../../../infrastructure/postgres-migrations/20261118-product-panels/schema";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");
const owner = { domainId: "domain", userId: "user" };
const agent = randomUUID();
const session = randomUUID();
const legacy = randomUUID();
const previousQueryUrl = config.dataQuery.baseUrl;
const fakeStorage = createFakeJavaProductStorage();
let storageServer: Server;

beforeAll(async () => {
  state.schema = "scope_facts_" + randomUUID().replaceAll("-", "");
  state.pool = new pg.Pool({ connectionString: database });
  await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
  await ensureAssistantSchema(state.pool);
  await ensureProductPanelsSchema(state.pool);

  const app = express();
  app.use(express.json());
  fakeStorage.mount(app, { token: "scope-facts-token" });
  storageServer = app.listen(0, "127.0.0.1");
  await once(storageServer, "listening");
  config.dataQuery.baseUrl = `http://127.0.0.1:${(storageServer.address() as AddressInfo).port}`;
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "scope-facts-token");

  fakeStorage.seed({
    domainId: "domain",
    kind: "AGENT",
    id: agent,
    ownerId: "user",
    name: "Agent",
    status: "ACTIVE",
    definition: {
      kind: "custom",
      name: "Agent",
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

  await state.pool.query(`INSERT INTO "${state.schema}".assistant_sessions(id,domain_id,owner_id,agent_id) VALUES($1,'domain','user',$2)`, [session, agent]);
  await state.pool.query(`INSERT INTO "${state.schema}".assistant_turns(id,session_id,retrieval_scope_id,request_seq,input_hash) VALUES($1,$2,$1,0,'old')`, [legacy, session]);
  await state.pool.query(`ALTER TABLE "${state.schema}".assistant_turns ALTER COLUMN retrieval_scope_id SET NOT NULL`);
  await ensureAssistantSchema(state.pool);
});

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

it("keeps old references and records new retrieval/governance references only when explicitly opened", async () => {
  expect((await assistantStore.turn(legacy, owner)).retrieval_scope_id).toBe(legacy);
  const id = randomUUID(), record = randomUUID();
  const { row } = await assistantStore.reserve(session, id, "New work", owner, []);
  expect(row.retrieval_scope_id).toBeNull();
  expect(row.governance_record_id).toBeNull();
  expect(await assistantStore.governanceWindow(id, owner)).toBeNull();
  await assistantStore.recordRetrievalScope(id, owner, id);
  await assistantStore.recordGovernanceWindow(id, owner, record);
  expect((await assistantStore.turn(id, owner)).retrieval_scope_id).toBe(id);
  expect(await assistantStore.governanceWindow(id, owner)).toBe(record);
  expect(await assistantStore.governanceWindow(id, { ...owner, domainId: "other" })).toBeNull();
});

it("tracks quality_pending on settled turns and clears it once quality finishes", async () => {
  const id = randomUUID();
  const { row } = await assistantStore.reserve(session, id, "Pending quality", owner, []);
  expect(row.quality_pending).toBe(false);
  await assistantStore.markQualityPending(id);
  // Still unsettled: unsettled turn reconciliation owns it until settled=true.
  expect((await assistantStore.qualityPending(50)).map(t => t.id)).not.toContain(id);
  await assistantStore.settled(id);
  expect((await assistantStore.qualityPending(50)).map(t => t.id)).toContain(id);
  await assistantStore.clearQualityPending(id);
  expect((await assistantStore.turn(id, owner)).quality_pending).toBe(false);
  expect((await assistantStore.qualityPending(50)).map(t => t.id)).not.toContain(id);
});
