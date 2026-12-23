import { expect, it, vi } from "vitest";
import { ownerEnvelopeSchema, ownerPost, ownerReadPost, readOwnerReceipt, requestOwnerPost } from "../data-query-operations";
import { declaredServerOperation } from "../declared-operation-executor";
import type { DeclaredOperation } from "../owner-operation";
import { registeredPanelOperation, type PanelOperationHost } from "../server-operations";

const path = "/owner";
const actor = { owner: { domainId: "test-domain", userId: "test-user" }, credentials: { token: "test-token" } };

function hostWith(request: PanelOperationHost["request"]): PanelOperationHost {
  return { initiator: actor, executor: actor, request, requestWorkbench: vi.fn() };
}

it.each([
  [401, { code: "TOKEN_EXPIRED", message: "Sign in again" }, "TOKEN_EXPIRED"],
  [403, { code: "DOMAIN_ACCESS_DENIED", message: "Domain access refused" }, "DOMAIN_ACCESS_DENIED"],
  [401, { message: "A current user credential is required" }, "UNAUTHORIZED"],
  [403, { message: "Operation denied" }, "FORBIDDEN"],
] as const)("preserves an opted-in HTTP %s status and upstream message", async (status, body, code) => {
  const request = vi.fn(async () => Response.json(body, { status }));
  await expect(ownerPost(hostWith(request), path, {}, ownerEnvelopeSchema, "preserve"))
    .rejects.toMatchObject({ status, code, message: body.message });
  expect(request).toHaveBeenCalledTimes(1);
});

it.each([
  { body: "", code: "FORBIDDEN" },
  { body: '{ "error": { "code": "CONNECTIONS_CHANGE_DENIED", "message": "Management permission required" } }\n',
    code: "CONNECTIONS_CHANGE_DENIED", message: "Management permission required" },
])("preserves a 403 with code $code and its full HTTP body", async ({ body, ...error }) => {
  const host = hostWith(async () => new Response(body, { status: 403 }));
  await expect(requestOwnerPost(host, path, {}, { authErrors: "forbiddenHttpError" }))
    .rejects.toMatchObject({ status: 403, detail: body, ...error });
});

it("leaves the response untouched for a 401 with the 403-only policy", async () => {
  const response = new Response(null, { status: 401 });
  await expect(requestOwnerPost(hostWith(async () => response), path, {}, { authErrors: "forbiddenHttpError" }))
    .resolves.toBe(response);
});

it("keeps the default 401 handling for an owner without the policy", async () => {
  const host = hostWith(async () => Response.json({ code: "TOKEN_EXPIRED", message: "Sign in again" }, { status: 401 }));
  await expect(ownerPost(host, path, {}, ownerEnvelopeSchema))
    .rejects.toMatchObject({ status: 401, code: "OWNER_UNAVAILABLE" });
});

it("preserves HTTP 401 on non-JSON authentication bodies and keeps transport errors visible", async () => {
  const call = (host: PanelOperationHost) => ownerPost(host, path, {}, ownerEnvelopeSchema, "preserve");
  await expect(call(hostWith(async () => new Response("<html>401 Unauthorized</html>", {
    status: 401, headers: { "content-type": "text/html", "x-correlation-id": "corr-auth-html" },
  })))).rejects.toMatchObject({
    status: 401, code: "UNAUTHORIZED", message: `Owner request failed: ${path}`,
    problem: { code: "UNAUTHORIZED", correlationId: "corr-auth-html" },
  });
  const disconnected = new Error("Owner disconnected");
  const request = vi.fn(async () => { throw disconnected; });
  await expect(call(hostWith(request))).rejects.toBe(disconnected);
  expect(request).toHaveBeenCalledTimes(1);
});

it.each([
  { label: "HTML gateway page", body: "<!doctype html><html><body>403 Forbidden</body></html>", contentType: "text/html" },
  { label: "truncated HTML fragment", body: "<html>Private upstream error</html>", contentType: "text/plain" },
])("keeps HTTP 403 and strips raw HTML across authErrors=preserve and ownerReadPost ($label)", async ({ body, contentType }) => {
  const reply = () => new Response(body, {
    status: 403, headers: { "content-type": contentType, "x-correlation-id": "corr-raw-403" },
  });

  const preserved = await requestOwnerPost(hostWith(async () => reply()), path, {}, { authErrors: "preserve" })
    .catch((error: unknown) => error);
  expect(preserved).toMatchObject({
    status: 403, code: "FORBIDDEN", message: `Owner request failed: ${path}`,
    problem: { code: "FORBIDDEN", correlationId: "corr-raw-403" },
  });
  expect(JSON.stringify(preserved)).not.toContain(body);

  const readError = await ownerReadPost(hostWith(async () => reply()), path, {}, {
    httpErrors: "ownerRead", code: "APPLICATION_NOT_FOUND", unavailable: "Entry unavailable",
  }).catch((error: unknown) => error);
  expect(readError).toMatchObject({
    status: 403, code: "APPLICATION_NOT_FOUND", message: "Entry unavailable",
    problem: { code: "FORBIDDEN", correlationId: "corr-raw-403" },
  });
  expect(JSON.stringify(readError)).not.toContain(body);
});

