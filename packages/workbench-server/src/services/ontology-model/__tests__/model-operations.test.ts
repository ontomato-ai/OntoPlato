import { expect, it, vi } from "vitest";
import { panelOperationOutcomeSchema } from "@ontomato/contracts/panel-agent";
import { ATTRIBUTE, DELETE_ATTRIBUTE, DELETE_OBJECT_TYPE, DELETE_RELATIONSHIP, MATERIALIZE_OBJECT_TYPE, OBJECT_TYPE, RELATIONSHIP, SET_PRIMARY_KEY } from "@ontomato/contracts/platform-object-types";
import { describeServerOperation, registeredPanelOperation, type PanelOperationHost, type PanelWriteServerOperation } from "../../product-panels/server-operations";
import { ready, refusalsOf } from "../../product-panels/__tests__/availability-fixture";
import { createOntologyModelReadAdapter } from "../model-reads";

function operation(id: string) {
  const { handler } = registeredPanelOperation(id)!;
  if (handler.effect !== "write") throw new Error("Expected a write");
  return handler;
}

function owner(body: unknown, status = 200) {
  const actor = { owner: { userId: "viewer", domainId: "domain" }, credentials: { token: "viewer-token", locale: "en" } };
  const request = vi.fn(async () => Response.json(body, { status }));
  const host: PanelOperationHost = {
    initiator: actor, executor: actor, locale: "en", request,
    requestWorkbench: async () => { throw new Error("Expected the Java owner"); },
  };
  return { host, request };
}

const objectIdentity = { objectType: OBJECT_TYPE, primaryKey: "Device" };
const attributeIdentity = { objectType: ATTRIBUTE, primaryKey: '["Device","size"]' };
const relationIdentity = { objectType: RELATIONSHIP, primaryKey: "owns" };
const attribute = { kind: "object", ...attributeIdentity } as const;
const object = { kind: "object", ...objectIdentity } as const;
const draft = { kind: "draft" } as const;
const values = { className: "Device", primaryKeyName: "id", showName: "Device", classDesc: "" };
const view = {
  className: "Device", showName: "Device", displayLabel: "Device", classDesc: "", attributeCount: 1,
  businessKeyCount: 0, relationshipCount: 0, primaryKey: { status: "ok", count: 1, name: "id" },
};

function form(id: string) {
  return operation(id) as Extract<PanelWriteServerOperation, { kind: "form.save" }>;
}
function action(id: string) {
  return operation(id) as Extract<PanelWriteServerOperation, { kind: "action"; batch: false; targetInput: string }>;
}

it("uses the same action descriptor in the ordinary operation and the owner.describe read", async () => {
  const adapter = createOntologyModelReadAdapter({ userId: "viewer", domainId: "domain" }, { token: "test", locale: "ja" });
  for (const id of [DELETE_OBJECT_TYPE, MATERIALIZE_OBJECT_TYPE, DELETE_ATTRIBUTE, DELETE_RELATIONSHIP, SET_PRIMARY_KEY] as const) {
    expect(adapter.describe(id)).toEqual(await describeServerOperation(action(id), "ja"));
  }
});

it("sends the draft or selected target with submittedFields and exposes the owner's public value without its metadata", async () => {
  const save = form(`${OBJECT_TYPE}.save`);
  expect(save.targetSchema.safeParse(attribute).success).toBe(false);
  expect(save.draftInput({ values }, draft)).toEqual(values);
  const create = owner({ kind: "success", data: { value: view, changed: [objectIdentity], created: objectIdentity } });
  const input = { values, submittedFields: ["/showName"] };
  expect(panelOperationOutcomeSchema.parse(await save.execute(create.host, draft, input, "create"))).toEqual({
    kind: "success", data: view, created: objectIdentity,
    affected: { objects: [objectIdentity], objectTypes: [OBJECT_TYPE, ATTRIBUTE] },
  });
  expect(create.request).toHaveBeenCalledWith("/api/data-query/ontology/model/panel-operations/platform:ObjectType.save/write",
    expect.objectContaining({ body: JSON.stringify({ target: draft, input }) }));
  const edit = owner({ kind: "success", data: { value: view, changed: [objectIdentity] } });
  expect(await save.execute(edit.host, object, input, "edit")).toEqual({
    kind: "success", data: view, affected: { objects: [objectIdentity], objectTypes: [OBJECT_TYPE] },
  });
  await expect(save.execute(owner({ kind: "success", data: { value: {}, changed: [objectIdentity] } }).host,
    object, input, "malformed")).rejects.toThrow();
});

