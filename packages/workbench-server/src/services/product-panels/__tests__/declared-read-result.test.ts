import { METRIC_VIEW, FUNCTION, TEST_METRIC_VIEW, TEST_EXECUTE_METRIC_VIEW } from "@ontomato/contracts/platform-object-types";
import { panelReadOperationInputSchema, panelReadOperationJsonResultSchema } from "@ontomato/contracts/panel-operations";
import { describe, expect, it, vi } from "vitest";
import { cachedZodToRuntimeJsonSchema } from "../../../utils/zod-json-schema";
import { declaredServerOperation } from "../declared-operation-executor";
import type { DeclaredOperation } from "../owner-operation";

const actor = { owner: { domainId: "d", userId: "reader" }, credentials: { locale: "en" } };
const target = { kind: "object", objectType: METRIC_VIEW, primaryKey: "metric-1" } as const;
const draft = { kind: "draft", id: "example" } as const;
const input = { draft: { name: "Orders" }, parameters: { period: "month" }, bindingId: "saved" };

function metricTrial(kind: "markdown" | "json") {
  const declaration: DeclaredOperation = {
    id: kind === "markdown" ? TEST_METRIC_VIEW : TEST_EXECUTE_METRIC_VIEW,
    objectType: METRIC_VIEW,
    labelKey: "metricTrial",
    kind: "action",
    effect: "read",
    target: { source: "draft" },
    readTarget: "optionalFormTarget",
    batch: false,
    requiredManagement: [],
    inputSchema: cachedZodToRuntimeJsonSchema(panelReadOperationInputSchema),
    resultSchema: cachedZodToRuntimeJsonSchema(panelReadOperationJsonResultSchema.options[kind === "markdown" ? 0 : 1]),
    request: {
      path: kind === "markdown" ? "/metricView/panel/test" : "/metricView/panel/testExecute",
      body: "call",
      response: "ownerReceipt",
    },
  };
  const operation = declaredServerOperation(declaration, {
    operations: [declaration],
    text: (_, key) => key,
  });
  if (operation.effect !== "read") throw new Error("The trial must be a read operation");
  return operation;
}

function readHost(response: Response) {
  return { initiator: actor, executor: actor, locale: "en", request: vi.fn().mockResolvedValue(response), requestWorkbench: vi.fn() };
}

describe("declared MetricView read results", () => {
  it.each([
    { kind: "markdown", markdown: "| Orders |\n| --- |\n| 42 |" },
    { kind: "json", value: [{ orders: 42 }], truncation: { rowLimit: 1, hint: "Fixture row limit" } },
  ] as const)("passes through an owner $kind receipt", async (data) => {
    const operation = metricTrial(data.kind);
    const host = readHost(Response.json({ kind: "success", data }));
    await expect(operation.execute(host, { target: draft, input })).resolves.toEqual(data);
    expect(JSON.parse(host.request.mock.calls[0][1].body)).toEqual({ target: draft, input });
  });

  it("accepts the optional draft and the selected owner type", () => {
    const { targetSchema } = metricTrial("json");
    expect(targetSchema.parse(undefined)).toBeUndefined();
    expect(targetSchema.parse(draft)).toEqual(draft);
    expect(targetSchema.parse(target)).toEqual(target);
    expect(targetSchema.safeParse(null).success).toBe(false);
    expect(targetSchema.safeParse({ ...target, objectType: FUNCTION }).success).toBe(false);
  });

  it.each([
    { status: 422, body: { kind: "refusal", code: "PREVIEW_WRITE_FORBIDDEN", message: "The draft requests a write" }, expectedStatus: 422 },
    { status: 200, body: { kind: "failure", code: "METRIC_VIEW_TEST_EXECUTE_REFUSED", message: "Fixture refusal" }, expectedStatus: 422 },
    { status: 502, body: { kind: "failure", code: "INVALID_TEST_REPORT", message: "Malformed report" }, expectedStatus: 502 },
  ])("preserves a negative owner receipt with code $body.code", async ({ status, body, expectedStatus }) => {
    const host = readHost(Response.json(body, { status }));
    await expect(metricTrial("json").execute(host, { target, input }))
      .rejects.toMatchObject({ status: expectedStatus, code: body.code, message: body.message });
  });

  it("preserves non-receipt 403 and 5xx HTTP errors for a metric trial", async () => {
    const operation = metricTrial("json");
    const rejected = readHost(new Response(null, { status: 403 }));
    await expect(operation.execute(rejected, { target, input })).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

    const unavailable = readHost(Response.json({ error: { code: "DEPENDENCY_FAILED", message: "Fixture" } }, { status: 502 }));
    await expect(operation.execute(unavailable, { target, input })).rejects.toMatchObject({ status: 502, code: "OWNER_UNAVAILABLE" });
  });
});
