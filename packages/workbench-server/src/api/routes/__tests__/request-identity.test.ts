import type { NextFunction, Response } from "express";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { authenticate } from "../../../identity/authenticate";
import { requireDeploymentMaintenance } from "../component-packages";
import { resetLocale } from "../../../i18n";
import { expectComponentPackageMaintenance } from "../../../__tests__/fixtures/component-packages";
import { context } from "../../utils/agent-host";
import type { AuthenticatedRequest } from "../../../utils/request-identity";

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

beforeEach(() => resetLocale());
afterEach(() => {
  vi.unstubAllGlobals();
  resetLocale();
});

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
    await expectComponentPackageMaintenance({ authenticate, requireDeploymentMaintenance }, { tk: "deployment-admin" }, [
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
        membershipId: "M1", membershipSeq: 1,
        domainName: "研发 A 组",
      },
      { id: "api-user", loginCode: "api-user", roles: [], domainId: "domain-b", membershipId: "M2", membershipSeq: 2 },
    ];
    const fetchMock = vi.fn(async () => Response.json({ success: true, data: users.shift() }));
    vi.stubGlobal("fetch", fetchMock);

    const token = await run({
      tk: "valid-token",
      "x-user-id": "forged",
      "x-domain-id": "forged",
      "x-membership-id": "forged",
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
    expect(context(token.req).owner).toEqual({ userId: "trusted-user", domainId: "domain-a", membershipId: "M1", membershipSeq: 1 });
    expect(context(apiKey.req).owner).toEqual({ userId: "api-user", domainId: "domain-b", membershipId: "M2", membershipSeq: 2 });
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

  it("maps missing/rejected credentials to 401 and dependency failure to 502 with localized errors", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);

    const missing = await run({});
    expect(missing.status).toHaveBeenCalledWith(401);
    expect(missing.json).toHaveBeenCalledWith(
      expect.objectContaining({
        success: false,
        error: expect.objectContaining({ code: "AUTH_REQUIRED", message: "Unauthorized: missing valid token" }),
      })
    );
    expect(fetchMock).not.toHaveBeenCalled();

    const missingZh = await run({ "accept-language": "zh-CN" });
    expect(missingZh.status).toHaveBeenCalledWith(401);
    expect(missingZh.json).toHaveBeenCalledWith(
      expect.objectContaining({
        success: false,
        error: expect.objectContaining({ code: "AUTH_REQUIRED", message: "未授权访问，缺少有效令牌" }),
      })
    );

    const rejected = await run({ tk: "expired" });
    expect(rejected.status).toHaveBeenCalledWith(401);
    expect(rejected.json).toHaveBeenCalledWith(
      expect.objectContaining({
        success: false,
        error: expect.objectContaining({ code: "AUTH_INVALID", message: "Invalid or expired credentials" }),
      })
    );

    fetchMock.mockRejectedValue(new Error("offline"));
    const unavailable = await run({ tk: "valid" });
    expect(unavailable.status).toHaveBeenCalledWith(502);
    expect(unavailable.json).toHaveBeenCalledWith(
      expect.objectContaining({
        success: false,
        error: expect.objectContaining({ code: "AUTH_UPSTREAM_UNAVAILABLE", message: "Authentication service temporarily unavailable" }),
      })
    );
  });

  it("resolves request locale from Accept-Language with English fallback", async () => {
    const fetchMock = vi.fn(async () => Response.json({
      success: true,
      data: { id: "u1", userName: "User", roles: [], domainId: "domain-a" },
    }));
    vi.stubGlobal("fetch", fetchMock);

    const noHeader = await run({ tk: "valid" });
    expect(noHeader.req.locale).toBe("en");

    const enUs = await run({ tk: "valid", "accept-language": "en-US,en;q=0.9" });
    expect(enUs.req.locale).toBe("en");

    const zhHk = await run({ tk: "valid", "accept-language": "zh-HK,zh;q=0.9" });
    expect(zhHk.req.locale).toBe("zh-TW");

    const zhCn = await run({ tk: "valid", "accept-language": "zh-CN,zh;q=0.9" });
    expect(zhCn.req.locale).toBe("zh-CN");
  });
});
