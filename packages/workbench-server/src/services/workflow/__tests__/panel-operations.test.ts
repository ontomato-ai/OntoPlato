import { expect, it, vi } from "vitest";
import { ACTIVATE_WORKFLOW, DEACTIVATE_WORKFLOW, DELETE_WORKFLOW, WORKFLOW } from "@ontomato/contracts/platform-object-types";
import { panelServerOperation, type PanelOperationHost, type PanelWriteServerOperation } from "../../product-panels/server-operations";
import type { JavaPanelReadResult } from "../../product-panels/java-panel-reads";
import type { RegisteredDataReadItem } from "../../product-panels/registered-data-read";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";

vi.mock("../../assistant/skills", () => ({
  readAssistantSkillView: vi.fn(), loadedSkillVersion: vi.fn(),
}));


function fakeHost(ownerAnswer: (path: string) => unknown) {
  const actor = { owner: { domainId: "d", userId: "reader" }, credentials: { token: "token", locale: "en" } };
  const request = vi.fn<Parameters<PanelOperationHost["request"]>, ReturnType<PanelOperationHost["request"]>>(
    async path => Response.json(ownerAnswer(path)),
  );
  const host: PanelOperationHost = { initiator: actor, executor: actor, locale: "en", request, requestWorkbench: request };
  return { host, request };
}

const write = (ref: string) =>
  panelServerOperation(ref) as Extract<PanelWriteServerOperation, { targetType: string }>;
const lifecycle = (ref: string) =>
  write(ref) as Extract<PanelWriteServerOperation, { kind: "action"; targetInput: string }>;
const target = { kind: "object" as const, objectType: WORKFLOW, primaryKey: "wf-1" };

it("sends draft form values to Workflow and reports the assigned object", async () => {
  const { host, request } = fakeHost(() => ({ kind: "success", data: { id: "new", name: "Restock" } }));
  const operation = write(`${WORKFLOW}.save`);
  const values = {
    name: " Restock ",
    runClassName: "LegacyOrder",
    runContract: { className: "Order" },
    steps: [
      { name: "Empty step", roleCode: " ", actionId: "" },
      { name: "Check", roleCode: "buyer", invocationChoice: "fixed", actorPolicy: { mode: "rule", parameters: { limit: 20 } } },
      { name: "Order", actionId: "buy", invocationChoice: "automatic", caseScoped: true },
    ],
  };
  const result = await operation.execute(host, { kind: "draft" }, { values }, "intent");
  expect(request.mock.calls[0][0]).toBe("/api/data-query/workflow/panel/save");
  expect(JSON.parse(String(request.mock.calls[0][1].body))).toEqual(values);
  expect(result).toEqual({
    kind: "success", data: { id: "new" }, created: { objectType: WORKFLOW, primaryKey: "new" },
    affected: { objects: [{ objectType: WORKFLOW, primaryKey: "new" }], objectTypes: [WORKFLOW] },
  });
});

it("rejects a draft id or a mismatched workflow id before calling the owner", async () => {
  const { host, request } = fakeHost(() => ({ success: true }));
  const operation = write(`${WORKFLOW}.save`);
  const input = { values: { id: "another", name: "Restock" } };
  await expect(operation.execute(host, { kind: "draft" }, input, "intent")).rejects.toMatchObject({
    code: "TARGET_ID_MISMATCH", message: "A new object cannot carry an id",
  });
  await expect(operation.execute(host, target, input, "intent")).rejects.toMatchObject({
    code: "TARGET_ID_MISMATCH", message: "The values name another object",
  });
  expect(request).not.toHaveBeenCalled();
});

