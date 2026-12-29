import { beforeEach, expect, it, vi } from "vitest";
import { HttpError } from "../../../utils/errors";
import { RuntimeClient } from "../../../infrastructure/agent-runtime/client";
import { assistantService } from "../service";
import { assistantStore, type AgentRow, type SessionRow } from "../store";

const mocks = vi.hoisted(() => ({ query: vi.fn(), grant: vi.fn(), materialize: vi.fn() }));
vi.mock("../../app-builder/project-service", () => ({ ensureMaterializedWorkspace: mocks.materialize }));
vi.mock("../../../infrastructure/postgres", () => ({ getPostgresPool: () => ({ query: mocks.query }), qualifiedTable: (name: string) => name }));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (run: (client: { query: typeof mocks.query }) => unknown) => run({ query: mocks.query }),
}));
vi.mock("../../agent-host/session-claim", () => ({ lockSessionClaim: async () => {}, assertUnclaimedSession: async () => {} }));
vi.mock("../authorization", () => ({ requireAgent: mocks.grant }));
vi.mock("../../skills/registry-manager", () => ({ skillRegistryManager: {} }));

const owner = { domainId: "domain", userId: "owner" };
const credentials = { token: "user-token", locale: "en" };
const sessionId = "11111111-1111-4111-8111-111111111111";
const workspaceId = "22222222-2222-4222-8222-222222222222";
const agentId = "33333333-3333-4333-8333-333333333333";
const now = new Date("2026-11-25T00:00:00Z");
let persisted: SessionRow | undefined;
let sessionRuntime: RuntimeClient;


beforeEach(() => {
  vi.restoreAllMocks();
  vi.resetAllMocks();
  persisted = undefined;
  mocks.materialize.mockResolvedValue({ appId: "app-demo", workspaceId });
  vi.spyOn(assistantStore, "agent").mockResolvedValue({ id: agentId, enabled: true, kind: "app-builder" } as AgentRow);
  vi.spyOn(assistantStore, "session").mockImplementation(async () => persisted!);
  mocks.query.mockImplementation(async (sql: string, params: unknown[]) => {
    if (sql.includes("SELECT id FROM assistant_sessions")) return { rowCount: persisted ? 1 : 0 };
    if (sql.includes("INSERT INTO assistant_sessions")) {
      persisted = {
        id: sessionId, domain_id: owner.domainId, owner_id: owner.userId, agent_id: agentId, workspace_id: params[5],
        title: "", origin: "user", latest_run_id: null, application_id: "app-builder", created_at: now, updated_at: now,
      } as SessionRow;
      return { rowCount: 1 };
    }
    throw new Error(sql);
  });
  vi.spyOn(RuntimeClient.prototype, "request").mockResolvedValue({
    id: workspaceId, name: "App workspace", activeRunCount: 0, headCommit: "a".repeat(40),
    createdAt: now.toISOString(), updatedAt: now.toISOString(),
  });
  const recordRuntime = (client: RuntimeClient) => { sessionRuntime = client; };
  vi.spyOn(RuntimeClient.prototype, "createSession").mockImplementation(async function (this: RuntimeClient) {
    recordRuntime(this);
    return { session: { id: sessionId, domainId: owner.domainId, workspaceId, activeRunId: null,
      latestRunId: null, createdAt: now.toISOString(), updatedAt: now.toISOString() }, replayed: false };
  });
  vi.spyOn(RuntimeClient.prototype, "session").mockResolvedValue({ latestRun: null } as Awaited<ReturnType<RuntimeClient["session"]>>);
});

