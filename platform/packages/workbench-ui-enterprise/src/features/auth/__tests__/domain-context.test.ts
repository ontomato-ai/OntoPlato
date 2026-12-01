import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  getToken,
  removeToken,
  setApiKey,
  setToken,
  setUserInfo,
} from "@enterprise/platform-auth-enterprise";
import { nodeApiGet } from "@ontomato/workbench-ui";
import { installWorkbenchI18n } from "@ontomato/workbench-ui/i18n";
import { installAuthHost } from "@ontomato/workbench-ui/utils/auth";
import { enterpriseAuthHost } from "../../../auth-host";
import { enterpriseLanguage } from "../../../language";

// 工作台请求在调用时读已装配的宿主与语言，按企业入口装配；登录签发与校验的约定在平台认证包里另有用例。
installAuthHost(enterpriseAuthHost);

function pending() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => (resolve = done));
  return { promise, resolve };
}

describe("workbench request domain context", () => {
  beforeEach(() => {
    localStorage.clear();
    installWorkbenchI18n(enterpriseLanguage());
    vi.spyOn(window.location, "replace").mockImplementation(() => {});
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("keeps HTTP identity credential-only with token precedence", async () => {
    const fetchMock = vi
      .fn()
      .mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ success: true }))));
    vi.stubGlobal("fetch", fetchMock);

    setUserInfo({ userId: "user-a", domainId: "domain-a" });
    setToken("token-a");
    setApiKey("api-key-a");
    await nodeApiGet("/probe");
    const headers = fetchMock.mock.calls[0]?.[1]?.headers;
    expect(headers).toMatchObject({ tk: "token-a" });
    expect(headers).not.toHaveProperty("x-api-key");
    expect(headers).not.toHaveProperty("x-domain-id");
    expect(headers).not.toHaveProperty("x-user-id");
    expect(headers).not.toHaveProperty("x-owner-id");
    expect(headers).not.toHaveProperty("x-user-name");

    removeToken();
    await nodeApiGet("/probe");
    expect(fetchMock.mock.calls[1]?.[1]?.headers).toMatchObject({ "x-api-key": "api-key-a" });
    expect(fetchMock.mock.calls[1]?.[1]?.headers).not.toHaveProperty("tk");
  });

  it("ignores an old request's unauthorized response after another domain login", async () => {
    const old = pending();
    vi.stubGlobal("fetch", vi.fn(() => old.promise));
    setToken("token-a");
    const response = nodeApiGet("/threads");
    setToken("token-b");
    old.resolve(new Response(null, { status: 401 }));
    await expect(response).rejects.toThrow();
    expect(getToken()).toBe("token-b");
    expect(window.location.replace).not.toHaveBeenCalled();
  });

  it("does not deliver successful data after its request credential changes", async () => {
    const old = pending();
    vi.stubGlobal("fetch", vi.fn(() => old.promise));
    setToken("token-a");
    const response = nodeApiGet("/analysis-tasks");
    setToken("token-b");
    old.resolve(new Response(JSON.stringify({ data: [{ id: "domain-a-task" }] })));
    await expect(response).rejects.toMatchObject({ name: "AbortError" });
  });
});