it("uses the reader's language for workflow target and owner errors", async () => {
  const { host } = fakeHost(() => ({ success: false }));
  const reader = { ...host, locale: "zh-CN" };
  const save = write(`${WORKFLOW}.save`);
  const values = { id: "other" };
  await expect(save.execute(reader, { kind: "draft" }, { values }, "intent"))
    .rejects.toMatchObject({ code: "TARGET_ID_MISMATCH", message: "新对象不能带有 ID" });
  await expect(save.execute(reader, target, { values }, "intent"))
    .rejects.toMatchObject({ code: "TARGET_ID_MISMATCH", message: "提交的值指向另一个对象" });
  const remove = lifecycle(DELETE_WORKFLOW);
  await expect(remove.targetLabel(reader, target))
    .rejects.toMatchObject({ code: "WORKFLOW_READ_FAILED", message: "属主无法读取目标" });
  await expect(remove.execute(reader, target, {}, "intent"))
    .resolves.toMatchObject({ kind: "failure", message: "属主无法删除记录" });
});

it("returns a Java form validation error as a structured refusal and throws on 5xx", async () => {
  const { host, request } = fakeHost(() => ({}));
  const message = "Enter a workflow name at /name.";
  const form = write(`${WORKFLOW}.save`);
  const draft = { kind: "draft" } as const;
  const input = { values: { name: " " } };
  request.mockResolvedValueOnce(Response.json({ kind: "refusal", code: "INVALID_REQUEST", message }, { status: 400 }));
  await expect(form.execute(host, draft, input, "intent")).resolves.toEqual({
    kind: "refusal", code: "INVALID_REQUEST", message,
  });
  request.mockResolvedValueOnce(Response.json({ success: false, message: "Owner internal error" }, { status: 503 }));
  await expect(form.execute(host, draft, input, "intent")).rejects.toMatchObject({
    status: 503, message: "Owner request failed: /workflow/panel/save",
  });
});

it("uses the owner's lifecycle impact without a second name read", async () => {
  for (const [id, verb] of [[ACTIVATE_WORKFLOW, "activate"], [DEACTIVATE_WORKFLOW, "deactivate"], [DELETE_WORKFLOW, "delete"]]) {
    const data = {
      summary: "The selected workflow has 3 in-progress runs.",
      objects: [{ target: { objectType: WORKFLOW, primaryKey: "wf-1" }, label: "Restock" }], total: 1,
    };
    const { host, request } = fakeHost(() => ({ success: true, data }));
    const calls = [{ target, input: {} }];
    await expect(write(id).inspectImpact?.inspect(host, calls)).resolves.toEqual(data);
    expect(request.mock.calls.map(([path, init]) => [path, JSON.parse(String(init.body))])).toEqual([
      [`/api/data-query/workflow/panel/${verb}/inspect`, { calls }],
    ]);
  }
  const { host } = fakeHost(() => ({ success: false, code: "WORKFLOW_NOT_FOUND", message: "Workflow not found" }));
  await expect(write(DELETE_WORKFLOW).inspectImpact?.inspect(host, [{ target, input: {} }])).rejects.toMatchObject({
    status: 404, code: "WORKFLOW_NOT_FOUND", message: "Workflow not found",
  });
});

it("reads the workflow label from its same-domain record and distinguishes missing and rejected reads", async () => {
  const operation = lifecycle(DELETE_WORKFLOW);
  const found = fakeHost(() => ({ success: true, data: { id: "wf-1", name: "Restock" } }));
  await expect(operation.targetLabel(found.host, target)).resolves.toBe("Restock");
  expect(found.request.mock.calls.map(([path, init]) => [path, JSON.parse(String(init.body))])).toEqual([
    ["/api/data-query/workflow/query", { id: "wf-1" }],
  ]);
  const missing = fakeHost(() => ({ success: true, data: null }));
  await expect(operation.targetLabel(missing.host, target)).rejects.toMatchObject({
    status: 404, code: "WORKFLOW_READ_FAILED", message: "The owner could not read the target",
  });
  const rejected = fakeHost(() => ({ success: false, message: "Owner read failed" }));
  await expect(operation.targetLabel(rejected.host, target)).rejects.toMatchObject({
    status: 404, code: "WORKFLOW_READ_FAILED", message: "Owner read failed",
  });
});

