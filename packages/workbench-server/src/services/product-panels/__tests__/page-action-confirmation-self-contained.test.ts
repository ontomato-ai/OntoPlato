import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  APPLICATION, APPLICATION_PUBLISH_BUILDER_SOURCE, APPLICATION_RESTORE_SOURCE_COMMIT, APPLICATION_SYNC_BUILDER_SOURCE,
} from "@ontomato/contracts/platform-object-types";
import type { PanelOperationIntent } from "@ontomato/contracts/panel-agent";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { PREVIEW_WRITE_FORBIDDEN } from "@ontomato/contracts/execution-context";
import type { RuntimeRun } from "@ontomato/contracts/agent-runtime";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  backend: vi.fn(),
  run: vi.fn(),
  session: vi.fn(),
  request: vi.fn(),
  panel: vi.fn(),
  projection: vi.fn(),
  pages: vi.fn(),
  restore: vi.fn(),
  sessionActor: vi.fn(),
  publishBuilderSource: vi.fn(),
  listUncommitted: vi.fn(),
  restoreBuilderSource: vi.fn(),
  syncBuilderSource: vi.fn(),
  confirmBeforeExecute: true,
  getBuilderProjectStatus: vi.fn(),
}));

vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query: mocks.query }),
  qualifiedTable: (name: string) => name,
}));
vi.mock("../../../config/environment", () => ({
  environment: {
    agentRuntime: () => ({ callbackUrl: "http://workbench.test", queryServiceToken: "fixture-service" }),
    workbenchInternalUrl: () => "http://workbench.test",
  },
}));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://owner.test" } } }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class {
    run = mocks.run;
    session = mocks.session;
    request = mocks.request;
  },
}));
vi.mock("../../assistant/store", () => ({
  assistantStore: {
    turn: async () => ({}),
    findAgent: async () => undefined,
    session: async () => ({ id: "11111111-1111-4111-8111-111111111111", agent_id: "app-builder", workspace_id: null }),
  },
}));
vi.mock("../../skills/skill-manager", () => ({ skillManager: {} }));
vi.mock("../../skills/view", () => ({ readSkillView: vi.fn() }));
vi.mock("../../assistant/skills", () => ({ readAssistantSkillView: mocks.pages }));
vi.mock("../../../utils/backend-client", () => ({
  backendGet: mocks.backend,
  backendPost: mocks.backend,
  buildBackendHeaders: (token: string, _x: unknown, _l: unknown, key: string, headers: object) => ({
    ...headers,
    ...(token ? { tk: token } : {}),
    ...(key ? { "X-API-Key": key } : {}),
  }),
}));
vi.mock("../../agent-host/caller", () => ({
  restoreAgentCaller: mocks.restore,
  readAgentSessionActor: mocks.sessionActor,
  openAgentCaller: async () => ({ id: "U", domainId: "d" }),
}));
vi.mock("../current", () => ({
  readCurrentPanelRecord: mocks.panel,
  async requireDirectPanelMember(
    owner: unknown,
    credentials: unknown,
    panel: { manifest: { members: Record<string, { target: { projectionId: string } }> } },
    key: string,
  ) {
    const member = panel.manifest.members[key]!;
    const { binding, ...projection } = await mocks.projection(owner, credentials, member.target.projectionId);
    return {
      member,
      projection: {
        ...projection,
        binding,
        data: {
          createForm: { source: { type: binding }, read: "createForm", params: {} },
        },
        operations: projection.operations ?? {
          save: {
            operation: { kind: "PlatformOperation", id: APPLICATION_PUBLISH_BUILDER_SOURCE },
          },
        },
      },
    };
  },
}));
vi.mock("../../app-builder/project-service", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../app-builder/project-service")>(),
  publishApplicationBuilderSource: mocks.publishBuilderSource,
  getBuilderProjectStatus: mocks.getBuilderProjectStatus,
  listBuilderUncommittedFiles: mocks.listUncommitted,
  restoreApplicationSourceCommit: mocks.restoreBuilderSource,
  syncApplicationBuilderSource: mocks.syncBuilderSource,
}));

const operationsModule = await import("../operations");
const { panelOperationsRouter } = await import("../../../api/routes/product-panels");

