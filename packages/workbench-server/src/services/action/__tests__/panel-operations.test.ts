import { describe, expect, it, vi } from "vitest";
import { ACTION, CHECK_ACTION_SANDBOX_PERMISSION, DELETE_ACTION, FUNCTION, RE_EXPLAIN_ACTION, SET_ACTION_STATUS, TRIAL_ACTION } from "@ontomato/contracts/panel-client-requests";
import { CHECK_DATA_ADAPTER_SANDBOX_PERMISSION, DATA_ADAPTER_CONFIG } from "@ontomato/contracts/platform-object-types";
import { supportedLocales } from "../../../i18n";
import { ownerOperationCatalog } from "../../product-panels/owner-operation-catalog";
import { describeServerOperation, operationDeclaration, panelServerOperation, panelServerOperationLabel, type PanelBatchCalls, type PanelOperationHost, type PanelOperationTarget } from "../../product-panels/server-operations";
import { inputSchemaOf, ready, readerContext, refusalsOf } from "../../product-panels/__tests__/availability-fixture";
import { reExplainPollOptions } from "../../metric-function/re-explain-job";

vi.mock("../../assistant/skills", () => ({}));

/*
 * The action server operations: the form save and what it changes, the owner's explicit refusals kept apart from
 * failures, the delete label read and impact, and the batch publication-status change grouped by status and by the
 * answer each group received.
 */

const checkPermission = (() => {
  const handler = panelServerOperation(CHECK_ACTION_SANDBOX_PERMISSION);
  if (handler.effect !== "write" || handler.kind !== "action" || handler.targetInput !== undefined) throw new Error("Expected an untargeted write");
  return { ...handler, execute: (host: PanelOperationHost) => handler.execute(host, null, {}, "intent") };
})();

const write = (id: string) => {
  const handler = panelServerOperation(id);
  if (handler.effect !== "write" || (handler.kind === "action" && handler.targetInput === undefined)) throw new Error("Expected a targeted write");
  return { ...handler, execute: (host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>) =>
    handler.execute(host, target, input, "intent") };
};

const action = (id: string) => {
  const handler = write(id);
  if (handler.kind !== "action" || handler.batch) throw new Error("Expected a single action");
  return handler;
};

const batchAction = (id: string) => {
  const handler = write(id);
  if (handler.kind !== "action" || !handler.batch) throw new Error("Expected a batch action");
  return { ...handler, executeBatch: (host: PanelOperationHost, calls: readonly PanelBatchCalls[number][]) =>
    handler.executeBatch(host, calls, "intent") };
};

function hostWith(answer: (path: string, init: NonNullable<Parameters<typeof fetch>[1]>) => Response) {
  const sent: { path: string; init: NonNullable<Parameters<typeof fetch>[1]> }[] = [];
  const actor = { owner: { domainId: "d", userId: "U" }, credentials: { token: "U-token", locale: "en" } };
  const host: PanelOperationHost = {
    initiator: actor,
    executor: actor,
    async request(path, init) {
      sent.push({ path, init });
      return answer(path, init);
    },
    async requestWorkbench() {
      throw new Error("The action owner does not use the workbench request");
    },
  };
  return { host, sent };
}

const actionTarget = { kind: "object" as const, objectType: ACTION, primaryKey: "a1" };
const secondAction = { kind: "object" as const, objectType: ACTION, primaryKey: "a2" };

describe("Action operation owner locales", () => {
  const english = Object.entries(ownerOperationCatalog.locales.en).filter(([key]) =>
    key.startsWith("panels.action.") || key.startsWith("panels.common.") || /^panels\.confirmation\.(delete|publish)ActionImpact$/.test(key));
  const placeholders = (message: string) => (message.match(/\{\w+\}/g) ?? []).sort();
  const errorCopy = /(?:Failed|Interrupted|Timeout|draftIdPresent|targetIdMismatch)$/;

  it.each(supportedLocales())("supplies Action operation copy and placeholders in %s", locale => {
    const messages = ownerOperationCatalog.locales[locale];
    expect(english.length).toBeGreaterThan(0);
    for (const [key, value] of english) {
      const translation = messages[key];
      expect(typeof translation, key).toBe("string");
      expect(translation.trim(), key).not.toBe("");
      expect(placeholders(translation), key).toEqual(placeholders(value));
      if (locale !== "en" && errorCopy.test(key)) expect(translation, key).not.toBe(value);
    }
    for (const operation of ownerOperationCatalog.operations) {
      if (operation.objectType === ACTION) {
        expect(panelServerOperationLabel(panelServerOperation(operation.id), locale)).toBe(messages[operation.labelKey]);
      }
    }
  });
});