it("forwards owner conclusions for known workflows and keeps an incomplete selection unavailable", async () => {
  const allowed = { available: true };
  const refused = { available: false, unavailable: { reason: "Already active, from the owner" } };
  const state = (id: string, activate: object) => ({ id, operations: {
    [ACTIVATE_WORKFLOW]: activate, [DEACTIVATE_WORKFLOW]: allowed, [DELETE_WORKFLOW]: allowed,
  } });
  const states: Record<string, object> = {
    "wf-1": state("wf-1", refused), "wf-2": state("wf-2", allowed),
  };
  const answer = (item: RegisteredDataReadItem): JavaPanelReadResult => {
    const result = states[item.call!.parameters.primaryKey as string];
    return result ? ready(result) : { status: "error", code: "WORKFLOW_NOT_FOUND", error: "Workflow not found" };
  };
  const operation = write(ACTIVATE_WORKFLOW);
  const second = { ...target, primaryKey: "wf-2" };
  const page = await refusalsOf(operation, [target, second], answer);
  expect(page.reads).toEqual(["wf-1", "wf-2"].map(primaryKey =>
    ({ call: { type: WORKFLOW, name: "lifecycleState", parameters: { primaryKey } } })));
  expect(page.refusals).toEqual([refused.unavailable, undefined]);

  const missing = await refusalsOf(operation, [second, { ...target, primaryKey: "wf-gone" }], answer);
  expect(missing.refusals).toEqual([{ reason: "Workflow not found" }, { reason: "Workflow not found" }]);
});

it("reports activation and deactivation notes and submits each lifecycle action to its owner", async () => {
  const { host, request } = fakeHost(path => ({
    success: true,
    ...(path === "/api/data-query/workflow/activate" && {
      message: "Workflow activated. Generated one query.\nReview query names.",
    }),
    ...(path === "/api/data-query/workflow/deactivate" && {
      message: "Workflow deactivated. Could not terminate runs.",
    }),
    data: {
      id: "wf-1",
      ...(path === "/api/data-query/workflow/activate" && { activationNotes: ["Generated one query.", "Review query names."] }),
      ...(path === "/api/data-query/workflow/deactivate" && { activationNotes: ["Could not terminate runs."] }),
    },
  }));
  const result = await write(ACTIVATE_WORKFLOW).execute(host, target, {}, "intent");
  expect(result).toMatchObject({
    kind: "success", data: { id: "wf-1" }, message: "Workflow activated. Generated one query.\nReview query names.",
    affected: { objects: [{ objectType: WORKFLOW, primaryKey: "wf-1" }], objectTypes: [WORKFLOW] },
  });
  expect(result).not.toHaveProperty("data.activationNotes");
  await expect(write(DEACTIVATE_WORKFLOW).execute(host, target, {}, "intent")).resolves.toMatchObject({
    kind: "success", message: "Workflow deactivated. Could not terminate runs.",
  });
  await expect(write(DELETE_WORKFLOW).execute(host, target, {}, "intent")).resolves.toMatchObject({
    kind: "success", affected: { removed: [{ objectType: WORKFLOW, primaryKey: "wf-1" }] },
  });
  expect(request.mock.calls.map(([path, init]) => [path, JSON.parse(String(init.body))])).toEqual([
    ["/api/data-query/workflow/activate", { id: "wf-1" }],
    ["/api/data-query/workflow/deactivate", { id: "wf-1" }],
    ["/api/data-query/workflow/delete", { id: "wf-1" }],
  ]);
  const quiet = fakeHost(() => ({ success: true, data: { id: "wf-1", activationNotes: [] } }));
  await expect(write(ACTIVATE_WORKFLOW).execute(quiet.host, target, {}, "intent")).resolves.not.toHaveProperty("message");
  expect(lifecycle(ACTIVATE_WORKFLOW).done?.(quiet.host, "Restock"))
    .toBe("Workflow “Restock” activated. Its steps now grant permissions.");
});
