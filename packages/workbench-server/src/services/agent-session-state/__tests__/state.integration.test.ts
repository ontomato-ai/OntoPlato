import { randomUUID } from "node:crypto";
import { once } from "node:events";
import type { Server } from "node:http";
import express from "express";
import pg from "pg";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { AGENT_SESSION_STATE_MAX_BYTES, AGENT_SESSION_STATE_PATH } from "@ontomato/contracts/agent-session-state";
import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";

const state = vi.hoisted(() => ({ pool: undefined as pg.Pool | undefined, schema: "" }));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => state.pool,
  qualifiedTable: (name: string) => `"${state.schema}"."${name}"`,
}));
vi.mock("../../product-panels/java-panel-reads", () => ({
  admitEntryViaJava: async ({ applicationId, useId }: { applicationId: string; useId: string }, credentials: { token: string }) => {
    const [userId, domainId] = credentials.token.split(":");
    return { status: applicationId === "blocked" || !useId.startsWith("main") ? "forbidden" : "ready", viewer: { userId, domainId } };
  },
}));

const { ensureAssistantSchema } = await import("../../../infrastructure/postgres-migrations/20261028-assistant/schema");
const { ensureAgentSessionStatesSchema } = await import("../../../infrastructure/postgres-migrations/20261218-agent-session-states/schema");
const { agentSessionStateRouter } = await import("../../../api/routes/agent-session-state");
const { errorHandler } = await import("../../../api/middleware/error-handler");
const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");
let server: Server, base: string, session: string;
const table = (name: string) => `"${state.schema}"."${name}"`;
beforeAll(async () => {
  state.schema = `session_state_${randomUUID().replaceAll("-", "")}`;
  state.pool = new pg.Pool({ connectionString: database });
  await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
  await ensureAssistantSchema(state.pool);
  await ensureAgentSessionStatesSchema(state.pool);
  const app = express();
  app.use(express.json({ limit: "50mb" }));
  app.use(AGENT_SESSION_STATE_PATH, (req, res, next) => {
    if (!req.header("test-user")) { res.sendStatus(401); return; }
    const userId = req.header("test-user")!, domainId = req.header("test-domain") ?? "domain-a";
    Object.assign(req, { userId, domainId, token: `${userId}:${domainId}`, locale: "en" });
    next();
  }, agentSessionStateRouter);
  app.use(errorHandler);
  server = app.listen(0, "127.0.0.1"); await once(server, "listening");
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
});
beforeEach(async () => {
  await state.pool!.query(`TRUNCATE ${table("assistant_session_states")}, ${table("assistant_sessions")} CASCADE`);
  session = randomUUID();
  await state.pool!.query(`INSERT INTO ${table("assistant_sessions")} (id,domain_id,owner_id,agent_id) VALUES ($1,'domain-a','alice',$2)`, [session, randomUUID()]);
});
afterAll(async () => {
  server?.closeAllConnections();
  if (server) await new Promise<void>(resolve => server.close(() => resolve()));
  if (state.pool) { await state.pool.query(`DROP SCHEMA "${state.schema}" CASCADE`); await state.pool.end(); }
});

interface Caller { user?: string; domain?: string; app?: string; use?: string; headers?: Record<string, string> }
function call(init: RequestInit = {}, { user = "alice", domain = "domain-a", app = "app-a", use = "main", headers = {} }: Caller = {}, id = session) {
  return fetch(`${base}${AGENT_SESSION_STATE_PATH}/${app}/${id}?use=${use}`, {
    ...init, headers: { "test-user": user, "test-domain": domain, "Content-Type": "application/json", ...headers, ...init.headers },
  });
}
const read = (caller?: Caller, id?: string) => call({}, caller, id);
const write = (value: unknown, revision: string | null, caller?: Caller, id?: string) =>
  call({ method: "PUT", body: JSON.stringify({ value, revision }) }, caller, id);
const code = async (response: Response) => (await response.json()).error.code;

