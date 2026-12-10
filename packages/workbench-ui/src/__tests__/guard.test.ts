import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { h } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";

// 菜单配置读取公共命名菜单常量，取真实值；部署根为 /wenshu/。
vi.mock("@ontomato/workbench-ui", async (importOriginal) => {
  const { workbenchPermissions, workbenchPermissionGroups } =
    await importOriginal<typeof import("@ontomato/workbench-ui")>();
  return {
    workbenchPermissions,
    workbenchPermissionGroups,
    workbenchI18n: () => ({ global: { t: (key: string) => key } }),
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiUrl: () => "/wenshu/api",
    nodeApiGet: vi.fn(),
  };
});
window.__APP_CONFIG__ = { API_BASE: "/wenshu/api" };
const { apiGet } = await import("@ontomato/workbench-ui");

const { installWorkbenchGuards } = await import("../router/guard");

const page = { render: () => h("div") };
const replace = vi.fn();

function workbenchRouter() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/home", component: page },
      { path: "/applications/:applicationId/:panelPath(.*)?", component: page },
      { path: "/login", name: "Login", component: page },
      { path: "/super-admin", name: "SuperAdmin", component: page },
      { path: "/agents/chat", name: "Chat", component: page, meta: { requiresAuth: true } },
      { path: "/workspace", name: "PersonalWorkspace", component: page, meta: { requiresAuth: true } },
      {
        path: "/observe",
        component: { render: () => h(RouterView) },
        meta: { requiresAuth: true },
        children: [
          { path: "diagnosis", component: page },
          { path: "turn", component: page },
        ],
      },
    ],
  });
  installWorkbenchGuards(router);
  return router;
}

describe("工作台导航守卫", () => {
  beforeEach(() => {
    localStorage.clear();
    window.history.replaceState(null, "", "/wenshu/");
    replace.mockReset();
    vi.spyOn(window.location, "reload").mockImplementation(() => {});
    vi.spyOn(window.location, "replace").mockImplementation(replace);
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("未登录进入对话或质量诊断页：整页去管理器统一登录页，带工作台完整地址回跳，工作台不渲染目标页", async () => {
    const router = workbenchRouter();
    await router.push("/observe/turn?page=2");
    expect(router.currentRoute.value.path).toBe("/login");
    expect(router.currentRoute.value.query.redirect).toBe("/wenshu/#/observe/turn?page=2");
    const chat = workbenchRouter();
    await chat.push("/agents/chat");
    expect(chat.currentRoute.value.query.redirect).toBe("/wenshu/#/agents/chat");
    const panelApp = workbenchRouter();
    await panelApp.push("/applications/app-m4-object-types/objects?standalone=1");
    expect(panelApp.currentRoute.value.path).toBe("/login");
    expect(panelApp.currentRoute.value.query.redirect).toBe(
      "/wenshu/#/applications/app-m4-object-types/objects?standalone=1"
    );
  });

  it("地址里的 apiKey 在无凭据时保存并作为本次登录", async () => {
    const router = workbenchRouter();
    await router.push("/observe/turn?apiKey=key");
    expect(localStorage.getItem("data_agent_apikey")).toBe("key");
    expect(window.location.hash).toBe("#/observe/turn");
    expect(window.location.reload).toHaveBeenCalledOnce();
  });

  it("工作台登录守卫允许有效会话继续到运维入口裁决", async () => {
    localStorage.setItem("data_agent_token", "tok");
    const denied = workbenchRouter();
    await denied.push("/observe/turn");
    expect(denied.currentRoute.value.fullPath).toBe("/observe/turn");
  });

  it("工作台登录守卫不根据旧菜单结果改变入口路由", async () => {
    localStorage.setItem("data_agent_token", "tok");
    const router = workbenchRouter();
    await router.push("/observe/turn");
    expect(router.currentRoute.value.path).toBe("/observe/turn");
    expect(apiGet).not.toHaveBeenCalled();
  });

  it("superAdmin 不使用工作台：任何页面都整页去管理器超管页", async () => {
    localStorage.setItem("data_agent_token", "tok");
    localStorage.setItem("data_agent_user", JSON.stringify({ userId: "superAdmin", roles: ["superAdmin"] }));
    for (const path of ["/agents/chat", "/observe/diagnosis", "/observe/turn"]) {
      replace.mockReset();
      const router = workbenchRouter();
      await router.push(path);
      expect(router.currentRoute.value.path).toBe("/super-admin");
    }
  });
});
