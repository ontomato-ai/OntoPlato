import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PanelOperationIntent, PanelOperationOutcome } from "@ontomato/contracts/panel-agent";
import {
  APPROVE_KNOWLEDGE, BUSINESS_KNOWLEDGE, DELETE_KNOWLEDGE,
} from "@ontomato/contracts/panel-client-requests";
import type { PanelOperationHost } from "../../product-panels/server-operations";
import { registeredPanelOperation } from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";

const dispatchState = vi.hoisted(() => ({
  intents: new Map<string, PanelOperationIntent>(),
  invalidatedTargets: [] as unknown[],
}));

// Availability facts are the owner's approval statuses, read as the person without a placement.
const javaReads = vi.hoisted(() => ({ statuses: {} as Record<string, number>, sources: [] as unknown[] }));
vi.mock("../../product-panels/java-panel-reads", async original => ({
  ...await original<typeof import("../../product-panels/java-panel-reads")>(),
  readViaJava: async (viewer: { userId: string; domainId: string }, reads: { source: unknown; call: { parameters: { inspections: { ids: string[] }[] } } }[]) => {
    javaReads.sources.push(...reads.map(read => read.source));
    return { viewer, results: reads.map(read => ({
      status: "ready", payload: { [APPROVE_KNOWLEDGE]: read.call.parameters.inspections[0].ids.map(id =>
        javaReads.statuses[id] === undefined ? missingReason : javaReads.statuses[id] === 1 ? approvedReason : null) },
    })) };
  },
}));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://owner.test" } } }));
vi.mock("../../../config/environment", () => ({ environment: { agentRuntime: () => ({ callbackUrl: "http://workbench.test" }) } }));
vi.mock("../../assistant/skills", () => ({
  readAssistantSkillView: vi.fn(),

  loadedSkillVersion: vi.fn(),
}));
vi.mock("../../product-panels/application-use", () => ({
  requirePanelUseEntry: async () => ({
    applicationId: "ontology",
    use: {
      id: "use-bk",
      names: { en: "use-bk" },
      panelId: "panel-bk",
      pageKey: "business-knowledge",
      path: "/ontology/knowledge",
      inputs: {},
    },
    framePanelId: undefined,
  }),
}));
vi.mock("../../product-panels/current", () => {
  const checkedPort = { kind: "list" as const, items: { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE } };
  const panel = {
    id: "panel-bk",
    manifest: {
      state: {
        selected: { type: { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE } },
        checked: { type: checkedPort },
      },
      members: {
        approve: { target: { projectionId: "proj-approve" }, inputs: { knowledge: { state: "selected" } } },
        approveAll: { target: { projectionId: "proj-approve-all" }, inputs: { knowledge: { state: "checked" } } },
        form: { target: { projectionId: "proj-form" }, inputs: { knowledge: { state: "selected" } } },
      },
    },
  };
  const projections = {
    "proj-approve": {
      id: "proj-approve",
      name: "Approve",
      componentId: "@ontomato/sdk:OperationButton",
      binding: { kind: "PlatformOperation" as const, id: APPROVE_KNOWLEDGE },
      inputs: { knowledge: { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE } },
      data: {},
      operations: {
        approve: { operation: { kind: "PlatformOperation" as const, id: APPROVE_KNOWLEDGE }, target: { input: "knowledge" } },
      },
    },
    "proj-approve-all": {
      id: "proj-approve-all",
      name: "Approve",
      componentId: "@ontomato/sdk:OperationButton",
      binding: { kind: "PlatformOperation" as const, id: APPROVE_KNOWLEDGE },
      inputs: { knowledge: checkedPort },
      data: {},
      operations: {
        approve: { operation: { kind: "PlatformOperation" as const, id: APPROVE_KNOWLEDGE }, target: { input: "knowledge" } },
      },
    },
    "proj-form": {
      id: "proj-form",
      name: "Business knowledge form",
      componentId: "@ontomato/sdk:ObjectForm",
      binding: { kind: "PlatformObjectType" as const, id: BUSINESS_KNOWLEDGE },
      inputs: { knowledge: { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE } },
      data: {},
      operations: { save: { operation: { kind: "PlatformOperation" as const, id: `${BUSINESS_KNOWLEDGE}.save` }, target: { input: "knowledge" } } },
    },
  };
  return {
    readCurrentPanelRecord: async () => panel,
    requireDirectPanelMember: async (_owner: unknown, _credentials: unknown, _panel: unknown, slot: "approve" | "approveAll" | "form") => {
      const member = panel.manifest.members[slot];
      return { member, projection: projections[member.target.projectionId as keyof typeof projections] };
    },
  };
});
vi.mock("../../product-panels/operation-store", () => ({
  panelOperationStore: {
    async get(_owner: unknown, id: string) {
      const intent = dispatchState.intents.get(id);
      if (!intent) throw new Error(`Unknown intent ${id}`);
      return { kind: "current" as const, intent: structuredClone(intent) };
    },
    async insert(_owner: unknown, intent: PanelOperationIntent) {
      dispatchState.intents.set(intent.intentId, structuredClone(intent));
      return { kind: "current" as const, intent: structuredClone(intent) };
    },
    async claim(_owner: unknown, intent: PanelOperationIntent) {
      const existing = dispatchState.intents.get(intent.intentId);
      if (!existing || existing.dispatched || existing.invalidated) return false;
      dispatchState.intents.set(intent.intentId, structuredClone({ ...intent, dispatched: true }));
      return true;
    },
    async outcome(_owner: unknown, id: string, outcome: PanelOperationOutcome) {
      const existing = dispatchState.intents.get(id);
      if (existing) existing.outcome = structuredClone(outcome);
    },
    async invalidatePendingObjectWrites(_owner: unknown, _excludeId: string, objects: readonly unknown[]) {
      dispatchState.invalidatedTargets.push(...objects);
    },
  },
}));

