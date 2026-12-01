import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// 宿主只取词条函数与 API 根；请求函数不在这些用例中调用。部署根为 /wenshu/。
vi.mock("@ontomato/workbench-ui", () => ({
  workbenchI18n: () => ({ global: { t: (key: string) => key } }),
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiUrl: () => "/wenshu/api",
  nodeApiGet: vi.fn(),
}));

const { enterpriseAuthHost } = await import("../auth-host");

const TOKEN_KEY = "data_agent_token";
const API_KEY = "data_agent_apikey";
const replace = vi.fn();

describe("企业认证宿主的 401", () => {
  beforeEach(() => {
    localStorage.clear();
    window.history.replaceState(null, "", "/wenshu/#/admin/audit-log?page=2");
    replace.mockReset();
    vi.spyOn(window.location, "reload").mockImplementation(() => {});
    vi.spyOn(window.location, "replace").mockImplementation(replace);
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("401 且请求时凭据仍是当前凭据：清认证并整页去统一登录页，回跳原地址，抛会话过期", () => {
    localStorage.setItem(TOKEN_KEY, "tok");
    const error = enterpriseAuthHost.responseStatusError(401, "tok");
    expect(error?.message).toBe("user.sessionExpired");
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull();
    const target = new URL(window.location.href);
    expect(target.pathname).toBe("/wenshu/");
    expect(new URLSearchParams(target.hash.split("?")[1]).get("redirect")).toBe("/wenshu/#/admin/audit-log?page=2");
  });

  it("旧凭据请求迟到的 401：不清新登录态、不跳转，仍抛会话过期", () => {
    localStorage.setItem(TOKEN_KEY, "new");
    const error = enterpriseAuthHost.responseStatusError(401, "old");
    expect(error?.message).toBe("user.sessionExpired");
    expect(localStorage.getItem(TOKEN_KEY)).toBe("new");
    expect(replace).not.toHaveBeenCalled();
  });

  it("仅 API Key 会话同样按请求时凭据比较", () => {
    localStorage.setItem(API_KEY, "key");
    enterpriseAuthHost.responseStatusError(401, "key");
    expect(localStorage.getItem(API_KEY)).toBeNull();
  });

  it("其他状态交通用错误", () => {
    localStorage.setItem(TOKEN_KEY, "tok");
    expect(enterpriseAuthHost.responseStatusError(402, "tok")).toBeNull();
    expect(enterpriseAuthHost.responseStatusError(500, null)).toBeNull();
    expect(localStorage.getItem(TOKEN_KEY)).toBe("tok");
  });
});