it("creates once, then accepts only the current revision, and a cleared value retires the old revision", async () => {
  expect(await (await read()).json()).toEqual({ value: null, revision: null });
  const exact = { b: "\u0000", a: [1, { d: 2, c: 3 }] };
  await write(exact, null, { app: "app-exact" });
  expect(JSON.stringify((await (await read({ app: "app-exact" })).json()).value)).toBe(JSON.stringify(exact));
  const first = await (await write({ draft: "d1" }, null)).json();
  const again = await write({ draft: "other" }, null);
  expect(again.status).toBe(412);
  expect(await code(again)).toBe("SESSION_STATE_CONFLICT");
  expect(await (await read()).json()).toEqual({ value: { draft: "d1" }, revision: first.revision });

  const cleared = await (await write(null, first.revision)).json();
  expect(cleared.revision).not.toBe(first.revision);
  expect(await (await read()).json()).toEqual({ value: null, revision: cleared.revision });
  expect((await write({ draft: "stale" }, first.revision)).status).toBe(412);
  expect((await write({ draft: "fresh" }, cleared.revision)).status).toBe(200);
});

it("lets only one of two writers on the same revision win", async () => {
  const creates = await Promise.all([write({ n: 1 }, null), write({ n: 2 }, null)]);
  expect(creates.map(r => r.status).sort()).toEqual([200, 412]);
  const { revision } = await (await read()).json();
  const updates = await Promise.all([write({ n: 3 }, revision), write({ n: 4 }, revision)]);
  expect(updates.map(r => r.status).sort()).toEqual([200, 412]);
});

it("keeps one state per application, shared by that application's entries", async () => {
  await write({ by: "a" }, null, { app: "app-a" });
  expect(await (await read({ app: "app-b" })).json()).toEqual({ value: null, revision: null });
  await write({ by: "b" }, null, { app: "app-b" });
  expect((await (await read({ app: "app-a", use: "main-2" })).json()).value).toEqual({ by: "a" });
  expect((await (await read({ app: "app-b" })).json()).value).toEqual({ by: "b" });
});

it("refuses other readers, other domains, unknown conversations, previews and blocked entries without revealing state", async () => {
  await write({ secret: true }, null);
  for (const caller of [{ user: "bob" }, { domain: "domain-b" }]) {
    expect((await read(caller)).status).toBe(404);
    expect((await write({ secret: false }, null, caller)).status).toBe(404);
  }
  expect((await read({}, randomUUID())).status).toBe(404);
  expect((await read({ headers: { [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader } })).status).toBe(422);
  expect((await read({ headers: { [AGENT_EXECUTION_HEADER]: "run" } })).status).toBe(403);
  expect((await read({ app: "blocked" })).status).toBe(403);
  expect((await read({ use: "other" })).status).toBe(403);
  expect((await fetch(`${base}${AGENT_SESSION_STATE_PATH}/app-a/${session}?use=main`)).status).toBe(401);
  expect((await read()).headers.get("cache-control")).toBe("private, no-store");
});

it("removes the rows with the conversation and never writes them back afterwards", async () => {
  const { revision } = await (await write({ draft: "d1" }, null)).json();
  await write({ by: "b" }, null, { app: "app-b" });
  await state.pool!.query(`DELETE FROM ${table("assistant_sessions")} WHERE id=$1`, [session]);
  expect((await state.pool!.query(`SELECT count(*)::int AS n FROM ${table("assistant_session_states")} WHERE session_id=$1`, [session])).rows[0].n).toBe(0);
  expect((await write({ draft: "late" }, null)).status).toBe(404);
  expect((await write({ draft: "late" }, revision)).status).toBe(404);
  expect((await state.pool!.query(`SELECT count(*)::int AS n FROM ${table("assistant_session_states")}`)).rows[0].n).toBe(0);
});

it("rejects a value over the byte limit and requires an explicit revision", async () => {
  const response = await write("x".repeat(AGENT_SESSION_STATE_MAX_BYTES), null);
  expect(response.status).toBe(413);
  expect(await code(response)).toBe("SESSION_STATE_TOO_LARGE");
  expect((await call({ method: "PUT", body: JSON.stringify({ value: 1 }) })).status).toBe(400);
});