it("sanitizes embedded error detail and fills missing correlationId on valid non-success PanelOwnerReceipts", async () => {
  const params = { operation: "applications.save", operationLabel: "Save applications" };
  const errors = [{ field: "/name", code: "required", message: "Name is required" }];
  const savedFields = { "/description": "kept" };

  const headerFilled = await readOwnerReceipt(Response.json({
    kind: "refusal",
    code: "MANAGEMENT_FORBIDDEN",
    message: "你没有保存应用的权限。",
    errors,
    savedFields,
    error: { code: "MANAGEMENT_FORBIDDEN", message: "你没有保存应用的权限。", params, detail: "<html>Raw gateway trace</html>" },
  }, { status: 403, headers: { "x-correlation-id": "corr-header" } }), path);
  expect(headerFilled).toEqual({
    kind: "refusal",
    code: "MANAGEMENT_FORBIDDEN",
    message: "你没有保存应用的权限。",
    errors,
    savedFields,
    error: { code: "MANAGEMENT_FORBIDDEN", message: "你没有保存应用的权限。", params, correlationId: "corr-header" },
  });
  expect(JSON.stringify(headerFilled)).not.toContain("Raw gateway trace");

  const bodyWins = await readOwnerReceipt(Response.json({
    kind: "refusal",
    code: "MANAGEMENT_FORBIDDEN",
    message: "你没有保存应用的权限。",
    error: { code: "MANAGEMENT_FORBIDDEN", message: "你没有保存应用的权限。", params, correlationId: "corr-body" },
  }, { status: 403, headers: { "x-correlation-id": "corr-header" } }), path);
  expect(bodyWins).toEqual({
    kind: "refusal",
    code: "MANAGEMENT_FORBIDDEN",
    message: "你没有保存应用的权限。",
    error: { code: "MANAGEMENT_FORBIDDEN", message: "你没有保存应用的权限。", params, correlationId: "corr-body" },
  });
});

it("keeps an ownerReceipt HTTP 403 as a structured refusal by default", async () => {
  const operation: DeclaredOperation = {
    id: "test.operation", objectType: "test:Object", labelKey: "test.label", kind: "action", effect: "write",
    target: { source: "none" }, batch: false, requiredManagement: ["test.change"],
    inputSchema: { type: "object" }, resultSchema: { type: "object" },
    request: { path, response: "ownerReceipt", body: "input" },
  };
  const action = declaredServerOperation(operation, { operations: [operation], text: () => "Operate" });
  if (action.kind !== "action" || action.effect !== "write" || action.batch || action.targetInput !== undefined) throw new Error("Expected single write");
  const refusal = { kind: "refusal", code: "DENIED", message: "Operation denied" };
  expect(await action.execute(hostWith(async () => Response.json(refusal, { status: 403 })), null, {}, "intent"))
    .toEqual(refusal);
});

it("preserves the Java PlatformErrorBody management refusal on ownerReceipt and add-member receipts", async () => {
  const operation: DeclaredOperation = {
    id: "test.management", objectType: "test:Object", labelKey: "test.label", kind: "action", effect: "write",
    target: { source: "none" }, batch: false, requiredManagement: ["test.change"],
    inputSchema: { type: "object" }, resultSchema: { type: "object" },
    request: { path, response: "ownerReceipt", body: "input" },
  };
  const action = declaredServerOperation(operation, { operations: [operation], text: () => "Operate" });
  if (action.kind !== "action" || action.effect !== "write" || action.batch || action.targetInput !== undefined) {
    throw new Error("Expected single write");
  }
  const refusal = { code: "MANAGEMENT_FORBIDDEN", message: "你没有执行此管理操作的权限。" };
  const params = { operation: "test.change", operationLabel: "Change test settings" };
  const javaErrorBody = { ...refusal, params, detail: "<html>Internal gateway diagnostic</html>" };
  const reply = () => Response.json(javaErrorBody, { status: 403, headers: { "x-correlation-id": "corr-mgmt-403" } });
  const expected = { kind: "refusal", ...refusal, error: { ...refusal, params, correlationId: "corr-mgmt-403" } };
  await expect(action.execute(hostWith(async () => reply()), null, {}, "intent"))
    .resolves.toEqual(expected);

  const handler = registeredPanelOperation("users.addMember")!.handler;
  if (handler.kind !== "action" || handler.effect !== "write" || handler.batch || handler.targetInput !== undefined)
    throw new Error("Expected a targetless write");
  const host = hostWith(async () => reply());
  await expect(handler.execute(host, null, { userId: "member" }, "intent")).resolves.toEqual(expected);
});

it.each([
  { authErrors: undefined, label: "default", status: 401, response: () => Response.json({ success: false, code: 401, msg: "Unauthorized" }, { status: 401 }) },
  { authErrors: "forbiddenHttpError" as const, label: "forbiddenHttpError", status: 401, response: () => new Response("", { status: 401 }) },
  { authErrors: undefined, label: "truncated 502 json", status: 502, response: () => new Response("{", { status: 502, headers: { "content-type": "application/json" } }) },
])("maps non-receipt HTTP $status ($label) on ownerReceipt to OWNER_UNAVAILABLE", async ({ authErrors, status, response }) => {
  const operation: DeclaredOperation = {
    id: "test.receiptAuth", objectType: "test:Object", labelKey: "test.label", kind: "action", effect: "write",
    target: { source: "none" }, batch: false, requiredManagement: ["test.change"],
    inputSchema: { type: "object" }, resultSchema: { type: "object" },
    request: { path, response: "ownerReceipt", body: "input", ...(authErrors && { authErrors }) },
  };
  const action = declaredServerOperation(operation, { operations: [operation], text: () => "Operate" });
  if (action.kind !== "action" || action.effect !== "write" || action.batch || action.targetInput !== undefined) {
    throw new Error("Expected single write");
  }
  await expect(action.execute(hostWith(async () => response()), null, {}, "intent"))
    .rejects.toMatchObject({ status, code: "OWNER_UNAVAILABLE", message: `Owner request failed: ${path}` });
});