it("persists the workspace UUID and uses the application slot for runtime session creation and replay", async () => {
  const input = { agentId, context: { appId: "app-demo", clientContext: { tab: "files" } } };
  const created = await assistantService.create(sessionId, owner, input, credentials);
  expect(created).toMatchObject({ session: { id: sessionId, workspaceId }, replayed: false });
  expect(persisted?.workspace_id).toBe(workspaceId);
  expect(mocks.materialize).toHaveBeenCalledWith(owner, credentials, "app-demo");
  expect(RuntimeClient.prototype.createSession).toHaveBeenCalledWith(sessionId, workspaceId);
  expect(sessionRuntime).toMatchObject({
    domainId: owner.domainId, userId: owner.userId, workspaceOwnerId: "app:app-demo",
  });
  await expect(assistantService.create(sessionId, owner, input, credentials))
    .resolves.toMatchObject({ session: { workspaceId }, replayed: true });
});

it("requires an authorized application and rejects an explicit mismatched workspace", async () => {
  await expect(assistantService.create(sessionId, owner, { agentId, workspaceId }, credentials))
    .rejects.toMatchObject({ status: 400, code: "CONTEXT_REQUIRED" });
  await expect(assistantService.create(sessionId, owner, {
    agentId, context: { appId: "app-demo" }, workspaceId: sessionId,
  }, credentials)).rejects.toMatchObject({ status: 409, code: "WORKSPACE_CHANGED" });
  mocks.materialize.mockRejectedValueOnce(new HttpError(404, "not owned", "NOT_FOUND"));
  await expect(assistantService.create(sessionId, owner, { agentId, context: { appId: "app-private" } }, credentials))
    .rejects.toHaveProperty("status", 404);
  expect(persisted).toBeUndefined();
  expect(RuntimeClient.prototype.createSession).not.toHaveBeenCalled();
});

it("allocates no workspace when agent use is denied", async () => {
  mocks.grant.mockRejectedValueOnce(new HttpError(403, "grant", "FORBIDDEN"));
  await expect(assistantService.create(sessionId, owner, { agentId }, credentials)).rejects.toHaveProperty("status", 403);
  expect(RuntimeClient.prototype.request).not.toHaveBeenCalled();
  expect(persisted).toBeUndefined();
});

it("binds session filters inside the owner's query before applying the page limit without joining assistant_agents", async () => {
  mocks.query.mockResolvedValue({ rows: [] });
  const matchingAgentId = agentId;
  const excludedAgentId = "66666666-6666-4666-8666-666666666666";
  const matchingNameAgentId = "77777777-7777-4777-8777-777777777777";
  vi.spyOn(assistantStore, "channelAgents").mockResolvedValue([
    { id: matchingAgentId, kind: "regular", application_id: "agents", name: "Planner" } as AgentRow,
    { id: excludedAgentId, kind: "knowledge-governance", application_id: "agents", name: "Gov" } as AgentRow,
    { id: matchingNameAgentId, kind: "custom", application_id: "agents", name: "%Plan Helper" } as AgentRow,
  ]);
  vi.spyOn(assistantStore, "findAgentsByIds").mockResolvedValue(new Map());

  const after = { updatedAt: "2026-11-25T00:00:00.000123Z", id: sessionId };
  await assistantStore.listSessions(owner, {
    agentIds: [agentId], agentKinds: ["regular", "custom"], applicationId: "agents", excludeAgentKinds: ["knowledge-governance"],
    origins: ["user", "scheduled", "delegated"], workspaceId: null, after, search: "%Plan", limit: 3,
  });
  const [sql, params] = mocks.query.mock.lastCall!;
  expect(sql).not.toContain("assistant_agents");
  expect(sql).toContain("s.domain_id=$1 AND s.owner_id=$2");
  expect(sql).toContain("s.origin=ANY($3::text[])");
  expect(sql).toContain("(s.title ILIKE $4 ESCAPE '\\' OR s.agent_id=ANY($5::uuid[]))");
  expect(sql).toContain("s.agent_id=ANY($6::uuid[]) AND s.agent_id=ANY($7::uuid[])");
  expect(sql).toContain("s.workspace_id IS NULL AND (s.updated_at,s.id)<($8::timestamptz,$9::uuid)");
  expect(sql).toContain("ORDER BY s.updated_at DESC, s.id DESC");
  expect(sql.indexOf("s.agent_id=ANY($7::uuid[])")).toBeLessThan(sql.indexOf("LIMIT $10"));
  expect(params).toEqual([
    owner.domainId,
    owner.userId,
    ["user", "scheduled", "delegated"],
    "%\\%Plan%",
    [matchingNameAgentId],
    [agentId],
    [matchingAgentId, matchingNameAgentId],
    after.updatedAt,
    after.id,
    3,
  ]);

  await assistantStore.listSessions(owner, { agentId, workspaceId, limit: 3 });
  const [unfilteredSql, unfilteredParams] = mocks.query.mock.lastCall!;
  expect(unfilteredSql).not.toContain("assistant_agents");
  expect(unfilteredSql).not.toContain("s.origin");
  expect(unfilteredSql).not.toContain("s.latest_run_id IS NOT NULL");
  expect(unfilteredSql).toContain("s.agent_id=$3 AND s.workspace_id=$4");
  expect(unfilteredParams).toEqual([owner.domainId, owner.userId, agentId, workspaceId, 3]);
});