import { dispatchHumanPanelOperation, prepareHumanPanelOperation } from "../../product-panels/operations";

const approvedReason = "This business knowledge entry is already approved.";
const missingReason = "Business knowledge does not exist or has been deleted.";
const ownerPath = "/internal/panel/business-knowledge";
const editPath = "/admin/editBussinessKnowledge";
const deletePath = "/admin/delBussinessKnowledge";
const saveId = `${BUSINESS_KNOWLEDGE}.save`;

const actor = { owner: { domainId: "domain", userId: "user" }, credentials: { token: "token", locale: "en" } };

function hostWith(answer: (path: string, init: NonNullable<Parameters<typeof fetch>[1]>) => Response) {
  const sent: { path: string; init: NonNullable<Parameters<typeof fetch>[1]> }[] = [];
  const host: PanelOperationHost = {
    initiator: actor,
    executor: actor,
    async request(path, init) {
      sent.push({ path, init });
      return answer(path, init);
    },
    async requestWorkbench() {
      throw new Error("The business knowledge owner does not use the workbench request");
    },
  };
  return { host, sent };
}

const entry = {
  knowledgeID: "k-1", knowledgeTitle: "Order rule", knowledgeText: "Orders need a customer",
  knowledgeTags: ["Business"], status: 0, creatorType: 1,
};
const target = { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" };
const values = { knowledgeID: "", knowledgeTitle: "Order rule", knowledgeText: "Orders need a customer", knowledgeTags: ["Business"], status: 1 };
const selected = (primaryKey: string) => ({ ...target, primaryKey });
const callsFor = (...ids: string[]) => ids.map(id => ({ target: selected(id), input: {} }));
const successFor = (primaryKey: string) => ({
  kind: "success", data: {}, affected: { objects: [{ objectType: BUSINESS_KNOWLEDGE, primaryKey }], objectTypes: [BUSINESS_KNOWLEDGE] },
});

function batchAction(id: string) {
  const operation = registeredPanelOperation(id)?.handler;
  if (operation?.kind !== "action" || operation.effect !== "write" || !operation.batch) throw new Error("Expected a batch action");
  return operation;
}

describe("business knowledge owner declarations", () => {
  it("sends the original form target and submitted field pointers, and maps create and update receipts", async () => {
    const operation = registeredPanelOperation(saveId)?.handler;
    if (operation?.kind !== "form.save") throw new Error("Expected a form save");
    expect(operation.binding).toEqual({ kind: "PlatformObjectType", id: BUSINESS_KNOWLEDGE });
    expect(operation.targetSchema.safeParse({ ...target, objectType: "platform:FeedbackRecord" }).success).toBe(false);
    const draft = { kind: "draft" as const };
    const { host, sent } = hostWith((path, init) => {
      expect(path.endsWith(ownerPath + "/save")).toBe(true);
      const { target: writeTarget } = JSON.parse(String(init.body));
      return Response.json({ success: true, data: writeTarget.kind === "draft" ? { id: "k-new" } : {} });
    });

    expect(await operation.execute(host, draft, { values }, "create")).toMatchObject({
      ...successFor("k-new"), data: { id: "k-new" }, created: { objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-new" },
    });
    const input = { values, submittedFields: ["/knowledgeText", "/knowledgeTags/0"] };
    expect(await operation.execute(host, target, input, "update")).toEqual(successFor("k-1"));
    expect(sent.map(item => JSON.parse(String(item.init.body)))).toEqual([{ target: draft, input: { values } }, { target, input }]);

    const refused = hostWith(() => Response.json({ success: false, code: "KNOWLEDGE_SAVE_REFUSED", message: "Content is required" }));
    expect(await operation.execute(refused.host, target, { values }, "refused")).toEqual({
      kind: "refusal", code: "KNOWLEDGE_SAVE_REFUSED", message: "Content is required",
    });
    const mismatch = hostWith(() => Response.json({ success: false, code: "TARGET_ID_MISMATCH", message: "The values name another entry" }, { status: 400 }));
    await expect(operation.execute(mismatch.host, target, { values }, "mismatch")).rejects.toMatchObject({
      status: 400, code: "TARGET_ID_MISMATCH", message: "The values name another entry",
    });
  });

  it("reads availability for the selected ids in one owner call", async () => {
    const { refusals, reads } = await refusalsOf(batchAction(APPROVE_KNOWLEDGE), [target, selected("k-2"), selected("missing")],
      () => ready({ [APPROVE_KNOWLEDGE]: [null, approvedReason, missingReason] }));
    expect(reads).toEqual([{ call: { type: BUSINESS_KNOWLEDGE, name: "approvalRefusals", parameters: {
      inspections: [{ name: APPROVE_KNOWLEDGE, operation: APPROVE_KNOWLEDGE, ids: ["k-1", "k-2", "missing"] }],
    } } }]);
    expect(refusals).toEqual([undefined, { reason: approvedReason }, { reason: missingReason }]);
  });

  it("prepares approval once and preserves results when an individual write refuses or has no answer", async () => {
    const operation = batchAction(APPROVE_KNOWLEDGE);
    const calls = callsFor("k-1", "k-2", "k-3", "k-4");
    const approvedBody = { ...entry, status: 1, submission: { sessionId: "session", runId: "run", quote: "Evidence", extension: 2 } };
    const { host, sent } = hostWith((path, init) => {
      if (path.endsWith(ownerPath + "/prepare-approval")) return Response.json({ success: true, data: [
        { body: approvedBody }, { refusal: { code: "KNOWLEDGE_APPROVE_REFUSED", message: approvedReason } },
        { body: { ...approvedBody, knowledgeID: "k-3" } }, { body: { ...approvedBody, knowledgeID: "k-4" } },
      ] });
      expect(path.endsWith(editPath)).toBe(true);
      const { knowledgeID } = JSON.parse(String(init.body));
      if (knowledgeID === "k-3") return Response.json({ success: false, message: "The owner refused k-3" });
      if (knowledgeID === "k-4") return Response.json({ message: "Owner unavailable" }, { status: 503 });
      return Response.json({ success: true });
    });

    expect(await operation.executeBatch(host, calls, "batch")).toEqual({
      kind: "batch",
      items: [
        successFor("k-1"),
        { kind: "refusal", code: "KNOWLEDGE_APPROVE_REFUSED", message: approvedReason },
        { kind: "refusal", code: "KNOWLEDGE_APPROVE_REFUSED", message: "The owner refused k-3" },
        { kind: "unknown", message: `Owner request failed: ${editPath}` },
      ].map((outcome, index) => ({
        target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: calls[index].target.primaryKey }, outcome,
      })),
    });
    expect(sent.map(({ init }) => JSON.parse(String(init.body)))).toEqual([
      { calls }, approvedBody, { ...approvedBody, knowledgeID: "k-3" }, { ...approvedBody, knowledgeID: "k-4" },
    ]);
  });

  it.each([
    [{ success: false, message: "This domain has no knowledge" }, { status: 404, message: "This domain has no knowledge", code: "KNOWLEDGE_UNAVAILABLE" }],
    [{ success: true, data: [{ body: entry }] }, { name: "ZodError" }],
    [{ success: true, data: [{ body: entry }, { refusal: "wrong shape" }] }, { name: "ZodError" }],
  ])("stops the whole batch before writing after a failed or incomplete preparation", async (reply, error) => {
    const { host, sent } = hostWith(() => Response.json(reply));
    await expect(batchAction(APPROVE_KNOWLEDGE).executeBatch(host, callsFor("k-1", "k-2"), "batch")).rejects.toMatchObject(error);
    expect(sent.map(item => item.path)).toEqual([`/api/data-query${ownerPath}/prepare-approval`]);
  });

  it("reads a target label and confirms deletion with the owner's complete impact", async () => {
    const operation = batchAction(DELETE_KNOWLEDGE);
    const calls = callsFor("k-1", "k-2");
    const impact = {
      summary: "This deletes the selected business knowledge (2 in total).",
      objects: [
        { target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" }, label: "Order rule" },
        { target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-2" }, label: "Return rule" },
      ],
      total: 2,
    };
    const { host, sent } = hostWith(path => Response.json({ success: true,
      data: path.endsWith("/record") ? { label: "Order rule" } : impact,
    }));
    expect(await operation.targetLabel(host, target)).toBe("Order rule");
    expect(await operation.inspectImpact?.inspect(host, calls)).toEqual(impact);
    expect(sent.map(({ init }) => JSON.parse(String(init.body)))).toEqual([{ id: "k-1" }, { calls }]);

    const missing = hostWith(() => Response.json({ success: false, message: "Business knowledge k-1 is not in this domain" }));
    await expect(operation.targetLabel(missing.host, target)).rejects.toMatchObject({ status: 404, code: "KNOWLEDGE_UNAVAILABLE" });
    await expect(operation.inspectImpact?.inspect(missing.host, [calls[0]])).rejects.toMatchObject({ status: 404, code: "KNOWLEDGE_UNAVAILABLE" });
  });

  it("keeps the empty title of a saved entry when naming a selected target", async () => {
    const { host } = hostWith(() => Response.json({ success: true, data: { label: "" } }));
    expect(await batchAction(APPROVE_KNOWLEDGE).targetLabel(host, target)).toBe("");
    expect(await batchAction(DELETE_KNOWLEDGE).targetLabel(host, target)).toBe("");
  });

  it.each([
    { status: 403, body: { error: { message: "Knowledge read denied" } }, message: "Knowledge read denied" },
    { status: 503, body: { message: "Knowledge owner unavailable" }, message: "Knowledge owner unavailable" },
  ])("keeps status $status and its message at the registered knowledge read boundaries", async ({ status, body, message }) => {
    const { host, sent } = hostWith(() => Response.json(body, { status }));
    const refused = { status, message, code: "KNOWLEDGE_UNAVAILABLE" };
    const calls = callsFor("k-1", "k-2");
    await expect(batchAction(APPROVE_KNOWLEDGE).targetLabel(host, target)).rejects.toMatchObject(refused);
    await expect(batchAction(APPROVE_KNOWLEDGE).executeBatch(host, calls, "batch")).rejects.toMatchObject(refused);
    await expect(batchAction(DELETE_KNOWLEDGE).inspectImpact?.inspect(host, calls)).rejects.toMatchObject(refused);
    expect(sent.map(({ path }) => path)).toEqual([
      `/api/data-query${ownerPath}/record`,
      `/api/data-query${ownerPath}/prepare-approval`,
      `/api/data-query${ownerPath}/inspect-delete`,
    ]);
  });

  it("sends the original delete requests, retaining each refusal and transport failure", async () => {
    const { host, sent } = hostWith((path, init) => {
      expect(path.endsWith(deletePath)).toBe(true);
      const { knowledgeID } = JSON.parse(String(init.body));
      if (knowledgeID === "k-2") return Response.json({ success: false, message: "The owner refused k-2" });
      if (knowledgeID === "k-3") return Response.json({}, { status: 503 });
      return Response.json({ success: true });
    });
    const calls = callsFor("k-1", "k-2", "k-3");
    const first = successFor("k-1");
    expect(await batchAction(DELETE_KNOWLEDGE).executeBatch(host, calls, "batch")).toEqual({
      kind: "batch",
      items: [
        { ...first, affected: { ...first.affected, removed: first.affected.objects } },
        { kind: "refusal", code: "KNOWLEDGE_DELETE_REFUSED", message: "The owner refused k-2" },
        { kind: "unknown", message: `Owner request failed: ${deletePath}` },
      ].map((outcome, index) => ({
        target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: calls[index].target.primaryKey }, outcome,
      })),
    });
    expect(sent.map(({ init }) => JSON.parse(String(init.body)))).toEqual(calls.map(call => ({ knowledgeID: call.target.primaryKey })));
  });
});

describe("business knowledge through panel dispatch", () => {
  beforeEach(() => {
    dispatchState.intents.clear();
    dispatchState.invalidatedTargets.length = 0;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function stubOwnerFetch(entries: Record<string, typeof entry>) {
    javaReads.statuses = Object.fromEntries(Object.entries(entries).map(([id, { status }]) => [id, status]));
    javaReads.sources.length = 0;
    const sent: { url: string; body: Record<string, unknown> }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string | URL, init?: Parameters<typeof fetch>[1]) => {
      const targetUrl = String(url);
      const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : {};
      sent.push({ url: targetUrl, body });
      if (targetUrl.endsWith(ownerPath + "/record")) {
        return Response.json({ success: true, data: { label: entries[String(body.id)].knowledgeTitle } });
      }
      if (targetUrl.endsWith(ownerPath + "/prepare-approval")) {
        const calls = body.calls as ReturnType<typeof callsFor>;
        return Response.json({ success: true, data: calls.map(({ target }) => {
          const entry = entries[target.primaryKey];
          return entry.status === 1
            ? { refusal: { code: "KNOWLEDGE_APPROVE_REFUSED", message: approvedReason } }
            : { body: { ...entry, status: 1 } };
        }) });
      }
      if (targetUrl.endsWith("/admin/editBussinessKnowledge")) {
        return Response.json({ success: true });
      }
      throw new Error(`Unexpected fetch URL: ${targetUrl}`);
    }));
    return sent;
  }

  it("keeps the owner target mismatch message on the intent's unknown receipt", async () => {
    const send = vi.fn(async () => Response.json({
      success: false, code: "TARGET_ID_MISMATCH", message: "The values name another entry",
    }, { status: 400 }));
    vi.stubGlobal("fetch", send);
    const prepared = await prepareHumanPanelOperation(actor.owner, actor.credentials, {
      applicationId: "ontology", useId: "use-bk", operationId: "form.save",
      call: { target, input: { values: { knowledgeID: "k-other" } } },
    });
    expect(await dispatchHumanPanelOperation(actor.owner, actor.credentials, prepared.intentId)).toEqual({
      kind: "dispatched", intentId: prepared.intentId,
      outcome: { kind: "unknown", message: "The values name another entry" },
    });
    expect(send).toHaveBeenCalledTimes(1);
    expect(dispatchState.invalidatedTargets).toHaveLength(0);
  });

  it("skips already-approved entries in a mixed batch and only edits pending entries", async () => {
    const pending = { ...entry, knowledgeID: "k-1", knowledgeTitle: "", status: 0 };
    const approved = { ...entry, knowledgeID: "k-2", knowledgeTitle: "Approved rule", status: 1 };
    const sent = stubOwnerFetch({ "k-1": pending, "k-2": approved });

    const calls = [
      { target: { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-2" }, input: {} },
      { target: { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" }, input: {} },
    ] as const;

    const prepared = await prepareHumanPanelOperation(actor.owner, actor.credentials, {
      applicationId: "ontology",
      useId: "use-bk",
      operationId: "approveAll.approve",
      calls: [...calls],
    });
    expect(prepared.confirmation).toMatchObject({
      kind: "batch",
      targets: { total: 1, objects: [{ label: pending.knowledgeTitle }] },
      skippedSummary: expect.stringMatching(/\b1\b.*will be skipped/i),
    });
    expect(JSON.stringify(prepared.confirmation)).not.toContain(approved.knowledgeTitle);
    const dispatched = await dispatchHumanPanelOperation(actor.owner, actor.credentials, prepared.intentId);

    expect(dispatched).toEqual({
      kind: "dispatched",
      intentId: prepared.intentId,
      outcome: {
        kind: "batch",
        items: [
          {
            target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-2" },
            outcome: { kind: "skipped", reason: approvedReason },
          },
          {
            target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" },
            outcome: {
              kind: "success",
              data: {},
              affected: {
                objects: [{ objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" }],
                objectTypes: [BUSINESS_KNOWLEDGE],
              },
            },
          },
        ],
        affected: {
          objects: [{ objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" }],
          objectTypes: [BUSINESS_KNOWLEDGE],
        },
      },
    });

    expect(new Set(javaReads.sources.map(source => JSON.stringify(source)))).toEqual(new Set([JSON.stringify({ kind: "direct" })]));
    const edits = sent.filter(item => item.url.endsWith("/admin/editBussinessKnowledge"));
    expect(edits).toHaveLength(1);
    expect(edits[0]?.body).toEqual({ ...pending, status: 1 });
  });

  it("returns all skipped without calling editBussinessKnowledge when every entry is already approved", async () => {
    const approvedA = { ...entry, knowledgeID: "k-1", knowledgeTitle: "Approved A", status: 1 };
    const approvedB = { ...entry, knowledgeID: "k-2", knowledgeTitle: "Approved B", status: 1 };
    const sent = stubOwnerFetch({ "k-1": approvedA, "k-2": approvedB });

    const prepared = await prepareHumanPanelOperation(actor.owner, actor.credentials, {
      applicationId: "ontology",
      useId: "use-bk",
      operationId: "approveAll.approve",
      calls: [
        { target: { kind: "object", objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" }, input: {} },
        { target: { kind: "object", objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-2" }, input: {} },
      ],
    });
    expect(prepared.confirmation).toMatchObject({
      kind: "batch",
      targets: { total: 0, objects: [] },
      skippedSummary: expect.stringMatching(/\b2\b.*will be skipped/i),
    });
    expect(prepared.confirmation).not.toHaveProperty("impact");
    const dispatched = await dispatchHumanPanelOperation(actor.owner, actor.credentials, prepared.intentId);

    expect(dispatched).toEqual({
      kind: "dispatched",
      intentId: prepared.intentId,
      outcome: {
        kind: "batch",
        items: [
          {
            target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" },
            outcome: { kind: "skipped", reason: approvedReason },
          },
          {
            target: { objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-2" },
            outcome: { kind: "skipped", reason: approvedReason },
          },
        ],
      },
    });
    expect(sent.filter(item => item.url.endsWith("/admin/editBussinessKnowledge"))).toHaveLength(0);
    expect(dispatchState.invalidatedTargets).toHaveLength(0);
  });

  it("refuses a direct single approve dispatch when the entry is already approved", async () => {
    const approved = { ...entry, knowledgeID: "k-1", knowledgeTitle: "Approved A", status: 1 };
    const sent = stubOwnerFetch({ "k-1": approved });

    const prepared = await prepareHumanPanelOperation(actor.owner, actor.credentials, {
      applicationId: "ontology",
      useId: "use-bk",
      operationId: "approve.approve",
      call: { target: { kind: "object", objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-1" }, input: {} },
    });
    const dispatched = await dispatchHumanPanelOperation(actor.owner, actor.credentials, prepared.intentId);

    expect(dispatched).toEqual({
      kind: "dispatched",
      intentId: prepared.intentId,
      outcome: {
        kind: "refusal",
        code: "KNOWLEDGE_APPROVE_REFUSED",
        message: approvedReason,
      },
    });
    expect(sent.filter(item => item.url.endsWith("/admin/editBussinessKnowledge"))).toHaveLength(0);
  });
});
