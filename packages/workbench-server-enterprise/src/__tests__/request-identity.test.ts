import type { NextFunction, Response } from "express";
import { afterEach, describe, expect, it, vi } from "vitest";
import { authenticate } from "../authenticate";
import { enterpriseIdentity } from "../identity";
import { expectComponentPackageMaintenance } from "@ontomato/workbench-server/__tests__/fixtures/component-packages";
import type { AuthenticatedRequest } from "@ontomato/workbench-server/utils/request-identity";

function makeRequest(headers: Record<string, string> = {}): AuthenticatedRequest {
  return {
    headers,
    query: { userId: "query-user", domainId: "query-domain" },
    body: { userId: "body-user", domainId: "body-domain" },
    path: "/protected",
    header(name: string) {
      return String(headers[name.toLowerCase()] || "");
    },
  } as unknown as AuthenticatedRequest;
}

function makeResponse() {
  const json = vi.fn();
  const status = vi.fn(() => ({ json }));
  return { response: { status } as unknown as Response, status, json };
}

async function run(headers: Record<string, string>) {
  const req = makeRequest(headers);
  const output = makeResponse();
  const next = vi.fn();
  await authenticate(req, output.response, next as unknown as NextFunction);
  return { req, next, ...output };
}

afterEach(() => void vi.unstubAllGlobals());

describe("trusted request identity", () => {
  it("installs a component package only as a verified super admin outside a domain", async () => {
    const users = {
      "domain-admin": { id: "admin", roles: ["admin"], domainId: "domain-a" },
      "inside-domain": { id: "superAdmin", roles: ["superAdmin"], domainId: "domain-a" },
      "deployment-admin": { id: "superAdmin", roles: ["superAdmin"] },
    };
    const request = globalThis.fetch;
    vi.stubGlobal("fetch", async (...args: Parameters<typeof fetch>) => {
      const [url, options] = args;
      if (typeof url !== "string" || !url.endsWith("/sso/verify")) return request(...args);
      const { tk } = JSON.parse(String(options?.body)) as { tk: keyof typeof users };
      return Response.json({ success: true, data: users[tk] });
    });
    await expectComponentPackageMaintenance(enterpriseIdentity, { tk: "deployment-admin" }, [
      { tk: "domain-admin", "x-user-id": "superAdmin" },
      { tk: "inside-domain" },
    ]);
  });

  it("derives token and API-key identities from DataRAG only", async () => {
    const users = [
      {
        id: "trusted-user",
        userName: "Trusted User",
        roles: ["admin"],
        domainId: "domain-a",
        domainName: "研发 A 组",
      },
      { id: "api-user", loginCode: "api-user", roles: [], domainId: "domain-b" },
    ];
    const fetchMock = vi.fn(async () => Response.json({ success: true, data: users.shift() }));
    vi.stubGlobal("fetch", fetchMock);

    const token = await run({
      tk: "valid-token",
      "x-user-id": "forged",
      "x-domain-id": "forged",
    });
    const apiKey = await run({ "x-api-key": "valid-api-key", "x-domain-id": "forged" });

    expect(token.next).toHaveBeenCalledOnce();
    expect(token.req).toMatchObject({
      userId: "trusted-user",
      userName: "Trusted User",
      roles: ["admin"],
      domainId: "domain-a",
      domainName: "研发 A 组",
    });
    expect(apiKey.req.userId).toBe("api-user");
    expect(apiKey.req.domainId).toBe("domain-b");
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      expect.stringMatching(/\/sso\/verify$/),
      expect.objectContaining({ body: JSON.stringify({ tk: "valid-token" }) })
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      expect.stringMatching(/\/sso\/verifyByApiKey$/),
      expect.objectContaining({ body: JSON.stringify({ tk: "valid-api-key" }) })
    );
  });

  it("maps missing/rejected credentials to 401 and dependency failure to 502", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);

    const missing = await run({});
    expect(missing.status).toHaveBeenCalledWith(401);
    expect(missing.json).toHaveBeenCalledWith(expect.objectContaining({ code: "AUTH_REQUIRED" }));
    expect(fetchMock).not.toHaveBeenCalled();

    const rejected = await run({ tk: "expired" });
    expect(rejected.status).toHaveBeenCalledWith(401);
    expect(rejected.json).toHaveBeenCalledWith(expect.objectContaining({ code: "AUTH_INVALID" }));

    fetchMock.mockRejectedValue(new Error("offline"));
    const unavailable = await run({ tk: "valid" });
    expect(unavailable.status).toHaveBeenCalledWith(502);
    expect(unavailable.json).toHaveBeenCalledWith(
      expect.objectContaining({ code: "AUTH_UPSTREAM_UNAVAILABLE" })
    );
  });
});