it("keeps removed identities in order and refreshes relationship types only for a cascade", async () => {
  const remove = action(DELETE_OBJECT_TYPE);
  const cascade = [objectIdentity, relationIdentity];
  const receipt = owner({ kind: "success", data: {
    value: { relationships: ["owns"] }, changed: cascade, removed: cascade,
  } });
  expect(await remove.execute(receipt.host, object, {}, "remove")).toEqual({
    kind: "success", data: { relationships: ["owns"] },
    affected: { objects: cascade, removed: cascade, objectTypes: [OBJECT_TYPE, ATTRIBUTE, RELATIONSHIP] },
  });
  const solo = owner({ kind: "success", data: {
    value: { relationships: [] }, changed: [objectIdentity], removed: [objectIdentity],
  } });
  expect(await remove.execute(solo.host, object, {}, "remove")).toMatchObject({
    affected: { objectTypes: [OBJECT_TYPE, ATTRIBUTE] },
  });
});

it("preserves field refusals, business details and authoritative failure receipts", async () => {
  const fieldError = { kind: "refusal", code: "FIELD_VALIDATION_FAILED", message: "Required",
    errors: [{ field: "/showName", code: "required", message: "Required" }] };
  const refusals = [
    { kind: "refusal", code: "ATTRIBUTE_IN_USE", message: "Attribute is in use",
      details: { relationships: ["owns"] } },
    { kind: "failure", code: "MODEL_UNAVAILABLE", message: "Model unavailable" },
  ];
  expect(await form(`${OBJECT_TYPE}.save`).execute(owner(fieldError, 422).host, draft, { values }, "field")).toEqual(fieldError);
  for (const [index, refusal] of refusals.entries()) {
    expect(await action(DELETE_ATTRIBUTE).execute(owner(refusal, index === 0 ? 409 : 503).host, attribute, {}, "remove")).toEqual(refusal);
  }
  await expect(action(DELETE_ATTRIBUTE).execute(owner({ message: "Malformed response" }, 503).host, attribute, {}, "remove"))
    .rejects.toThrow();
});

it("leaves a nullable attribute impact null and preserves the read owner's HTTP error", async () => {
  const call = { target: attribute, input: { values: { showName: "Size" } } };
  const impact = form(`${ATTRIBUTE}.save`).inspectImpact!;
  const empty = owner({ success: true, data: null });
  expect(await impact.inspect(empty.host, [call])).toBeNull();
  expect(empty.request).toHaveBeenCalledWith("/api/data-query/ontology/model/panel-operations/platform:Attribute.save/impact",
    expect.objectContaining({ body: JSON.stringify({ calls: [call] }) }));
  const forbidden = owner({ error: { code: "FORBIDDEN", message: "Cannot read the owner" } }, 403);
  await expect(impact.inspect(forbidden.host, [call])).rejects.toMatchObject({
    status: 403, code: "FORBIDDEN", message: "Cannot read the owner",
  });
  const single = { target: object, input: {} };
  await expect(action(DELETE_OBJECT_TYPE).inspectImpact!.inspect(empty.host, [single])).rejects.toThrow();
  const unavailable = owner({ error: { code: "OWNER_DOWN", message: "Read unavailable" } }, 503);
  await expect(action(DELETE_OBJECT_TYPE).targetLabel!(unavailable.host, object)).rejects.toMatchObject({
    status: 503, code: "OWNER_DOWN", message: "Read unavailable",
  });
});

it("reads the existing ordered attribute refusals using validated composite keys", async () => {
  const second = { ...attribute, primaryKey: '["Site","name"]' };
  for (const id of [DELETE_ATTRIBUTE, SET_PRIMARY_KEY]) {
    const refusal = "A long owner reason ".repeat(30);
    const result = await refusalsOf(action(id), [attribute, second], () => ready([null, refusal]));
    expect(result.reads).toEqual([{ call: { type: ATTRIBUTE, name: "operationRefusals", parameters: {
      operation: id, primaryKeys: [attribute.primaryKey, second.primaryKey],
    } } }]);
    expect(result.refusals).toEqual([undefined, { reason: refusal }]);
  }
  await expect(refusalsOf(action(DELETE_ATTRIBUTE), [attribute, second], () => ready([null]))).rejects.toThrow();
  await expect(refusalsOf(action(DELETE_ATTRIBUTE), [{ ...attribute, primaryKey: '["Device",""]' }], () => ready([])))
    .rejects.toThrow();
  await expect(refusalsOf(action(DELETE_ATTRIBUTE), [attribute],
    () => ({ status: "error", code: "OWNER_FAILURE", error: "Failed" })))
    .rejects.toMatchObject({ response: { status: "error", error: { code: "OWNER_FAILURE" } } });
});