it("shares the owner page selection while keeping the workspace cursor and raw run status", async () => {
  const nextId = "44444444-4444-4444-8444-444444444444";
  const runId = "55555555-5555-4555-8555-555555555555";
  const row = {
    id: sessionId, domain_id: owner.domainId, owner_id: owner.userId, agent_id: agentId,
    workspace_id: workspaceId, title: "My project conversation", origin: "user", latest_run_id: runId,
    application_id: "app-demo", created_at: now, updated_at: now,
    cursorUpdatedAt: "2026-11-25T00:00:00.000123Z",
  };
  mocks.query.mockResolvedValueOnce({ rows: [row, { ...row, id: nextId }] }).mockResolvedValueOnce({ rows: [] });
  vi.spyOn(assistantStore, "findAgentsByIds").mockResolvedValue(new Map([
    [agentId, { id: agentId, application_id: "app-demo", name: "App Builder", kind: "app-builder" } as AgentRow],
  ]));
  const select = vi.spyOn(assistantStore, "listSessions");
  const latestRun = { id: runId, status: "stopped", stopReason: "stop", delegatedRunning: true } as const;
  const statuses = vi.spyOn(RuntimeClient.prototype, "sessionStatuses").mockResolvedValue([{
    session: {
      id: sessionId, domainId: owner.domainId, workspaceId, activeRunId: null,
      latestRunId: runId, createdAt: now.toISOString(), updatedAt: now.toISOString(),
    },
    latestRun,
  }]);

  const page = await assistantService.list(owner, { workspaceId, agentId, limit: 1 });
  const cursor = Buffer.from(JSON.stringify({ updatedAt: now.toISOString(), id: sessionId, agentId, workspaceId })).toString("base64url");
  expect(page).toMatchObject({ sessions: [{ id: sessionId, latestRun }], nextCursor: cursor });
  expect(statuses.mock.calls).toEqual([[[sessionId]]]);
  expect(select).toHaveBeenLastCalledWith(owner, { workspaceId, agentId, limit: 2, after: undefined });

  await expect(assistantService.list(owner, { workspaceId, agentId, limit: 1, cursor }))
    .resolves.toEqual({ sessions: [], nextCursor: null });
  expect(select).toHaveBeenLastCalledWith(owner, {
    workspaceId, agentId, limit: 2, after: { id: sessionId, updatedAt: now.toISOString() },
  });
  await expect(assistantService.list(owner, { workspaceId: nextId, agentId, limit: 1, cursor }))
    .rejects.toMatchObject({ status: 400, message: "Cursor filters differ" });
  expect(select).toHaveBeenCalledTimes(2);
  expect(statuses.mock.calls).toEqual([[[sessionId]]]);
});
