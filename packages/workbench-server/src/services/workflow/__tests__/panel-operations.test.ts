import { expect, it, vi } from "vitest";
import { ACTIVATE_WORKFLOW, DEACTIVATE_WORKFLOW, DELETE_WORKFLOW, WORKFLOW } from "@ontomato/contracts/platform-object-types";
import { en } from "../../../i18n/locales/en";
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
const target = { kind: "object" as const, objectType: WORKFLOW, primaryKey: "wf-1" };

it("saves draft fields in the Java workflow shape and reports the assigned object", async () => {
  const { host, request } = fakeHost(() => ({ success: true, data: { id: "new", name: "Restock" } }));
  const operation = write(`${WORKFLOW}.save`);
  const result = await operation.execute(host, { kind: "draft" }, { values: {
    name: " Restock ",
    runClassName: "LegacyOrder",
    runContract: { className: "Order" },
    steps: [
      { name: "Empty step", roleCode: " ", actionId: "" },
      { name: "Check", roleCode: "buyer", invocationChoice: "fixed", actorPolicy: { mode: "rule", parameters: { limit: 20 } } },
      { name: "Order", actionId: "buy", invocationChoice: "automatic", caseScoped: true },
    ],
  } }, "intent");
  expect(request.mock.calls[0][0]).toBe("/api/data-query/workflow/save");
  expect(JSON.parse(String(request.mock.calls[0][1].body))).toEqual({
    name: "Restock", runClassName: "Order", runContract: { className: "Order" },
    steps: [
      { stepNo: 1, name: "Check", roleCode: "buyer", actionType: "execute", invocationMode: "manual", caseScoped: false,
        actorPolicy: { mode: "rule", principalField: "principal", parameters: { limit: 20 }, parameterBindings: {}, valueMap: {} } },
      { stepNo: 2, name: "Order", actionId: "buy", actionType: "approve", invocationMode: "automatic", caseScoped: true,
        actorPolicy: { mode: "none" } },
    ],
  });
  expect(result).toEqual({
    kind: "success", data: { id: "new" }, created: { objectType: WORKFLOW, primaryKey: "new" },
    affected: { objects: [{ objectType: WORKFLOW, primaryKey: "new" }], objectTypes: [WORKFLOW] },
  });
});

it("rejects blank workflow names and non-object policy JSON before writing", async () => {
  const { host, request } = fakeHost(() => ({ success: true }));
  const operation = write(`${WORKFLOW}.save`);
  await expect(operation.execute(host, { kind: "draft" }, { values: { name: " " } }, "intent")).rejects.toThrow();
  for (const field of ["parameters", "parameterBindings", "valueMap"]) {
    await expect(operation.execute(host, { kind: "draft" }, { values: {
      name: "Restock",
      steps: [{ actionId: "buy", actorPolicy: { mode: "rule", [field]: [] } }],
    } }, "intent")).rejects.toThrow();
  }
  expect(request).not.toHaveBeenCalled();
});

it("describes the lifecycle impact for the selected workflow and only mentions terminated runs when non-zero", async () => {
  const makeHost = (data: Record<string, unknown>, locale = "en") => {
    const actor = { owner: { domainId: "d", userId: "reader" }, credentials: { token: "token", locale } };
    const request = vi.fn<Parameters<PanelOperationHost["request"]>, ReturnType<PanelOperationHost["request"]>>(
      async () => Response.json({ success: true, data }),
    );
    const host: PanelOperationHost = { initiator: actor, executor: actor, locale, request, requestWorkbench: request };
    return { host, request };
  };

  // N == 0: does not mention terminating in-progress runs.
  for (const id of [ACTIVATE_WORKFLOW, DEACTIVATE_WORKFLOW, DELETE_WORKFLOW]) {
    const operation = write(id);
    const { host, request } = makeHost({ id: "wf-1", name: "Restock", status: "DRAFT", activeRunCount: 0 }, "zh-CN");
    const impact = await operation.inspectImpact?.inspect(host, [{ target, input: {} }]);
    expect(JSON.parse(String(request.mock.calls[0][1].body))).toEqual({ id: "wf-1", includeActiveRunCount: true });
    expect(impact).toMatchObject({
      summary: expect.stringContaining("Restock"),
      objects: [{ target: { objectType: WORKFLOW, primaryKey: "wf-1" }, label: "Restock" }],
      total: 1,
    });
    expect(impact?.summary).not.toContain("终止");
  }

  // N == 1 (zh-CN and en) and N == 3 (en plural) across activate, deactivate, delete.
  for (const id of [ACTIVATE_WORKFLOW, DEACTIVATE_WORKFLOW, DELETE_WORKFLOW]) {
    const operation = write(id);
    const zh = await operation.inspectImpact?.inspect(
      makeHost({ id: "wf-1", name: "Restock", status: "ACTIVE", activeRunCount: 2 }, "zh-CN").host,
      [{ target, input: {} }],
    );
    expect(zh?.summary).toContain("共有 2 个进行中的实例会被终止。");

    const enOne = await operation.inspectImpact?.inspect(
      makeHost({ id: "wf-1", name: "Restock", status: "ACTIVE", activeRunCount: 1 }, "en").host,
      [{ target, input: {} }],
    );
    expect(enOne?.summary).toContain("1 in-progress run will be terminated.");

    const enMany = await operation.inspectImpact?.inspect(
      makeHost({ id: "wf-1", name: "Restock", status: "ACTIVE", activeRunCount: 3 }, "en").host,
      [{ target, input: {} }],
    );
    expect(enMany?.summary).toContain("3 in-progress runs will be terminated.");

    const unavailable = await operation.inspectImpact?.inspect(
      makeHost({ id: "wf-1", name: "Restock", status: "ACTIVE", activeRunCountUnavailable: true }, "zh-CN").host,
      [{ target, input: {} }],
    );
    expect(unavailable?.summary).toContain("未能获取进行中的实例数");
  }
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
  expect(missing.refusals).toEqual([{ reason: en["panels.workflow.notFound"] }, { reason: en["panels.workflow.notFound"] }]);
});

it("reports activation and deactivation notes and submits each lifecycle action to its owner", async () => {
  const { host, request } = fakeHost(path => ({
    success: true,
    data: {
      id: "wf-1",
      ...(path === "/api/data-query/workflow/activate" && { activationNotes: ["Generated one query.", "Review query names."] }),
      ...(path === "/api/data-query/workflow/deactivate" && { activationNotes: ["Could not terminate runs."] }),
    },
  }));
  const result = await write(ACTIVATE_WORKFLOW).execute(host, target, {}, "intent");
  expect(result).toMatchObject({ kind: "success", message: "Workflow activated. Generated one query.\nReview query names." });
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
});
