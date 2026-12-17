import type { Request, Response } from "express";
import { beforeEach, expect, it, vi } from "vitest";
import { APPLICATION_SHARE_HEADER } from "@ontomato/contracts/application-share-links";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({ post: vi.fn(), open: vi.fn() }));
vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(),
  backendPost: mocks.post,
}));
vi.mock("../../../services/product-governance/service-authentication", async original => ({
  ...await original<typeof import("../../../services/product-governance/service-authentication")>(),
  productGovernanceServiceHeaders: () => ({ "X-Ontomato-Query-Service-Token": "workbench" }),
}));
vi.mock("../../../services/product-panels/open-entry", () => ({ openApplicationDefinitions: mocks.open }));

import { createApplicationShareRouter } from "../application-share-links";

const router = createApplicationShareRouter((_req, _res, next) => next());
const shareToken = "A".repeat(43);
const source = { kind: "registered", applicationId: "app-shared", useId: "use-start" };
const read = { source, memberPath: [{ member: "list" }], inputs: {} };

function call(method: string, path: string, body?: unknown, headers: Record<string, string> = { [APPLICATION_SHARE_HEADER]: shareToken }) {
  return new Promise<{ status: number; body: unknown }>((resolve, reject) => {
    let status = 200;
    const res = {
      locals: {},
      status(code: number) { status = code; return this; },
      json(value: unknown) { resolve({ status, body: value }); return this; },
    } as Response;
    const req = {
      method, url: path, path, query: {}, body, headers, res,
      header(name: string) { return headers[name]; },
    } as unknown as Request;
    router(req, res, error => {
      if (error instanceof HttpError) {
        resolve({ status: error.status, body: { error: { code: error.code } } });
      } else {
        reject(error ?? new Error("No matching share route"));
      }
    });
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.post.mockResolvedValue({ text: JSON.stringify({ applicationId: "app-shared", startAddress: "/applications/app-shared" }) });
});

it("only counts the external request once and maps the owner's limit to 429", async () => {
  mocks.post.mockRejectedValueOnce(new HttpError(429, "Limit reached"));
  expect(await call("GET", "/open")).toEqual({ status: 429, body: { error: { code: "SHARE_RATE_LIMITED" } } });
  expect(mocks.post).toHaveBeenCalledTimes(1);
  expect(mocks.post).toHaveBeenCalledWith(
    "application-share-access", expect.stringContaining("/internal/share-links/access"), {},
    expect.objectContaining({ retries: 0, headers: expect.objectContaining({ [APPLICATION_SHARE_HEADER]: shareToken }) }),
  );
  expect(mocks.open).not.toHaveBeenCalled();
});

it("rejects cross-application reads and operation reads before the registered plan runs", async () => {
  const forbidden = await call("POST", "/product-panels/read-batch", {
    reads: [{ ...read, source: { ...source, applicationId: "app-other" }, dataName: "rows" }],
  });
  expect(forbidden).toMatchObject({ status: 403, body: { error: { code: "SHARED_SOURCE_FORBIDDEN" } } });
  const operations = await call("POST", "/product-panels/read", { ...read, operations: true });
  expect(operations).toMatchObject({ status: 403, body: { error: { code: "SHARED_OPERATION_FORBIDDEN" } } });
  expect(mocks.post).toHaveBeenCalledTimes(2);
  expect(mocks.open).not.toHaveBeenCalled();
});

it("requires the dedicated share header", async () => {
  const missing = await call("GET", "/open", undefined, {});
  expect(missing).toMatchObject({ status: 401, body: { error: { code: "SHARE_UNAVAILABLE" } } });
  expect(mocks.post).not.toHaveBeenCalled();
});