const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const owner = { domainId: "d", userId: "U" };
const credentials = { token: "U-token", locale: "zh-CN" };
const use = {
  id: "app-builder-main",
  pageKey: "main",
  panelId: "P-app-builder",
  path: "/app-builder",
  names: { "zh-CN": "应用构建", en: "App Builder" },
};
const root = { providerId: "workbench", sessionId: uuid(1) };
const runId = uuid(3);
const commitFrozen = "a".repeat(40);
const commitLater = "b".repeat(40);
const releaseId = uuid(50);

let intents: Map<string, PanelOperationIntent>;
let currentRun: RuntimeRun;

function publishRequest(appId: string, values: Record<string, unknown>, toolCallId?: string) {
  return {
    applicationId: "app-builder",
    useId: use.id,
    operationId: "publishForm.save",
    call: {
      target: { kind: "draft" as const },
      input: { values: { appId, ...values }, submittedFields: Object.keys(values).map((k) => `/${k}`) },
    },
    ...(toolCallId ? { agentRun: { runId, sessionId: root.sessionId, toolCallId } } : {}),
  };
}

beforeEach(() => {
  vi.resetAllMocks();
  intents = new Map();
  mocks.confirmBeforeExecute = true;
  currentRun = {
    id: runId,
    sessionId: root.sessionId,
    status: "running",
    executionUserId: null,
    channel: {
      agent: { providerId: "workbench", agentId: "app-builder" },
      actor: { id: "U", domainId: "d" },
      authority: { classNames: [], executionKind: "live" },
      root: { session: root, runId: uuid(10) },
      requestedBy: null,
      userRecipient: { session: root, actor: { id: "U", domainId: "d" } },
    },
    resolvedSkills: [],
  } as unknown as RuntimeRun;
  mocks.run.mockResolvedValue({ run: currentRun });
  mocks.pages.mockResolvedValue({});
  mocks.restore.mockResolvedValue({ owner });
  mocks.session.mockResolvedValue({ messages: [] });
  mocks.request.mockResolvedValue({});
  mocks.backend.mockResolvedValue({
    text: JSON.stringify({
      success: true,
      data: { applicationId: "app-builder", use, menu: { singleEntry: true, groups: [], panelUses: [] } },
    }),
  });
  mocks.panel.mockResolvedValue({
    id: "P-app-builder",
    manifest: {
      state: {},
      members: {
        publishForm: { target: { projectionId: "proj-publish-form" }, inputs: {} },
      },
    },
  });
  mocks.projection.mockResolvedValue({
    id: "proj-publish-form",
    name: "Publish Form",
    componentId: "ObjectForm",
    binding: { kind: "PlatformObjectType", id: APPLICATION },
    inputs: {},
  });
  mocks.getBuilderProjectStatus.mockImplementation(async (_o: unknown, _c: unknown, appId: string) => ({
    appId,
    name: appId === "app-demo" ? "示例应用" : "其他应用",
    icon: "box",
    materialized: true,
    headCommit: commitFrozen,
  }));
  mocks.publishBuilderSource.mockImplementation(async (_o: unknown, _c: unknown, appId: string, body: { commit?: string | null }) => ({
    appId,
    releaseId,
    commit: body.commit ?? commitLater,
  }));

  mocks.query.mockImplementation(async (sql: string, args: unknown[]) => {
    if (sql.startsWith("SELECT confirm_before")) return { rows: [{ confirm_before_execute: mocks.confirmBeforeExecute }] };
    if (sql.includes("question_id=$3") && sql.startsWith("SELECT intent")) {
      const [domainId, userId, questionId] = args;
      for (const intent of intents.values()) {
        if (
          intent.initiator.domainId === domainId
          && intent.initiator.userId === userId
          && intent.source.kind === "agent-page"
          && intent.source.questionId === questionId
        ) {
          return { rows: [{ intent: structuredClone(intent) }] };
        }
      }
      return { rows: [] };
    }
    if (sql.includes("toolCallId")) {
      const [domainId, userId, argRunId, toolCallId] = args;
      for (const intent of intents.values()) {
        if (
          intent.initiator.domainId === domainId
          && intent.initiator.userId === userId
          && intent.source.kind === "agent-page"
          && intent.source.runId === argRunId
          && intent.source.toolCallId === toolCallId
        ) {
          return { rows: [{ intent: structuredClone(intent) }] };
        }
      }
      return { rows: [] };
    }
    if (sql.startsWith("SELECT intent")) {
      const id = String(args[sql.startsWith("SELECT intent,owner_id") ? 1 : 2]);
      return { rows: intents.has(id) ? [{ intent: structuredClone(intents.get(id)), owner_id: owner.userId }] : [] };
    }
    if (sql.startsWith("INSERT INTO panel_operation_intents")) {
      const id = String(args[1]);
      if (!intents.has(id)) intents.set(id, structuredClone(args[4] as PanelOperationIntent));
      return { rows: [] };
    }
    if (sql.includes("'{invalidated}'") && sql.includes("question_id=$3")) {
      const [domainId, userId, questionId, reasonJson] = args;
      const reason = JSON.parse(String(reasonJson));
      for (const [id, intent] of intents) {
        if (
          intent.initiator.domainId === domainId
          && intent.initiator.userId === userId
          && intent.source.kind === "agent-page"
          && intent.source.questionId === questionId
          && !intent.dispatched
          && !intent.invalidated
        ) {
          intent.invalidated = reason;
          return { rows: [{ id, intent: structuredClone(intent) }] };
        }
      }
      return { rows: [] };
    }
    if (sql.includes("'{invalidated}'") && sql.includes("handlerRef")) {
      const [domainId, userId, excludeId, handlerRef, valuesJson, reasonJson] = args;
      const expectedValues = JSON.parse(String(valuesJson)) as Record<string, unknown>;
      const reason = JSON.parse(String(reasonJson));
      const rows = [];
      for (const [id, intent] of intents) {
        if (
          intent.initiator.domainId !== domainId
          || intent.initiator.userId !== userId
          || id === excludeId
          || intent.source.kind !== "agent-page"
          || !intent.source.questionId
          || intent.dispatched
          || intent.invalidated
          || intent.operation.handlerRef !== handlerRef
          || !("call" in intent)
        ) continue;
        const values = (intent.call.input.values ?? {}) as Record<string, unknown>;
        if (Object.entries(expectedValues).every(([k, v]) => values[k] === v)) {
          intent.invalidated = reason;
          rows.push({ id, intent: structuredClone(intent) });
        }
      }
      return { rows };
    }
    if (sql.includes("'{invalidated}'") && sql.includes("id<>$3")) {
      return { rows: [] };
    }
    if (sql.includes("'{invalidated}'") && sql.includes("WHERE domain_id=$1 AND owner_id=$2 AND id=$3")) {
      const id = String(args[2]);
      const val = intents.get(id);
      if (!val || val.dispatched || val.invalidated) return { rowCount: 0 };
      val.invalidated = JSON.parse(String(args[3]));
      return { rowCount: 1 };
    }
    if (sql.includes("AND intent->>'dispatched'='false'")) {
      const id = String(args[2]);
      const value = intents.get(id)!;
      if (value.dispatched || value.invalidated) return { rowCount: 0 };
      intents.set(id, structuredClone(args[3] as PanelOperationIntent));
      return { rowCount: 1 };
    }
    if (sql.includes("jsonb_set")) {
      const id = String(args[2]);
      intents.get(id)!.outcome = JSON.parse(String(args[3]));
      return { rowCount: 1 };
    }
    throw new Error(`Unexpected SQL: ${sql}`);
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("self-contained agent page action confirmations", () => {
  it("freezes the latest committed SHA into the publish intent without committing, stating app name and commit hash in the prompt", async () => {
    const prepared = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-demo", { icon: "box" }, "tc-publish-1"),
      "Alice",
    );

    expect(mocks.getBuilderProjectStatus).toHaveBeenCalledWith(owner, credentials, "app-demo");
    const stored = intents.get(prepared.intentId)!;
    expect("call" in stored && (stored.call.input.values as Record<string, unknown>).commit).toBe(commitFrozen);

    expect(mocks.publishBuilderSource).not.toHaveBeenCalled();
    mocks.getBuilderProjectStatus.mockResolvedValue({ materialized: true, headCommit: commitLater });
    const questionCall = mocks.request.mock.calls.find(([path]) => path === "/v1/channel/user-questions");
    expect(questionCall).toBeDefined();
    const promptBody = questionCall![2] as { message: string };
    expect(promptBody.message).toContain("示例应用");
    expect(promptBody.message).toContain(commitFrozen.slice(0, 7));

    // Confirming from chat dispatches the frozen commit even when the drawer is closed and newer commits exist.
    const dispatched = await (operationsModule as unknown as {
      dispatchPendingAgentPageQuestion: (
        o: typeof owner,
        c: typeof credentials,
        qId: string,
      ) => Promise<unknown>;
    }).dispatchPendingAgentPageQuestion(owner, credentials, prepared.questionId!);

    expect(dispatched).toMatchObject({
      kind: "dispatched",
      response: {
        kind: "dispatched",
        intentId: prepared.intentId,
        outcome: { kind: "success", data: { appId: "app-demo", releaseId, commit: commitFrozen } },
      },
    });
    expect(mocks.publishBuilderSource).toHaveBeenCalledWith(
      owner,
      credentials,
      "app-demo",
      expect.objectContaining({ icon: "box", commit: commitFrozen }),
    );
  });

  it("settles pending publish confirmations for the same app when the user completes publish in the drawer, posting a display-only notice without waking the agent", async () => {
    const pendingDemo = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-demo", { icon: "box" }, "tc-publish-demo"),
      "Alice",
    );
    const pendingOther = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-other", { icon: "box" }, "tc-publish-other"),
      "Alice",
    );
    const refused = await operationsModule.prepareHumanPanelOperation(owner, credentials, publishRequest("app-demo", { icon: "box" }, "tc-refused"));
    mocks.publishBuilderSource.mockRejectedValueOnce(new HttpError(403, "Application edit permission required", "PRODUCT_FORBIDDEN"));
    expect(await operationsModule.dispatchHumanPanelOperation(owner, credentials, refused.intentId)).toMatchObject({
      kind: "dispatched", outcome: { kind: "refusal", code: "PRODUCT_FORBIDDEN" },
    });
    expect(intents.get(pendingDemo.intentId)?.invalidated).toBeUndefined();
    if (refused.questionId) {
      const lateRefused = await operationsModule.dispatchPendingAgentPageQuestion(owner, credentials, refused.questionId);
      expect(lateRefused).toMatchObject({ kind: "already-settled", status: "refused", code: "PRODUCT_FORBIDDEN" });
      if (lateRefused.kind === "already-settled") expect(lateRefused.message).not.toContain("已经执行过");
    }
    mocks.request.mockClear();

    // User manually completes publish for app-demo in the drawer.
    const humanPrepared = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-demo", { icon: "box" }),
      "Alice",
    );
    const openingAccess = { granted: ["Current panel"], notGranted: ["Borrowed metric"] };
    mocks.publishBuilderSource.mockResolvedValueOnce({ appId: "app-demo", releaseId, commit: commitLater, openingAccess });
    const humanDispatched = await operationsModule.dispatchHumanPanelOperation(owner, credentials, humanPrepared.intentId);
    expect(humanDispatched).toMatchObject({
      kind: "dispatched",
      outcome: {
        kind: "success",
        data: { appId: "app-demo", releaseId, commit: commitLater, openingAccess },
        message: "本域全员已获使用权：Current panel。 未开放（当前账号无权授予，请在权限策略的入口页签补齐）：Borrowed metric。",
        affected: { objects: [{ objectType: APPLICATION, primaryKey: "app-demo" }], objectTypes: [APPLICATION] },
      },
    });
    expect(humanDispatched).not.toHaveProperty("outcome.created");
    expect(mocks.publishBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", { icon: "box" });

    // Only app-demo's pending confirmation is settled; app-other stays open.
    expect(intents.get(pendingDemo.intentId)?.invalidated).toEqual({
      code: "COMPLETED_IN_DRAWER",
      message: "这次发布已经在抽屉里完成",
    });
    expect(intents.get(pendingOther.intentId)?.invalidated).toBeUndefined();

    // Display-only notice posted to session without starting any run.
    expect(mocks.request).toHaveBeenCalledTimes(1);
    expect(mocks.request).toHaveBeenCalledWith(
      `/v1/channel/sessions/${root.sessionId}/notices`,
      "POST",
      { content: "这次发布已经在抽屉里完成", replyTo: pendingDemo.questionId },
      expect.any(String),
    );
    expect(mocks.request.mock.calls.some(([path]) => String(path).endsWith("/runs"))).toBe(false);

    // Late replies after settlement return clear Chinese notice without error or publish execution.
    mocks.publishBuilderSource.mockClear();
    const lateDispatch = await (operationsModule as unknown as {
      dispatchPendingAgentPageQuestion: (o: typeof owner, c: typeof credentials, qId: string) => Promise<unknown>;
    }).dispatchPendingAgentPageQuestion(owner, credentials, pendingDemo.questionId!);
    expect(lateDispatch).toEqual({
      kind: "already-settled",
      intentId: pendingDemo.intentId,
      status: "executed",
      code: "COMPLETED_IN_DRAWER",
      message: "这次发布已经在抽屉里完成",
    });
    expect(mocks.publishBuilderSource).not.toHaveBeenCalled();

    const lateLookup = await (operationsModule as unknown as {
      findSettledAgentPageQuestionMessage: (o: typeof owner, locale: string | undefined, qId: string) => Promise<unknown>;
    }).findSettledAgentPageQuestionMessage(owner, "zh-CN", pendingDemo.questionId!);
    expect(lateLookup).toEqual({
      status: "executed",
      code: "COMPLETED_IN_DRAWER",
      message: "这次发布已经在抽屉里完成",
    });
  });

  it("freezes automatic agent publication with no question and writes only at dispatch", async () => {
    mocks.confirmBeforeExecute = false;
    const prepared = await operationsModule.prepareHumanPanelOperation(
      owner, credentials, publishRequest("app-demo", { icon: "box" }, "tc-auto-publish"),
    );
    expect(prepared).toMatchObject({ autoMode: true });
    expect(prepared.questionId).toBeUndefined();
    expect(mocks.publishBuilderSource).not.toHaveBeenCalled();
    expect(mocks.request.mock.calls.some(([path]) => path === "/v1/channel/user-questions")).toBe(false);

    mocks.getBuilderProjectStatus.mockResolvedValue({ materialized: true, headCommit: commitLater });
    expect(await operationsModule.dispatchHumanPanelOperation(owner, credentials, prepared.intentId)).toMatchObject({
      kind: "dispatched", outcome: { kind: "success", data: { commit: commitFrozen } },
    });
    expect(mocks.publishBuilderSource).toHaveBeenCalledWith(owner, credentials, "app-demo", { icon: "box", commit: commitFrozen });
  });

  it("requires human confirmation for an App Builder preview run, freezes HEAD, and publishes through the same operation once confirmed", async () => {
    currentRun.channel!.authority.executionKind = "preview";
    mocks.confirmBeforeExecute = false;
    const prepared = await operationsModule.prepareHumanPanelOperation(
      owner, credentials, publishRequest("app-demo", { name: "Preview app", icon: "box" }, "tc-preview-publish"),
    );
    expect(prepared).toMatchObject({ autoMode: false, questionId: expect.any(String) });
    expect(mocks.getBuilderProjectStatus).toHaveBeenCalledWith(owner, { ...credentials, executionKind: "preview" }, "app-demo", { localWrite: true });
    expect(mocks.publishBuilderSource).not.toHaveBeenCalled();
    expect(intents.get(prepared.intentId)).toMatchObject({
      source: { executionKind: "preview" },
      call: { input: { values: { name: "Preview app", icon: "box", commit: commitFrozen } } },
    });
    const questionCall = mocks.request.mock.calls.find(([path]) => path === "/v1/channel/user-questions");
    expect(questionCall).toBeDefined();
    const promptBody = questionCall![2] as { message: string };
    expect(promptBody.message).toContain("Preview app");
    expect(promptBody.message).toContain(commitFrozen.slice(0, 7));

    mocks.getBuilderProjectStatus.mockResolvedValue({ materialized: true, headCommit: commitLater });
    const agentCaller = { ...credentials, headers: { [AGENT_EXECUTION_HEADER]: runId } };
    await expect(
      operationsModule.dispatchPendingAgentPageQuestion(owner, agentCaller, prepared.questionId!),
    ).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
    await expect(
      operationsModule.dispatchHumanPanelOperation(owner, agentCaller, prepared.intentId),
    ).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });
    expect(mocks.publishBuilderSource).not.toHaveBeenCalled();
    expect(intents.get(prepared.intentId)?.dispatched).toBe(false);

    expect(await operationsModule.dispatchPendingAgentPageQuestion(owner, credentials, prepared.questionId!)).toMatchObject({
      kind: "dispatched",
      response: { outcome: { kind: "success", data: { appId: "app-demo", releaseId, commit: commitFrozen } } },
    });
    expect(mocks.publishBuilderSource).toHaveBeenCalledWith(
      owner, { ...credentials, executionKind: "preview" }, "app-demo", { name: "Preview app", icon: "box", commit: commitFrozen },
    );
  });

  it("refuses agent callback HTTP requests to question and intent dispatch routes while allowing human confirmation", async () => {
    currentRun.channel!.authority.executionKind = "preview";
    mocks.confirmBeforeExecute = false;
    const prepared = await operationsModule.prepareHumanPanelOperation(
      owner, credentials, publishRequest("app-demo", { name: "Preview app", icon: "box" }, "tc-http-confirm"),
    );
    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      Object.assign(req, { userId: owner.userId, domainId: owner.domainId, token: credentials.token, apiKey: "", locale: credentials.locale });
      next();
    });
    app.use("/api", panelOperationsRouter);
    let server: Server | undefined;
    try {
      await new Promise<void>((resolve) => { server = app.listen(0, "127.0.0.1", resolve); });
      const base = `http://127.0.0.1:${(server!.address() as AddressInfo).port}/api`;
      const post = (path: string, extraHeaders: Record<string, string> = {}) => fetch(`${base}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...extraHeaders },
        body: JSON.stringify({}),
      });

      const agentQuestion = await post(`/panel-operations/questions/${prepared.questionId}/dispatch`, {
        [AGENT_EXECUTION_HEADER]: runId,
      });
      expect(agentQuestion.status).toBe(403);
      expect(await agentQuestion.json()).toMatchObject({ error: { code: "FORBIDDEN" } });

      const agentIntent = await post(`/panel-operations/intents/${prepared.intentId}/dispatch`, {
        [AGENT_EXECUTION_HEADER]: runId,
      });
      expect(agentIntent.status).toBe(403);
      expect(await agentIntent.json()).toMatchObject({ error: { code: "FORBIDDEN" } });
      expect(mocks.publishBuilderSource).not.toHaveBeenCalled();

      mocks.getBuilderProjectStatus.mockResolvedValue({ materialized: true, headCommit: commitLater });
      const humanQuestion = await post(`/panel-operations/questions/${prepared.questionId}/dispatch`);
      expect(humanQuestion.status).toBe(200);
      expect(await humanQuestion.json()).toMatchObject({
        kind: "dispatched",
        response: { outcome: { kind: "success", data: { appId: "app-demo", releaseId, commit: commitFrozen } } },
      });
      expect(mocks.publishBuilderSource).toHaveBeenCalledWith(
        owner, expect.objectContaining({ ...credentials, executionKind: "preview" }), "app-demo", { name: "Preview app", icon: "box", commit: commitFrozen },
      );
    } finally {
      server?.closeAllConnections();
      if (server) await new Promise<void>((resolve) => server!.close(() => resolve()));
    }
  });

  it("refuses a preview agent callback attempting to publish via a forged human panel intent", async () => {
    const liveProject = await vi.importActual<typeof import("../../app-builder/project-service")>("../../app-builder/project-service");
    mocks.publishBuilderSource.mockImplementationOnce(liveProject.publishApplicationBuilderSource);
    const previewAgentCaller = {
      ...credentials,
      executionKind: "preview" as const,
      headers: { [AGENT_EXECUTION_HEADER]: runId },
    };
    const prepared = await operationsModule.prepareHumanPanelOperation(owner, previewAgentCaller, {
      applicationId: "app-builder",
      useId: use.id,
      operationId: "publishForm.save",
      call: { target: { kind: "draft" }, input: { values: { appId: "app-demo", icon: "box" } } },
    });
    expect(await operationsModule.dispatchHumanPanelOperation(owner, previewAgentCaller, prepared.intentId)).toMatchObject({
      kind: "dispatched",
      outcome: { kind: "refusal", code: PREVIEW_WRITE_FORBIDDEN },
    });
  });

  it("still refuses preview runs without a direct user session with PREVIEW_WRITE_FORBIDDEN", async () => {
    currentRun.channel!.authority.executionKind = "preview";
    currentRun.channel!.requestedBy = {
      session: { providerId: "workbench", sessionId: "22222222-2222-4222-8222-222222222222" },
      runId: "33333333-3333-4333-8333-333333333333",
    };
    await expect(
      operationsModule.prepareHumanPanelOperation(
        owner, credentials, publishRequest("app-demo", { name: "Preview app", icon: "box" }, "tc-delegated-preview"),
      ),
    ).rejects.toMatchObject({ status: 422, code: PREVIEW_WRITE_FORBIDDEN });
    expect(mocks.publishBuilderSource).not.toHaveBeenCalled();
  });

  it.each([
    [APPLICATION_RESTORE_SOURCE_COMMIT, { commit: commitFrozen }, true],
    [APPLICATION_SYNC_BUILDER_SOURCE, {}, false],
  ] as const)("passes the confirmed file list through the %s intent only at dispatch", async (id, input, restore) => {
    const files = ["notes/confirmed.md"];
    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-demo" };
    const operation = { operation: { kind: "PlatformOperation", id }, target: { input: "app" } };
    const appPort = { kind: "object", objectType: APPLICATION };
    mocks.panel.mockResolvedValue({
      id: "P-app-builder",
      manifest: {
        state: { app: { type: appPort } },
        members: { publishForm: { target: { projectionId: "proj-publish-form" }, inputs: { app: { state: "app" } } } },
      },
    });
    mocks.projection.mockResolvedValue({
      id: "proj-publish-form", name: "Source", componentId: "ObjectForm",
      binding: { kind: "PlatformObjectType", id: APPLICATION },
      inputs: { app: appPort },
      operations: { rewrite: operation },
    });
    mocks.getBuilderProjectStatus.mockResolvedValue({ name: "Example", materialized: true, headCommit: commitLater });
    mocks.listUncommitted.mockResolvedValue(files);
    const write = restore ? mocks.restoreBuilderSource : mocks.syncBuilderSource;
    const prepared = await operationsModule.prepareHumanPanelOperation(owner, credentials, {
      applicationId: "app-builder", useId: use.id, operationId: "publishForm.rewrite", call: { target, input },
    });
    expect(prepared.confirmation).toMatchObject({ kind: "impact", impact: { summary: expect.stringContaining(files[0]) } });
    expect(prepared.confirmation).not.toHaveProperty("impact.basis");
    expect(intents.get(prepared.intentId)).toMatchObject({ basis: { discard: files } });
    expect(write).not.toHaveBeenCalled();

    mocks.listUncommitted.mockResolvedValue([...files, "notes/late.md"]);
    write.mockRejectedValueOnce(new HttpError(409, "The working directory changed", "UNCOMMITTED_CHANGED"));
    expect(await operationsModule.dispatchHumanPanelOperation(owner, credentials, prepared.intentId)).toMatchObject({
      kind: "dispatched", outcome: { kind: "refusal", code: "UNCOMMITTED_CHANGED" },
    });
    expect(write).toHaveBeenCalledWith(owner, credentials, "app-demo", ...(restore ? [commitFrozen] : []), files);
  });

  it("settles with exact display-only notice and no execution or agent wakeup when page values changed", async () => {
    const pending = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-demo", { icon: "box" }, "tc-values-changed"),
      "Alice",
    );
    mocks.request.mockClear();

    const result = await (operationsModule.cancelPendingAgentPageQuestion as unknown as (
      o: typeof owner,
      c: typeof credentials,
      qId: string,
      reason: { code: string; message: string },
    ) => Promise<unknown>)(owner, credentials, pending.questionId!, {
      code: "PAGE_VALUES_CHANGED",
      message: "Page values changed",
    });

    expect(result).toEqual({
      kind: "settled-notice",
      stale: true,
      status: "changed",
      intentId: pending.intentId,
      code: "PAGE_VALUES_CHANGED",
      message: "页面上的值已改过，请在页面上提交，或者让智能体按新值重新发起",
    });
    expect(mocks.publishBuilderSource).not.toHaveBeenCalled();
    expect(mocks.request).toHaveBeenCalledTimes(1);
    expect(mocks.request).toHaveBeenCalledWith(
      `/v1/channel/sessions/${root.sessionId}/notices`,
      "POST",
      {
        content: "页面上的值已改过，请在页面上提交，或者让智能体按新值重新发起",
        replyTo: pending.questionId,
      },
      expect.any(String),
    );
  });

  it("records localized cancellation message when user declines and surfaces it on late replies", async () => {
    const pending = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-demo", { icon: "box" }, "tc-user-declined"),
      "Alice",
    );
    mocks.request.mockClear();

    const cancelled = await (operationsModule.cancelPendingAgentPageQuestion as unknown as (
      o: typeof owner,
      c: typeof credentials,
      qId: string,
      reason: { code: string; message: string },
    ) => Promise<unknown>)(owner, credentials, pending.questionId!, {
      code: "USER_CANCELLED",
      message: "User declined confirmation.",
    });

    expect(cancelled).toEqual({
      kind: "cancelled",
      stale: true,
      status: "cancelled",
      intentId: pending.intentId,
      code: "USER_CANCELLED",
      message: "已取消",
    });
    // Declining through chat lets the user's own answer close the question without posting a duplicate notice.
    expect(mocks.request).not.toHaveBeenCalled();

    const lateDispatch = await (operationsModule as unknown as {
      dispatchPendingAgentPageQuestion: (o: typeof owner, c: typeof credentials, qId: string) => Promise<unknown>;
    }).dispatchPendingAgentPageQuestion(owner, credentials, pending.questionId!);
    expect(lateDispatch).toEqual({
      kind: "already-settled",
      status: "cancelled",
      intentId: pending.intentId,
      code: "USER_CANCELLED",
      message: "已取消",
    });
  });

  it("maps INVALID_REPLY in assistantService.send to a clear 409 Chinese notice when the question was already settled", async () => {
    const pending = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-demo", { icon: "box" }, "tc-send-late"),
      "Alice",
    );
    // Settle via drawer publish.
    const humanPrepared = await operationsModule.prepareHumanPanelOperation(
      owner,
      credentials,
      publishRequest("app-demo", { icon: "box" }),
      "Alice",
    );
    await operationsModule.dispatchHumanPanelOperation(owner, credentials, humanPrepared.intentId);

    const { assistantService } = await import("../../assistant/service");
    vi.spyOn(assistantService, "admitAgent").mockResolvedValue({
      agent: { kind: "general", class_names: [] },
    } as never);
    mocks.request.mockImplementation(async (path: string) => {
      if (path.endsWith("/runs")) {
        throw new HttpError(400, "Question already has a human answer", "INVALID_REPLY");
      }
      return {};
    });

    await expect(
      assistantService.send(
        root.sessionId,
        uuid(99),
        { message: "执行这项操作", replyTo: pending.questionId!, selectedOption: 1 },
        owner,
        credentials,
        "human",
      ),
    ).rejects.toMatchObject({
      status: 409,
      code: "CONFIRMATION_ALREADY_SETTLED",
      message: "这次发布已经在抽屉里完成",
      details: expect.objectContaining({ status: "executed", code: "COMPLETED_IN_DRAWER" }),
    });

    const refusedQuestion = await operationsModule.prepareHumanPanelOperation(
      owner, credentials, publishRequest("app-demo", { icon: "box" }, "tc-send-refused"), "Alice",
    );
    mocks.publishBuilderSource.mockRejectedValueOnce(new HttpError(403, "Application edit permission required", "PRODUCT_FORBIDDEN"));
    expect(await operationsModule.dispatchHumanPanelOperation(owner, credentials, refusedQuestion.intentId))
      .toMatchObject({kind: "dispatched", outcome: {kind: "refusal", code: "PRODUCT_FORBIDDEN"}});
    await expect(assistantService.send(root.sessionId, uuid(100),
      {message: "执行这项操作", replyTo: refusedQuestion.questionId!, selectedOption: 1}, owner, credentials, "human"))
      .rejects.toMatchObject({status: 409, code: "CONFIRMATION_ALREADY_SETTLED",
        details: expect.objectContaining({status: "refused", code: "PRODUCT_FORBIDDEN"})});

    const unknownQuestion = await operationsModule.prepareHumanPanelOperation(
      owner, credentials, publishRequest("app-demo", { icon: "box" }, "tc-send-unknown"), "Alice",
    );
    mocks.publishBuilderSource.mockRejectedValueOnce(new Error("socket closed after owner accepted"));
    expect(await operationsModule.dispatchHumanPanelOperation(owner, credentials, unknownQuestion.intentId))
      .toMatchObject({kind: "dispatched", outcome: {kind: "unknown"}});
    await expect(assistantService.send(root.sessionId, uuid(101),
      {message: "执行这项操作", replyTo: unknownQuestion.questionId!, selectedOption: 1}, owner, credentials, "human"))
      .rejects.toMatchObject({status: 409, code: "CONFIRMATION_ALREADY_SETTLED",
        details: expect.objectContaining({status: "unknown", code: "ACTION_OUTCOME_UNKNOWN"})});
  });
});
