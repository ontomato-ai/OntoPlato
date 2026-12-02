import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installWorkbenchI18n } from "../i18n";

window.__APP_CONFIG__ = { API_BASE: "/wenshu/api" };
const { workbenchAuth } = await import("../utils/auth");

const TOKEN_KEY = "data_agent_token";
const API_KEY = "data_agent_apikey";
const replace = vi.fn();

describe("workbench authentication expiry", () => {
  beforeEach(() => {
    localStorage.clear();
    installWorkbenchI18n();
    window.history.replaceState(null, "", "/wenshu/#/admin/audit-log?page=2");
    replace.mockReset();
    vi.spyOn(window.location, "reload").mockImplementation(() => {});
    vi.spyOn(window.location, "replace").mockImplementation(replace);
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("401 with the request credential still current clears auth and navigates to unified login with the original address", () => {
    localStorage.setItem(TOKEN_KEY, "tok");
    const error = workbenchAuth.responseStatusError(401, "tok");
    expect(error?.message).toBe("Not logged in or session expired");
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull();
    const target = new URL(replace.mock.calls[0]?.[0] ?? window.location.href);
    expect(target.pathname).toBe("/wenshu/");
    expect(new URLSearchParams(target.hash.split("?")[1]).get("redirect")).toBe("/wenshu/#/admin/audit-log?page=2");
  });

  it("a late 401 for a replaced credential keeps the newer login and does not navigate", () => {
    localStorage.setItem(TOKEN_KEY, "new");
    const error = workbenchAuth.responseStatusError(401, "old");
    expect(error?.message).toBe("Not logged in or session expired");
    expect(localStorage.getItem(TOKEN_KEY)).toBe("new");
    expect(replace).not.toHaveBeenCalled();
  });

  it("api-key sessions compare against the credential captured by the request", () => {
    localStorage.setItem(API_KEY, "key");
    workbenchAuth.responseStatusError(401, "key");
    expect(localStorage.getItem(API_KEY)).toBeNull();
  });

  it("other statuses use the generic request error path", () => {
    localStorage.setItem(TOKEN_KEY, "tok");
    expect(workbenchAuth.responseStatusError(402, "tok")).toBeNull();
    expect(workbenchAuth.responseStatusError(500, null)).toBeNull();
    expect(localStorage.getItem(TOKEN_KEY)).toBe("tok");
  });
});