describe("action panel server operations", () => {
  it("runs the same trial for textarea JSON and agent objects and preserves a failed trial receipt", async () => {
    const sample = { objDatas: [{ className: "Order", rows: [{ id: "order-1" }] }] };
    const parameters = { id: "order-1" };
    const receipt = {
      trialId: "84c443da-3f66-4a7c-ac39-0a0dce42ec1d", actionId: "a1", digest: "a".repeat(64),
      status: "FAILED", passed: false, result: null, error: "Order is closed",
      spendTime: 142, testedAt: "2026-11-25T13:00:00Z", trialStatus: "failed", trialStatusLabel: "Sandbox trial: failed",
    };
    const { host, sent } = hostWith(() => Response.json({ success: true, data: receipt }));
    const trial = action(TRIAL_ACTION);
    for (const input of [{ sample: JSON.stringify(sample), parameters: JSON.stringify(parameters) }, { sample, parameters }]) {
      await expect(trial.execute(host, actionTarget, trial.inputSchema.parse(input))).resolves.toEqual({
        kind: "success", data: receipt, affected: {
          objects: [{ objectType: ACTION, primaryKey: "a1" }], objectTypes: [ACTION],
        },
      });
    }
    for (const { path, init } of sent) {
      expect(path).toBe("/api/data-query/action/trial");
      expect(JSON.parse(String(init.body))).toEqual({ id: "a1", sample, parameters });
    }
  });

  it("refuses malformed trial JSON locally and preserves an explicit owner refusal", async () => {
    const { host, sent } = hostWith(() => Response.json({
      success: false, code: "ACTION_TRIAL_SANDBOX_UNAVAILABLE", message: "Sandbox unavailable",
    }));
    const trial = action(TRIAL_ACTION);
    for (const input of [{ sample: "{" }, { parameters: "[]" }]) {
      await expect(trial.execute(host, actionTarget, input)).resolves.toMatchObject({
        kind: "refusal", code: "ACTION_TRIAL_INVALID",
      });
    }
    expect(sent).toHaveLength(0);
    await expect(trial.execute(host, actionTarget, {})).resolves.toEqual({
      kind: "refusal", code: "ACTION_TRIAL_SANDBOX_UNAVAILABLE", message: "Sandbox unavailable",
    });
  });

  it("declares dynamic trial uploads from owner trialInput facts and submits multipart files to /action/trial", async () => {
    const trial = action(TRIAL_ACTION);
    expect(trial.inputForm?.readsForTarget?.(actionTarget)).toEqual([
      { call: { type: ACTION, name: "trialInputDescription", parameters: { primaryKey: "a1" } } },
    ]);
    const factWithFiles = ready({
      inputSchema: { type: "object", properties: {
        files: { type: "object", properties: { doc: { title: "doc", description: "Source PDF" }, table: { title: "table" } } },
      } },
      uploads: [{ input: "/files/doc", maxBytes: 10 * 1024 * 1024 }, { input: "/files/table", maxBytes: 10 * 1024 * 1024 }],
    });
    const schemaWithFiles = trial.inputForm!.schema([factWithFiles], readerContext);
    expect((schemaWithFiles.properties as Record<string, unknown>).files).toMatchObject({
      type: "object",
      properties: { doc: { title: "doc", description: "Source PDF" }, table: { title: "table" } },
    });
    expect(trial.inputForm!.uploads?.([factWithFiles])).toEqual([
      { input: "/files/doc", maxBytes: 10 * 1024 * 1024 },
      { input: "/files/table", maxBytes: 10 * 1024 * 1024 },
    ]);

    const factWithoutFiles = ready({ inputSchema: { type: "object", properties: {} } });
    expect((trial.inputForm!.schema([factWithoutFiles], readerContext).properties as Record<string, unknown>).files).toBeUndefined();
    expect(trial.inputForm!.uploads?.([factWithoutFiles])).toBeUndefined();

    const receipt = {
      trialId: "84c443da-3f66-4a7c-ac39-0a0dce42ec1d", actionId: "a1", digest: "b".repeat(64),
      status: "PASSED", passed: true, result: "{\"pages\":2}", error: null,
      spendTime: 85, testedAt: "2026-11-30T10:00:00Z", trialStatus: "passed", trialStatusLabel: "Sandbox trial: passed",
    };
    const { host, sent } = hostWith(() => Response.json({ success: true, data: receipt }));
    const bytes = Buffer.from("%PDF-trial");
    const rows = Buffer.from("id,status\na1,pending");
    await expect(trial.execute(host, actionTarget, {
      sample: "{}",
      parameters: "{\"note\":\"ok\"}",
      files: { doc: { name: "trial.pdf", mime: "application/pdf", size: bytes.length, bytes },
        table: { name: "rows.csv", mime: "text/csv", size: rows.length, bytes: rows },
        unstaged: { kind: "upload", uploadId: "84c443da-3f66-4a7c-ac39-0a0dce42ec1d" } },
    })).resolves.toMatchObject({ kind: "success", data: receipt });
    expect(sent).toHaveLength(1);
    expect(sent[0]!.path).toBe("/api/data-query/action/trial");
    const body = sent[0]!.init.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("id")).toBe("a1");
    expect(JSON.parse(String(body.get("parameters")))).toEqual({ note: "ok" });
    expect(JSON.parse(String(body.get("fileMap")))).toEqual({ doc: 0, table: 1 });
    const uploaded = body.getAll("file") as File[];
    expect(uploaded.map(file => file.name)).toEqual(["trial.pdf", "rows.csv"]);
    expect(await Promise.all(uploaded.map(async file => Buffer.from(await file.arrayBuffer())))).toEqual([bytes, rows]);
  });

  const trialPermission = { operation: "actions.trial", operationLabel: "Trial an action" };
  const trialRefusal = { code: "MANAGEMENT_FORBIDDEN", message: "You lack permission to trial actions.", params: trialPermission };
  const fieldErrors = [{ field: "/parameters", code: "invalid_format", message: "Choose valid trial parameters." }];
  it.each([
    { format: "problem body", body: { ...trialRefusal, message: "<html>Internal action diagnostic</html>" }, errors: undefined },
    { format: "legacy envelope", body: { success: false, ...trialRefusal, errors: fieldErrors }, errors: fieldErrors },
    { format: "problem envelope", body: { success: false, error: trialRefusal }, errors: undefined },
  ])("keeps permission data on an uploaded action trial refused with a $format", async ({ body, errors }) => {
    const { host } = hostWith((path, init) => {
      expect(path).toBe("/api/data-query/action/trial");
      expect(init.body).toBeInstanceOf(FormData);
      return Response.json(body, { status: 403, headers: { "x-correlation-id": "corr-trial" } });
    });
    const bytes = Buffer.from("id,status");
    const outcome = await action(TRIAL_ACTION).execute(host, actionTarget, {
      files: { table: { name: "rows.csv", mime: "text/csv", size: bytes.length, bytes } },
    });
    expect(outcome).toMatchObject({
      kind: "refusal", code: trialRefusal.code,
      error: { code: trialRefusal.code, params: trialPermission, correlationId: "corr-trial" },
      ...(errors ? { errors } : {}),
    });
    expect(JSON.stringify(outcome)).not.toContain("Internal action diagnostic");
  });

  it("checks sandbox permission with an empty POST and invalidates both panels", async () => {
    const sandboxCapability = {
      status: "passed", supported: true, canCreateAndDrop: true, reason: "Allowed", probeNote: "Probe removed", details: {},
    };
    const { host, sent } = hostWith(() => Response.json({ kind: "success", data: { sandboxCapability } }));
    expect(checkPermission.targetSchema.parse(null)).toBeNull();
    await expect(checkPermission.execute(host)).resolves.toMatchObject({
      kind: "success", data: { sandboxCapability },
      affected: { objects: [], objectTypes: [ACTION, DATA_ADAPTER_CONFIG] },
    });
    expect(sent).toMatchObject([{
      path: "/api/data-query/businessConfig/checkSandboxPermission", init: { method: "POST", body: "{}" },
    }]);
  });

  it("turns a Java management 403 into a structured refusal on sandbox permission check", async () => {
    const message = "You do not have permission to perform this management operation.";
    const { host } = hostWith(() => Response.json(
      { code: "MANAGEMENT_FORBIDDEN", message, correlationId: "corr-sandbox-403" },
      { status: 403 },
    ));
    await expect(checkPermission.execute({ ...host, locale: "en" })).resolves.toEqual({
      kind: "refusal", code: "MANAGEMENT_FORBIDDEN", message,
      error: { code: "MANAGEMENT_FORBIDDEN", message, correlationId: "corr-sandbox-403" },
    });
  });

  it("passes through the owner failure receipt on either panel for sandbox check", async () => {
    const failure = { kind: "failure", code: "SANDBOX_CHECK_FAILED", message: "Impossible de vérifier les permissions sandbox." };
    const { host } = hostWith(() => Response.json(failure));
    const localized = { ...host, locale: "fr" };
    const actionResult = await checkPermission.execute(localized);
    const adapter = action(CHECK_DATA_ADAPTER_SANDBOX_PERMISSION);
    expect(actionResult).toEqual(failure);
    expect(await adapter.execute(localized, { kind: "object", objectType: DATA_ADAPTER_CONFIG, primaryKey: "domain" }, {}))
      .toEqual(actionResult);
  });

  it.each([
    { locale: "en", title: "Status", labels: ["Pending review", "Published", "Disabled"] },
    { locale: "zh-CN", title: "状态", labels: ["待审核", "已发布", "已停用"] },
  ])("describes status with the Action form labels for $locale and keeps the accepted codes", async ({ locale, title, labels }) => {
    const operation = batchAction(SET_ACTION_STATUS);
    const declaration = operationDeclaration(operation);
    const options = ["PENDING_REVIEW", "PUBLISHED", "UNUSED"].map((value, index) => ({ value, label: labels[index] }));
    const form = { inputSchema: {
      type: "object", required: ["status"],
      properties: { status: { title, enum: options.map(option => option.value),
        oneOf: options.map(option => ({ const: option.value, title: option.label })) } },
    } };
    const reads: unknown[] = [];
    const inputSchema = inputSchemaOf(operation.inputForm!, item => { reads.push(item); return ready(form); }, { ...readerContext, locale });
    const descriptor = await describeServerOperation(operation, locale, undefined, undefined, inputSchema);

    expect(reads).toEqual([{ call: { type: ACTION, name: "setStatusInputDescription", parameters: {} } }]);
    expect(descriptor.inputSchema).toMatchObject({
      required: ["status"],
      properties: { status: {
        title, enum: options.map(option => option.value),
        oneOf: options.map(option => ({ const: option.value, title: option.label })),
      } },
    });
    expect(declaration.inputSchema).toMatchObject({ properties: { status: { enum: options.map(option => option.value) } } });
    expect(declaration.inputSchema).not.toHaveProperty("properties.status.oneOf");
    for (const option of options) {
      expect(operation.inputSchema.safeParse({ status: option.value }).success).toBe(true);
      expect(operation.inputSchema.safeParse({ status: option.label }).success).toBe(false);
    }
  });

  it("reports the identity assigned by the owner when creating an action", async () => {
    const operation = write(`${ACTION}.save`);
    const { host, sent } = hostWith(() => Response.json({ success: true, data: { id: "a-new" } }));
    const values = { name: "Approve order", target: null };
    await expect(operation.execute(host, { kind: "draft" }, { values })).resolves.toMatchObject({
      kind: "success", created: { objectType: ACTION, primaryKey: "a-new" },
    });
    expect(sent[0]?.path).toBe("/api/data-query/action/save");
    expect(JSON.parse(String(sent[0]?.init.body))).toEqual(values);
  });

  it("rejects a draft ID or a mismatched action ID with the Chinese owner message before saving", async () => {
    const operation = write(`${ACTION}.save`);
    const { host, sent } = hostWith(() => Response.json({ success: true, data: { id: "a-new" } }));
    const locale = "zh-CN";
    const text = ownerOperationCatalog.locales[locale];
    await expect(operation.execute({ ...host, locale }, { kind: "draft" }, {
      values: { name: "Approve order", id: null },
    })).rejects.toMatchObject({ code: "TARGET_ID_MISMATCH", message: text["panels.common.draftIdPresent"] });
    await expect(operation.execute({ ...host, locale }, actionTarget, {
      values: { name: "Approve order", id: secondAction.primaryKey },
    })).rejects.toMatchObject({ code: "TARGET_ID_MISMATCH", message: text["panels.common.targetIdMismatch"] });
    expect(sent).toHaveLength(0);
  });

  it("uses the Chinese owner read fallback and keeps a message supplied by the owner", async () => {
    const operation = action(DELETE_ACTION);
    const locale = "zh-CN";
    const text = ownerOperationCatalog.locales[locale];
    const missing = hostWith(() => Response.json({ success: false }));
    await expect(operation.targetLabel!({ ...missing.host, locale }, actionTarget))
      .rejects.toMatchObject({ code: "ACTION_UNAVAILABLE", message: text["panels.common.targetReadFailed"] });

    const message = "Owner-provided reason";
    const refused = hostWith(() => Response.json({ success: false, message }));
    await expect(operation.targetLabel!({ ...refused.host, locale }, actionTarget))
      .rejects.toMatchObject({ code: "ACTION_UNAVAILABLE", message });
  });

  it("accepts action and draft targets for form saves", () => {
    const operation = write(`${ACTION}.save`);
    expect(operation.kind).toBe("form.save");
    if (operation.kind !== "form.save") throw new Error("not a form save");
    expect(operation.binding).toEqual({ kind: "PlatformObjectType", id: ACTION });
    expect(operation.targetSchema.safeParse(actionTarget).success).toBe(true);
    expect(operation.targetSchema.safeParse({ ...actionTarget, objectType: FUNCTION }).success).toBe(false);
    expect(operation.targetSchema.safeParse({ kind: "draft" }).success).toBe(true);
  });

  it("sends the complete action values and reports both the action and its function as changed", async () => {
    const operation = write(`${ACTION}.save`);
    const { host, sent } = hostWith(() => Response.json({ success: true, data: { id: "a1", name: "Approve order" } }));

    const outcome = await operation.execute(host, actionTarget, {
      values: { name: "Approve order", explanationRef: "ref-1" },
    });

    expect(outcome).toEqual({
      kind: "success", data: { id: "a1", name: "Approve order" },
      affected: { objects: [{ objectType: ACTION, primaryKey: "a1" }], objectTypes: [ACTION, FUNCTION] },
    });
    expect(sent[0]?.path).toBe("/api/data-query/action/save");
    expect(sent[0]?.init.method).toBe("POST");
    expect(JSON.parse(String(sent[0]?.init.body))).toEqual({
      name: "Approve order", explanationRef: "ref-1", id: "a1",
    });
  });

  it("passes the fields a partial save submitted to the owner, which changes only those", async () => {
    const operation = write(`${ACTION}.save`);
    const { host, sent } = hostWith(() => Response.json({ success: true, data: { id: "a1", name: "Approve open order" } }));

    await operation.execute(host, actionTarget, { values: { name: "Approve open order" }, submittedFields: ["/name"] });

    expect(JSON.parse(String(sent[0]?.init.body))).toEqual({
      name: "Approve open order", id: "a1", submittedFields: ["/name"],
    });
  });

  it("keeps an explicit owner code as the save refusal and an unclassified save as a failure", async () => {
    const operation = write(`${ACTION}.save`);
    const refused = hostWith(() =>
      Response.json({ success: false, code: "ACTION_SYSTEM", message: "Cannot modify a system Action" }));
    expect(await operation.execute(refused.host, actionTarget, { values: {} }))
      .toEqual({ kind: "refusal", code: "ACTION_SYSTEM", message: "Cannot modify a system Action" });

    const failed = hostWith(() =>
      Response.json({ success: false, message: "Action service unavailable" }));
    expect(await operation.execute(failed.host, actionTarget, { values: {} }))
      .toEqual({ kind: "failure", code: "ACTION_SAVE_FAILED", message: "Action service unavailable" });
  });

  it("keeps the owner's field errors on a save refusal", async () => {
    const operation = write(`${ACTION}.save`);
    const message = "Action.publishedIsFrozen";
    const errors = [{ field: "/function/code", code: "invalid_object", message }];
    const { host } = hostWith(() =>
      Response.json({ success: false, code: "ACTION_PUBLISHED_FROZEN", message, errors }));

    expect(await operation.execute(host, actionTarget, { values: {} }))
      .toEqual({ kind: "refusal", code: "ACTION_PUBLISHED_FROZEN", message, errors });
  });

  it("gets the action delete confirmation and visible product references from the owner", async () => {
    const operation = action(DELETE_ACTION);
    const calls = [{ target: actionTarget, input: {} }];
    const impact = {
      summary: "Deletion will be refused until all references are removed. You do not have permission to view 2 additional references.",
      objects: [
        { target: { objectType: ACTION, primaryKey: "a1" }, label: "Approve order" },
        { target: { objectType: "platform:ProductPanel", primaryKey: "orders" }, label: "Orders (orders)" },
      ],
      total: 4,
    };
    const { host, sent } = hostWith(() => Response.json({ success: true, data: impact }));
    await expect(operation.inspectImpact!.inspect({ ...host, locale: "en" }, calls)).resolves.toEqual(impact);
    expect(sent[0]?.path).toBe("/api/data-query/action/panel/delete/inspect");
    expect(JSON.parse(String(sent[0]?.init.body))).toEqual({ calls });
  });

  it("shows the owner's write scope, trial and missing explanation in the publication review", async () => {
    const operation = batchAction(SET_ACTION_STATUS);
    const writeScope = "This action will only write: Order";
    const trial = "Recorded trial result";
    const explanation = "Missing explanation";
    const summary = "Publication freezes the list: This action will only write.";
    const label = ["Approve order", writeScope, trial, explanation].join(" · ");
    const { host, sent } = hostWith(() => Response.json({ success: true, data: {
      summary, objects: [{ target: { objectType: ACTION, primaryKey: "a1" }, label }], total: 1,
    } }));
    const calls = [{ target: actionTarget, input: { status: "PUBLISHED" } }];
    const impact = await operation.inspectImpact!.inspect(host, calls);
    expect(impact).toEqual({ summary, objects: [{ target: { objectType: ACTION, primaryKey: "a1" }, label }], total: 1 });
    expect(sent[0]?.path).toBe("/api/data-query/action/panel/setStatus/inspect");
    expect(JSON.parse(String(sent[0]?.init.body))).toEqual({ calls });
    const withoutPublication = hostWith(() => { throw new Error("An unpublished status has no publication preview"); });
    await expect(operation.inspectImpact!.inspect(withoutPublication.host, [
      { target: actionTarget, input: { status: "UNUSED" } },
    ])).resolves.toBeNull();
  });

  it("reads the system-action delete reason from its owner", async () => {
    const reason = "系统自带动作不能删除";
    const { refusals, reads } = await refusalsOf(action(DELETE_ACTION), [actionTarget], () => ready([reason]));
    expect(refusals).toEqual([{ reason }]);
    expect(reads).toEqual([{ call: { type: ACTION, name: "deleteRefusal", parameters: { operation: DELETE_ACTION, primaryKeys: ["a1"] } } }]);
  });

  it("deletes by id, keeps an explicit owner code as the refusal and an unclassified delete as a failure", async () => {
    const operation = action(DELETE_ACTION);
    const removed = hostWith(() => Response.json({ success: true }));
    expect(await operation.execute(removed.host, actionTarget, {})).toEqual({
      kind: "success", data: {},
      affected: { objects: [{ objectType: ACTION, primaryKey: "a1" }], objectTypes: [ACTION, FUNCTION], removed: [{ objectType: ACTION, primaryKey: "a1" }] },
    });
    expect(removed.sent[0]?.path).toBe("/api/data-query/action/delete");
    expect(JSON.parse(String(removed.sent[0]?.init.body))).toEqual({ id: "a1" });

    const refused = hostWith(() =>
      Response.json({ success: false, code: "ACTION_REFERENCED", message: "Action is referenced by a scheduled task" }));
    expect(await operation.execute(refused.host, actionTarget, {}))
      .toEqual({ kind: "refusal", code: "ACTION_REFERENCED", message: "Action is referenced by a scheduled task" });

    const failed = hostWith(() =>
      Response.json({ success: false, message: "Action service unavailable" }));
    expect(await operation.execute(failed.host, actionTarget, {}))
      .toEqual({ kind: "failure", code: "ACTION_DELETE_FAILED", message: "Action service unavailable" });
  });

  it("answers success, refusal and failure for each action of one status group", async () => {
    const operation = batchAction(SET_ACTION_STATUS);
    const thirdAction = { kind: "object" as const, objectType: ACTION, primaryKey: "a3" };
    const answered = hostWith(() => Response.json({ success: true, data: { items: [
      { id: "a3", outcome: "failure", error: { message: "database unavailable" } },
      { id: "a2", outcome: "refusal", code: "ACTION_SYSTEM", error: { message: "Cannot modify a system Action" } },
      { id: "a1", outcome: "success", data: { id: "a1", status: "PUBLISHED" } },
    ] } }));

    const outcome = await operation.executeBatch(answered.host, [
      { target: actionTarget, input: { status: "PUBLISHED" } },
      { target: secondAction, input: { status: "PUBLISHED" } },
      { target: thirdAction, input: { status: "PUBLISHED" } },
    ]);

    expect(outcome).toEqual({ kind: "batch", items: [
      { target: { objectType: ACTION, primaryKey: "a1" }, outcome: {
        kind: "success", data: { id: "a1", status: "PUBLISHED" },
        affected: { objects: [{ objectType: ACTION, primaryKey: "a1" }], objectTypes: [ACTION] },
      } },
      { target: { objectType: ACTION, primaryKey: "a2" }, outcome: {
        kind: "refusal", code: "ACTION_SYSTEM", message: "Cannot modify a system Action",
      } },
      { target: { objectType: ACTION, primaryKey: "a3" }, outcome: {
        kind: "failure", code: "ACTION_STATUS_FAILED", message: "database unavailable",
      } },
    ] });
    expect(JSON.parse(String(answered.sent[0]?.init.body))).toEqual({ ids: ["a1", "a2", "a3"], status: "PUBLISHED" });
  });

  it("keeps the successful status group when another group has no receipt", async () => {
    const operation = batchAction(SET_ACTION_STATUS);
    const thirdAction = { kind: "object" as const, objectType: ACTION, primaryKey: "a3" };
    const grouped = hostWith((_path, init) => {
      const { ids, status } = JSON.parse(String(init.body)) as { ids: string[]; status: string };
      if (status === "UNUSED") return Response.json({ message: "Owner unavailable" }, { status: 503 });
      return Response.json({ success: true, data: { items: ids.map(id => ({
        id, outcome: "success", data: { id, status },
      })) } });
    });

    const outcome = await operation.executeBatch(grouped.host, [
      { target: actionTarget, input: { status: "PUBLISHED" } },
      { target: secondAction, input: { status: "UNUSED" } },
      { target: thirdAction, input: { status: "PUBLISHED" } },
    ]);

    expect(grouped.sent.map(sent => JSON.parse(String(sent.init.body)))).toEqual([
      { ids: ["a1", "a3"], status: "PUBLISHED" },
      { ids: ["a2"], status: "UNUSED" },
    ]);
    expect(outcome).toEqual({ kind: "batch", items: [
      { target: { objectType: ACTION, primaryKey: "a1" }, outcome: {
        kind: "success", data: { id: "a1", status: "PUBLISHED" },
        affected: { objects: [{ objectType: ACTION, primaryKey: "a1" }], objectTypes: [ACTION] },
      } },
      { target: { objectType: ACTION, primaryKey: "a2" }, outcome: {
        kind: "unknown", message: "Owner request failed: /action/setStatus",
      } },
      { target: { objectType: ACTION, primaryKey: "a3" }, outcome: {
        kind: "success", data: { id: "a3", status: "PUBLISHED" },
        affected: { objects: [{ objectType: ACTION, primaryKey: "a3" }], objectTypes: [ACTION] },
      } },
    ] });
  });

  it("leaves only the group unknown whose receipt carries an unreadable saved action", async () => {
    const operation = batchAction(SET_ACTION_STATUS);
    const grouped = hostWith((_path, init) => {
      const { ids, status } = JSON.parse(String(init.body)) as { ids: string[]; status: string };
      // The unused group's saved action has no id: that receipt cannot be read, the other one still counts.
      return Response.json({ success: true, data: { items: ids.map(id => ({
        id, outcome: "success", data: status === "UNUSED" ? { status } : { id, status },
      })) } });
    });

    const outcome = await operation.executeBatch(grouped.host, [
      { target: actionTarget, input: { status: "PUBLISHED" } },
      { target: secondAction, input: { status: "UNUSED" } },
    ]);

    expect(outcome.kind).toBe("batch");
    if (outcome.kind !== "batch") return;
    expect(outcome.items[0]).toEqual({ target: { objectType: ACTION, primaryKey: "a1" }, outcome: {
      kind: "success", data: { id: "a1", status: "PUBLISHED" },
      affected: { objects: [{ objectType: ACTION, primaryKey: "a1" }], objectTypes: [ACTION] },
    } });
    expect(outcome.items[1]!.outcome.kind).toBe("unknown");
  });

  it("answers unknown as a whole when no status group has a receipt", async () => {
    const operation = batchAction(SET_ACTION_STATUS);
    const grouped = hostWith(() => Response.json({ message: "Owner unavailable" }, { status: 503 }));

    const outcome = await operation.executeBatch(grouped.host, [
      { target: actionTarget, input: { status: "PUBLISHED" } },
      { target: secondAction, input: { status: "UNUSED" } },
    ]);

    expect(outcome).toEqual({ kind: "unknown", message: "Owner request failed: /action/setStatus" });
  });

  it("turns a coded wholesale status refusal into a refusal for every action of the group", async () => {
    const operation = batchAction(SET_ACTION_STATUS);
    const refused = hostWith(() =>
      Response.json({ success: false, code: "ACTION_STATUS_INVALID", message: "status: expected PENDING_REVIEW, PUBLISHED or UNUSED" }));

    expect(await operation.executeBatch(refused.host, [
      { target: actionTarget, input: { status: "PUBLISHED" } },
      { target: secondAction, input: { status: "PUBLISHED" } },
    ])).toEqual({ kind: "batch", items: [
      { target: { objectType: ACTION, primaryKey: "a1" }, outcome: {
        kind: "refusal", code: "ACTION_STATUS_INVALID", message: "status: expected PENDING_REVIEW, PUBLISHED or UNUSED",
      } },
      { target: { objectType: ACTION, primaryKey: "a2" }, outcome: {
        kind: "refusal", code: "ACTION_STATUS_INVALID", message: "status: expected PENDING_REVIEW, PUBLISHED or UNUSED",
      } },
    ] });
  });

  it("re-explains an action through /action/re-explain without imposing a default poll timeout", async () => {
    expect(reExplainPollOptions.timeoutMs).toBeNull();
    const operation = action(RE_EXPLAIN_ACTION);
    const originalInterval = reExplainPollOptions.intervalMs;
    reExplainPollOptions.intervalMs = 0;
    try {
      let polls = 0;
      const succeeded = hostWith((path) => {
        if (path === "/api/data-query/action/re-explain") {
          return Response.json({ success: true, data: { jobId: "job-1", status: "running" } });
        }
        polls++;
        if (polls === 1) {
          return Response.json({ success: true, data: { jobId: "job-1", status: "running" } });
        }
        return Response.json({
          success: true,
          data: { jobId: "job-1", status: "completed", succeeded: 1, skipped: 0, failed: 0, failures: [] },
        });
      });

      const outcome = await operation.execute(succeeded.host, actionTarget, {});
      expect(outcome).toEqual({
        kind: "success",
        data: { jobId: "job-1", status: "completed", succeeded: 1, skipped: 0, failed: 0, failures: [] },
        affected: { objects: [{ objectType: ACTION, primaryKey: "a1" }], objectTypes: [ACTION, FUNCTION] },
      });
      expect(succeeded.sent[0]?.path).toBe("/api/data-query/action/re-explain");
      expect(JSON.parse(String(succeeded.sent[0]?.init.body))).toEqual({ ids: ["a1"], missingOnly: false });
      expect(succeeded.sent[1]?.path).toBe("/api/data-query/function/reExplain/job-1");

      const failed = hostWith((path) => {
        if (path === "/api/data-query/action/re-explain") {
          return Response.json({ success: true, data: { jobId: "job-2", status: "running" } });
        }
        return Response.json({
          success: true,
          data: {
            jobId: "job-2", status: "completed", succeeded: 0, skipped: 0, failed: 1,
            failures: [{ id: "f1", message: "Model timed out" }],
          },
        });
      });
      const locale = "zh-CN";
      expect(await operation.execute({ ...failed.host, locale }, actionTarget, {})).toEqual({
        kind: "failure",
        code: "ACTION_REEXPLAIN_FAILED",
        message: "Model timed out",
      });

      for (const [status, code, key] of [
        ["failed", "ACTION_REEXPLAIN_FAILED", "reExplainJobFailed"],
        ["interrupted", "ACTION_REEXPLAIN_INTERRUPTED", "reExplainInterrupted"],
      ]) {
        const { host } = hostWith(path => Response.json({ success: true, data: {
          jobId: "job-terminal", status: path.endsWith("/action/re-explain") ? "running" : status,
        } }));
        await expect(operation.execute({ ...host, locale }, actionTarget, {})).resolves.toEqual({
          kind: "failure", code, message: ownerOperationCatalog.locales[locale][`panels.action.${key}`],
        });
      }
    } finally {
      reExplainPollOptions.intervalMs = originalInterval;
    }
  });
});
