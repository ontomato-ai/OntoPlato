import { beforeEach, expect, it, vi } from "vitest";
import { productPanelReadResponseSchema } from "@ontomato/contracts/panel-host";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";

const mocks = vi.hoisted(() => ({ post: vi.fn(), headers: vi.fn((...args: unknown[]) => args[4] ?? {}) }));
vi.mock("../../product-governance/service-authentication", async original => ({
  ...await original<typeof import("../../product-governance/service-authentication")>(),
  productGovernanceServiceHeaders: vi.fn(() => ({})),
}));
vi.mock("../../../utils/backend-client", () => ({
  backendPost: mocks.post,
  buildBackendHeaders: mocks.headers,
}));

const viewer = { userId: "reader", domainId: "tenant" };
const source = { kind: "registered" as const, applicationId: "app", useId: "use" };
const registration = { panelId: "panel", framePanelId: null, inputs: {} };
const read = {
  source, registration, uses: [],
  call: { type: "platform:ObjectType", name: "options", parameters: {} },
};

beforeEach(() => {
  vi.clearAllMocks();
});

it("sends each identical read item once and expands its result back to every placement", async () => {
  const { readViaJava } = await import("../java-panel-reads");
  const ready = { status: "ready", payload: [{ className: "Customer" }] };
  mocks.post.mockResolvedValueOnce({ text: JSON.stringify({ viewer, results: [ready] }) });

  await expect(readViaJava(viewer, [read, read], { token: "token" })).resolves.toEqual({
    viewer, results: [ready, ready],
  });
  expect(mocks.post.mock.calls[0][2].reads).toHaveLength(1);
});

it("keeps otherwise identical reads separate when their USE admissions differ", async () => {
  const { readViaJava } = await import("../java-panel-reads");
  const ready = { status: "ready", payload: [] };
  mocks.post.mockResolvedValueOnce({ text: JSON.stringify({ viewer, results: [ready, ready] }) });
  const admitted = {
    ...read,
    uses: [{ target: { kind: "PROJECTION" as const, id: "projection", domainId: "tenant" }, ownerFacts: { ownerId: "author", state: "PUBLISHED" as const } }],
  };

  await readViaJava(viewer, [read, admitted], { token: "token" });
  expect(mocks.post.mock.calls[0][2].reads).toHaveLength(2);
});

it("reuses equal row-operation sets and keeps different sets separate", async () => {
  const { readViaJava } = await import("../java-panel-reads");
  const ready = { status: "ready", payload: [] };
  const operationRead = (refs: string[]) => ({ ...read, call: { ...read.call, rowOperations: refs } });
  mocks.post.mockResolvedValueOnce({ text: JSON.stringify({ viewer, results: [ready] }) });

  await expect(readViaJava(viewer, [operationRead(["roles.delete"]), operationRead(["roles.delete"])], { token: "token" })).resolves.toEqual({
    viewer, results: [ready, ready],
  });
  expect(mocks.post.mock.calls[0][2].reads).toHaveLength(1);
  expect(mocks.post.mock.calls[0][2].reads[0].call.rowOperations).toEqual(["roles.delete"]);

  mocks.post.mockResolvedValueOnce({ text: JSON.stringify({ viewer, results: [ready, ready] }) });
  await readViaJava(viewer, [operationRead(["roles.delete"]), operationRead(["roles.other"])], { token: "token" });
  expect(mocks.post.mock.calls[1][2].reads).toHaveLength(2);
});

it("preserves safe refusal params through Java schemas and the strict browser read response", async () => {
  const { admitEntryViaJava, locateViaJava, readViaJava } = await import("../java-panel-reads");
  const { readyPayload, RegisteredDataReadFailure } = await import("../registered-data-read");
  const params = { objectKind: "PANEL", objectKindLabel: "Panel", verb: "USE", verbLabel: "Use" };
  const code = "OBJECT_FORBIDDEN";
  const message = "The panel cannot be used";
  const credentials = { token: "token" };
  const ref = { applicationId: "app", useId: "use" };
  const admission = { viewer, status: "forbidden", code, reason: message, params };
  const located = { kind: "error", status: 403, code, error: message, params };
  const forbidden = { status: "forbidden", code, error: message, params };
  mocks.post
    .mockResolvedValueOnce({ text: JSON.stringify(admission) })
    .mockResolvedValueOnce({ text: JSON.stringify({ viewer, entries: [located] }) })
    .mockResolvedValueOnce({ text: JSON.stringify({ viewer, results: [forbidden] }) });

  await expect(admitEntryViaJava(ref, credentials)).resolves.toEqual(admission);
  await expect(locateViaJava([ref], credentials)).resolves.toEqual({ viewer, entries: [located] });
  const { results } = await readViaJava(viewer, [read], credentials);
  expect(results).toEqual([forbidden]);
  const error = { code, message, params };
  const refusal = { status: "forbidden", reason: message, error };
  let failure: unknown;
  try {
    readyPayload(results[0]);
  } catch (caught) {
    failure = caught;
  }
  expect(failure).toBeInstanceOf(RegisteredDataReadFailure);
  expect(failure).toMatchObject({ status: 403, code, params, problem: error, response: refusal });
  expect(productPanelReadResponseSchema.parse(refusal)).toEqual(refusal);
});

it.each(["CREDENTIAL_SCOPE", "UPSTREAM_ACCESS_DENIED"])("preserves Java %s without params in one-shot and continuous responses", async code => {
  const { readViaJava } = await import("../java-panel-reads");
  const { continuousErrorResponse, readyPayload } = await import("../registered-data-read");
  const message = "Owner refused the read";
  mocks.post.mockResolvedValueOnce({ text: JSON.stringify({
    viewer, results: [{ status: "forbidden", code, error: message }],
  }) });

  const { results } = await readViaJava(viewer, [read], { token: "token" });
  const response = { status: "forbidden", reason: message, error: { code, message } };
  expect(() => readyPayload(results[0])).toThrow(expect.objectContaining({ response }));
  const { HttpError } = await import("../../../utils/errors");
  expect(continuousErrorResponse(new HttpError(403, message, code, undefined, { source: "java" }))).toEqual(response);
  expect(continuousErrorResponse(new HttpError(403, message, "LOCAL_DENIAL"))).toEqual({ status: "forbidden", reason: message });
});

it("forwards caller-scope and agent-execution narrowing headers on admitEntryViaJava just like readViaJava", async () => {
  const { admitEntryViaJava, readViaJava } = await import("../java-panel-reads");
  const credentials = {
    token: "token",
    headers: {
      "X-Ontomato-Retrieval-Caller-Id": "caller-narrow-1",
      [AGENT_EXECUTION_HEADER]: "exec-narrow-1",
    },
  };
  mocks.post.mockResolvedValueOnce({ text: JSON.stringify({ viewer, status: "ready" }) });
  mocks.post.mockResolvedValueOnce({ text: JSON.stringify({ viewer, results: [{ status: "ready", payload: [] }] }) });

  await admitEntryViaJava({ applicationId: "app", useId: "use" }, credentials);
  await readViaJava(viewer, [read], credentials);

  const admitHeaders = mocks.headers.mock.calls[0]?.[4];
  const readHeaders = mocks.headers.mock.calls[1]?.[4];
  expect(admitHeaders).toEqual({
    "X-Ontomato-Retrieval-Caller-Id": "caller-narrow-1",
    [AGENT_EXECUTION_HEADER]: "exec-narrow-1",
  });
  expect(admitHeaders).toEqual(readHeaders);
  expect(mocks.post.mock.calls[0]?.[3]?.headers).toEqual(admitHeaders);
});
