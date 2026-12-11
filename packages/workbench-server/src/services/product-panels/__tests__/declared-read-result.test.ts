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
const fallbackMessage = "The owner refused the trial";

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
      response: "readResult",
      failureCode: kind === "markdown" ? "METRIC_VIEW_TEST_REFUSED" : "METRIC_VIEW_TEST_EXECUTE_REFUSED",
      failureKey: "panels.metricView.trialRefused",
    },
  };
  const operation = declaredServerOperation(declaration, {
    operations: [declaration],
    text: (_, key) => key === declaration.request?.failureKey ? fallbackMessage : key,
  }, {});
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
  ] as const)("passes through an owner $kind result", async (data) => {
    const operation = metricTrial(data.kind);
    const host = readHost(Response.json({ success: true, data }));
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
    { code: "PREVIEW_WRITE_FORBIDDEN", message: "The draft requests a write", expectedCode: "PREVIEW_WRITE_FORBIDDEN", expectedMessage: "The draft requests a write" },
    { code: "METRIC_VIEW_NOT_EXECUTABLE", message: undefined, expectedCode: "METRIC_VIEW_NOT_EXECUTABLE", expectedMessage: fallbackMessage },
    { code: undefined, message: "Fixture refusal", expectedCode: "METRIC_VIEW_TEST_EXECUTE_REFUSED", expectedMessage: "Fixture refusal" },
    { code: undefined, message: undefined, expectedCode: "METRIC_VIEW_TEST_EXECUTE_REFUSED", expectedMessage: fallbackMessage },
  ])("preserves a negative success-status envelope with code $expectedCode", async ({ code, message, expectedCode, expectedMessage }) => {
    const host = readHost(Response.json({ success: false, code, message }));
    await expect(metricTrial("json").execute(host, { target, input }))
      .rejects.toMatchObject({ status: 422, code: expectedCode, message: expectedMessage });
  });

  it("keeps the legacy HTTP errors for a metric trial", async () => {
    const operation = metricTrial("json");
    const rejected = readHost(new Response(null, { status: 403 }));
    await expect(operation.execute(rejected, { target, input })).rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

    const unavailable = readHost(Response.json({ error: { code: "DEPENDENCY_FAILED", message: "Fixture" } }, { status: 502 }));
    await expect(operation.execute(unavailable, { target, input })).rejects.toMatchObject({ status: 502, code: "OWNER_UNAVAILABLE" });
  });
});
