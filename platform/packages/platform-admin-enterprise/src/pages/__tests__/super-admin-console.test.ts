// @vitest-environment node
// 原仓只有 *.component.test.ts 跑在 happy-dom，本用例原在 node 环境（会把 window 替换为空对象）。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { isSuperAdmin, setUserInfo } from "@enterprise/platform-auth-enterprise";
import { buildDomainSaveRequest, enterprisePlatformApi } from "../../api";
import { isDomainDeleteConfirmed } from "../delete-confirm";

describe("super admin console", () => {
  let storage: Map<string, string>;
  beforeEach(() => {
    storage = new Map();
    vi.stubGlobal("window", {});
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
      removeItem: (key: string) => storage.delete(key),
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("recognizes the platform admin from the stored login roles", () => {
    expect(isSuperAdmin()).toBe(false);
    setUserInfo({ userId: "admin-a", domainId: "domain-a", roles: ["admin"] });
    expect(isSuperAdmin()).toBe(false);
    setUserInfo({ userId: "admin-a", domainId: "domain-a", roles: ["superAdmin"] });
    expect(isSuperAdmin()).toBe(false);
    setUserInfo({ userId: "superAdmin", roles: ["superAdmin"] });
    expect(isSuperAdmin()).toBe(true);
  });

  it("blocks domain deletion until the typed name matches the target", () => {
    expect(isDomainDeleteConfirmed("", "prod")).toBe(false);
    expect(isDomainDeleteConfirmed("pro", "prod")).toBe(false);
    expect(isDomainDeleteConfirmed("Prod", "prod")).toBe(false);
    expect(isDomainDeleteConfirmed(" prod ", "prod")).toBe(true);
    expect(isDomainDeleteConfirmed("", "")).toBe(false);
  });

  it("edits a domain by name and description only, never by identity", () => {
    expect(
      buildDomainSaveRequest({
        editingId: "domain-a",
        name: "新域名",
        description: "新描述",
        adminLoginCode: "",
        adminPassword: "ignored-on-update",
      })
    ).toEqual({
      path: "/domain/update",
      body: { domainId: "domain-a", domainName: "新域名", domainDesc: "新描述" },
    });
  });

  it("includes adminLoginCode and encrypted adminPassword when creating a domain", () => {
    expect(
      buildDomainSaveRequest({
        editingId: "",
        name: "业务域",
        description: "说明",
        adminLoginCode: "biz-admin",
        adminPassword: "encrypted-password",
      })
    ).toEqual({
      path: "/domain/create",
      body: {
        adminLoginCode: "biz-admin",
        adminPassword: "encrypted-password",
        domainName: "业务域",
        domainDesc: "说明",
      },
    });
  });

  it("routes identity-plugin operations through the platform endpoints with encoded plugin ids", () => {
    const client = { get: vi.fn(), post: vi.fn() };
    const api = enterprisePlatformApi(client as never);
    const pluginId = "campus cas/边缘";
    const encoded = encodeURIComponent(pluginId);

    api.listIdentityPlugins();
    api.refreshIdentityPlugin(pluginId);
    api.previewIdentityPluginDirectory(pluginId);
    api.syncIdentityPluginDirectory(pluginId);
    api.listIdentityPluginDirectoryRuns(pluginId);

    expect(client.get).toHaveBeenNthCalledWith(1, "/platform/identity-plugins");
    expect(client.post).toHaveBeenNthCalledWith(1, `/platform/identity-plugins/${encoded}/refresh`);
    expect(client.post).toHaveBeenNthCalledWith(2, `/platform/identity-plugins/${encoded}/directory/preview`);
    expect(client.post).toHaveBeenNthCalledWith(3, `/platform/identity-plugins/${encoded}/directory/sync`);
    expect(client.get).toHaveBeenNthCalledWith(2, `/platform/identity-plugins/${encoded}/directory/runs?limit=20`);
  });
});
