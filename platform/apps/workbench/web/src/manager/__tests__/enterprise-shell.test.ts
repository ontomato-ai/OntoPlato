import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import { enterpriseCatalogFixture, matchEnterprisePanelApi } from "./catalog-fixture";
import { defineComponent, h } from "vue";

// 重的 Manager 页面（图谱库、Markdown）用替身；路由、布局、目录页与请求都是真代码。
vi.hoisted(() => { window.__APP_CONFIG__ = { API_BASE: "/wenshu/api" }; });

// 对象浏览器面板的 InstanceGraph 依赖 @antv/g6；外壳测试只核对路由与壳层装配，图谱画布用轻量替身避免冷加载 @antv/g6 超时。
vi.mock("../../../../../../../ontomato/packages/foundation-ui/src/graph/G6GraphCanvas.vue", async () => {
  const { defineComponent, h } = await import("vue");
  return {
    __esModule: true,
    default: defineComponent({
      name: "G6GraphCanvasDouble",
      setup(_props, { expose }) {
        expose({
          fit: async () => true,
          relayout: async () => undefined,
          zoomBy: async () => undefined,
          exportImage: async () => new Blob(),
        });
        return () => h("div", { class: "g6-graph-canvas-double" });
      },
    }),
  };
});

// 平台页面各有自己的用例；这里只核对它们挂在哪个外壳里。
vi.mock("../../../../../../../ontomato/packages/platform-admin/src/pages/SystemMonitorPage.vue", async () => {
  const { useManagerClient } = await import("../../../../../../../ontomato/packages/ontology-manager/src/context");
  return {
    __esModule: true,
    default: defineComponent({
      name: "SystemMonitorPageDouble",
      setup() {
        const client = useManagerClient();
        void client.getMetas().catch(() => undefined);
        return () => h("p", { class: "page-double" }, "SystemMonitorPage");
      },
    }),
  };
});
vi.mock("../../../../../../../ontomato/packages/platform-admin/src/pages/DataAdaptersPage.vue", () => ({
  __esModule: true,
  default: defineComponent({ name: "DataAdaptersPageDouble", setup: () => () => h("p", { class: "page-double" }, "DataAdaptersPage") }),
}));
// 会话监视另有用例；这里只核对哪些页面启动它。
const watcher = vi.hoisted(() => ({ start: vi.fn() }));
vi.mock("@enterprise/platform-auth-enterprise", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  startSessionWatcher: watcher.start,
}));

const { startPlatform } = await import("../../platform");

// 同一文件共用一个 window，生产页面只启动一次：记录页面注册的监听，重新启动前与每个用例结束时撤销。
type Listener = Parameters<EventTarget["addEventListener"]>[1];
type ListenerOptions = Parameters<EventTarget["addEventListener"]>[2];
const listeners: [EventTarget, string, Listener][] = [];
for (const target of [window, document] as EventTarget[]) {
  const add = target.addEventListener.bind(target);
  vi.spyOn(target, "addEventListener").mockImplementation(
    (type: string, listener: Listener, options?: ListenerOptions) => {
      listeners.push([target, type, listener]);
      add(type, listener, options);
    }
  );
}
function resetPage() {
  listeners.splice(0).forEach(([target, type, listener]) => target.removeEventListener(type, listener));
  (document.querySelector("#app") as (Element & { __vue_app__?: { unmount(): void } }) | null)?.__vue_app__?.unmount();
}

const replace = vi.fn();
const reload = vi.fn();
/** 平台接口替身：权限读取返回给定权限码，数据引擎接口按给定状态返回空成功。 */
const granted = { codes: [] as string[] };
/** 用户收藏的应用：侧栏只列内置应用和收藏的外部应用，其余在应用发现里。 */
let favoriteApps: string[];
let requests: { url: string; headers: Record<string, string> }[];
let statusFor: (url: string) => number;
function stubFetch() {
  vi.stubGlobal("fetch", vi.fn(async (input: string | Request, init: { method?: string; headers?: Record<string, string>; body?: string } = {}) => {
    const url = typeof input === "string" ? input : input.url;
    const method = init.method ?? (typeof input === "string" ? "GET" : input.method) ?? "GET";
    requests.push({ url, headers: init.headers ?? {} });
    const parsedUrl = new URL(url, window.location.origin);
    if (statusFor(url) === 200) {
      const batch = parsedUrl.pathname.endsWith("/product-panels/read-batch")
        ? JSON.parse(init.body ?? await (input as Request).text())
        : undefined;
      const panelResponse = matchEnterprisePanelApi(parsedUrl, method, granted.codes, batch);
      if (panelResponse) return panelResponse;
    }
    if (parsedUrl.pathname.endsWith("/api/data-query/ontology/ai/agent-models")) {
      const kinds = ["action", "retrieval", "dashboard", "function", "instantiate", "name", "knowledge"];
      const agents = kinds.map((kind, index) => ({
        id: `00000000-0000-4000-8000-00000000000${index}`,
        kind,
        applicationId: null,
        name: kind,
        modelSelection: { modelId: null },
      }));
      return Response.json({ success: true, data: { agents } });
    }
    if (parsedUrl.pathname.endsWith("/api/data-query/platform/site-appearance")) {
      return Response.json({ success: true, data: { title: "", favicon: "" } });
    }
    if (parsedUrl.pathname.endsWith("/api/data-query/model-options")) {
      return Response.json({ success: true, data: { models: [], defaultModel: null, embeddingModel: null } });
    }
    const data = url.includes("/data-governance/sso-url")
      ? { redirect_url: "https://governance.example/sso?sig=1" }
      : [];
    // The agent platform's Node answers in its own shapes: no agents, no conversations.
    const node = parsedUrl.pathname.endsWith("/wenshu/api/assistant/agents") ? { agents: [] }
      : parsedUrl.pathname.includes("/wenshu/api/assistant/sessions") ? { sessions: [], nextCursor: null }
      : url.endsWith("/wenshu/api/platform/home")
        ? { favorites: favoriteApps.map((id) => ({ kind: "application", id })), dashboardIds: [], recentApplications: [], recentConversations: [] }
        : null;
    const body = node ?? (url.includes("/data-governance/sso-url") ? data : { success: true, data });
    return new Response(JSON.stringify(body), { status: statusFor(url), headers: { "Content-Type": "application/json" } });
  }));
}

function start(url: string) {
  resetPage();
  document.body.innerHTML = '<div id="app"></div>';
  const entry = new URL(url, window.location.origin);
  entry.pathname = entry.pathname.replace(/ontology-manager\/$/, "");
  entry.searchParams.set("__manager", "1");
  window.history.replaceState(null, "", entry);
  startPlatform();
}

const settle = async () => {
  // 页面按需加载、权限读取是异步请求：多轮让出直到页面渲染完。
  for (let i = 0; i < 12; i += 1) {
    await vi.dynamicImportSettled();
    await new Promise((resolve) => setTimeout(resolve));
  }
};
const signIn = (user: Record<string, unknown> = { userId: "u1", userName: "Alice", domainId: "a" }) => {
  localStorage.setItem("data_agent_token", "tok");
  localStorage.setItem("data_agent_user", JSON.stringify(user));
};

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.className = "";
  window.__APP_CONFIG__ = { API_BASE: "/wenshu/api", INITIAL_ROUTE: "/playground" };
  replace.mockReset();
  reload.mockReset();
  watcher.start.mockReset();
  granted.codes = [];
  favoriteApps = [];
  requests = [];
  statusFor = () => 200;
  stubFetch();
  vi.spyOn(window.location, "replace").mockImplementation(replace);
  vi.spyOn(window.location, "reload").mockImplementation(reload);
});
afterEach(async () => {
  resetPage();
  // 外壳弹的 ElMessage 独立挂在页面上，不随 #app 卸载关闭；留着它，默认 3 秒的自动关闭会把离场动画
  // 拖到测试环境拆掉之后，离场里的 requestAnimationFrame 已被移除，vitest 记成未处理错误。每个用例
  // 结束时显式关掉全部消息，并等离场在环境存活期间跑完。
  ElMessage.closeAll();
  await settle();
  vi.mocked(window.location.replace).mockRestore();
  vi.mocked(window.location.reload).mockRestore();
  vi.unstubAllGlobals();
});

it("按应用 ID 返回单个目录条目，并区分列表和缺失应用", async () => {
  const base = "https://fixture.example/api/data-query/platform/applications";
  const codes = ["data-browser"];
  const lookup = (suffix: string) => matchEnterprisePanelApi(new URL(base + suffix), "GET", codes);

  expect((await lookup("/browser")!.json()).data).toMatchObject({ id: "browser" });
  expect(lookup("/missing")!.status).toBe(404);
  expect((await lookup("?purpose=navigation")!.json()).data).toEqual(
    enterpriseCatalogFixture(codes).map(({ panelUses: _omitted, ...summary }) => summary),
  );
  expect(lookup("/browser?purpose=navigation")).toBeNull();
});

describe("企业本体服务页的登录分流", () => {
  it("无凭据打开本体页时去登录页并回跳原地址", async () => {
    start("/wenshu/ontology-manager/#/assets/metrics");
    // 登录页与当前页同一文档：改地址后整页重新加载。
    await settle();
    expect(window.location.pathname).toBe("/wenshu/");
    expect(new URLSearchParams(window.location.hash.split("?")[1]).get("redirect")).toBe(
      "/wenshu/#/ontology/assets/metrics"
    );
    expect(document.querySelector(".service-layout")).toBeNull();
    expect(watcher.start).not.toHaveBeenCalled();
  });

  it("旧启动链接里的 tk/apiKey 只被移除，不成为凭据，也不进入回跳；旧标签会话被丢弃", async () => {
    sessionStorage.setItem("ontology_manager_token", "old");
    start("/wenshu/ontology-manager/?tk=t1&apiKey=k1&view=assets#/data");
    expect(sessionStorage.getItem("ontology_manager_token")).toBeNull();
    await settle();
    const redirect = new URLSearchParams(window.location.hash.split("?")[1]).get("redirect");
    expect(redirect).toBe("/wenshu/#/browser/data");
    expect(localStorage.getItem("data_agent_token")).toBeNull();
  });

  it("有平台凭据：本体页的请求用本页凭据（token 优先），语言与主题来自本体服务自己的偏好键", async () => {
    signIn();
    localStorage.setItem("data_agent_apikey", "key");
    localStorage.setItem("app-locale", "en");
    localStorage.setItem("theme-preference", "dark");
    granted.codes = ["system-monitoring"];
    start("/wenshu/ontology-manager/#/settings/records/system-monitor");
    await settle();
    const managerRequests = requests.filter(request => request.url.includes("/product-panels/application-entry"));
    expect(managerRequests.length).toBeGreaterThan(0);
    expect(managerRequests.every(request => {
      const headers = new Headers(request.headers);
      return headers.get("tk") === "tok" && headers.get("Accept-Language") === "en";
    })).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(watcher.start).toHaveBeenCalledOnce();

    localStorage.removeItem("data_agent_token");
    requests = [];
    start("/wenshu/ontology-manager/#/settings/records/system-monitor");
    await settle();
    const apiKeyRequests = requests.filter(request => request.url.includes("/product-panels/application-entry"));
    expect(apiKeyRequests.length).toBeGreaterThan(0);
    expect(apiKeyRequests.every(request => new Headers(request.headers).get("x-api-key") === "key")).toBe(true);
  });

  it("401：仍是本页凭据时清除并去登录页", async () => {
    signIn();
    granted.codes = ["system-monitoring"];
    statusFor = url => url.includes("/product-panels/application-entry") ? 401 : 200;
    start("/wenshu/ontology-manager/#/settings/records/system-monitor");
    await settle();
    expect(localStorage.getItem("data_agent_token")).toBeNull();
    expect(window.location.hash.startsWith("#/login?redirect=")).toBe(true);
  });

  it("superAdmin 只用超管控制台：本体页与平台管理页都转到超管控制台，控制台不带侧栏", async () => {
    signIn({ userId: "root", roles: ["superAdmin"] });
    start("/wenshu/ontology-manager/#/playground");
    await settle();
    expect(window.location.hash).toBe("#/super-admin");

    start("/wenshu/ontology-manager/#/admin/audit-log");
    await settle();
    expect(window.location.hash).toBe("#/super-admin");

    start("/wenshu/ontology-manager/#/super-admin");
    await vi.waitFor(
      () => expect(document.querySelector(".super-admin-console .header-title")).not.toBeNull(),
      { timeout: 5000 }
    );
    expect(document.querySelector(".platform-shell")).toBeNull();
  }, 15_000);

  it("其他账号不进超管页，回到本体服务初始页", async () => {
    signIn({ userId: "u1", domainId: "a", roles: ["admin"] });
    start("/wenshu/ontology-manager/#/super-admin");
    await settle();
    expect(window.location.hash).toBe("#/ontology");
  });

  it("登录页与回调页不需要登录态，也不启动会话监视，且不带侧栏", async () => {
    start("/wenshu/ontology-manager/#/login");
    await vi.waitFor(() => expect(document.querySelector(".login-page")).not.toBeNull(), { timeout: 5000 });
    expect(document.querySelector(".platform-shell")).toBeNull();
    expect(replace).not.toHaveBeenCalled();
    expect(watcher.start).not.toHaveBeenCalled();
  });

  it("从本体管理器的治理菜单打开成员面板，并显示入口投影计数", async () => {
    signIn();
    granted.codes = ["ontology-modeling", "user-management"];
    start("/wenshu/ontology-manager/#/ontology/objects");
    await settle();

    const row = [...document.querySelectorAll<HTMLButtonElement>(".app-panel-pages .page-row")]
      .find((entry) => entry.textContent?.includes("Members"))!;
    await vi.waitFor(() => {
      expect(row.querySelector(".sdk-object-count")?.textContent?.trim()).toBe("7");
    });
    row.click();
    await settle();

    expect(window.location.hash).toBe("#/ontology/members");
    expect(document.querySelector(".members-catalog")).not.toBeNull();
  });

  it("从本体页切到登录页复用同一文档", async () => {
    signIn();
    start("/wenshu/ontology-manager/#/data");
    await settle();
    window.location.hash = "#/login";
    window.dispatchEvent(new PopStateEvent("popstate"));
    await vi.waitFor(() => expect(document.querySelector(".login-page")).not.toBeNull());
    expect(reload).not.toHaveBeenCalled();
  });
});

describe("企业本体服务的一条侧栏", () => {
  it("本体管理器自己占满侧栏右侧的区域，画自己的菜单；平台只剩一层侧栏", async () => {
    signIn();
    granted.codes = ["ontology-modeling", "action-management", "data-browser", "business-knowledge", "user-feedback", "audit-logs", "user-management"];
    start("/wenshu/ontology-manager/#/ontology/assets/workflows");
    await settle();
    // 应用区的圆角面上是自己手里这个应用的菜单和本体管理器自己的框架。
    const app = document.querySelector(".platform-app");
    expect(app).not.toBeNull();
    // The ontology application owns its layered menu inside the application area; a layer with no page has no heading.
    await vi.waitFor(() => expect(document.querySelector(".platform-app-menu")).not.toBeNull());
    // Its models sit at the foot of the menu only for an account that holds their permission (system-config).
    expect(document.querySelector(".platform-app-menu .page-foot")).toBeNull();
    // 工作流页已切为内置产品面板，内容由本体管理器外框面板承载而非旧原生 .ontology-manager 包装器。
    expect(app!.querySelector(".ontology-frame-content")).not.toBeNull();
    // 平台侧栏列出全部应用，不按权限过滤；收起的侧栏每行仍带名称。
    const railLabels = [...document.querySelectorAll(".rail-row")].map((row) => row.getAttribute("aria-label"));
    expect(railLabels.length).toBeGreaterThan(0);
    expect(railLabels.every((label) => label?.trim())).toBe(true);
  });

  it("只有用户反馈权限时审计日志深链回到用户反馈", async () => {
    signIn();
    granted.codes = ["user-feedback"];
    start("/wenshu/ontology-manager/#/admin/records/audit-log");
    await settle();
    expect(window.location.hash).toBe("#/ops/feedback");
  });

  it("功能区两条外链都在新标签页打开：智能体平台是部署根，数据治理平台走签名跳转", async () => {
    signIn();
    granted.codes = ["ontology-modeling"];
    // 外部应用收藏后才进平台侧栏（其余在应用发现里）。
    favoriteApps = ["data-governance"];
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    start("/wenshu/ontology-manager/#/playground");
    await settle();
    // A pinned external application opens through its signed catalog entry.
    const governance = [...document.querySelectorAll<HTMLElement>(".rail-row")].find(
      (row) => row.getAttribute("title") === "Data Governance Platform",
    )!;
    expect(governance).toBeDefined();
    governance.click();
    await settle();
    expect(requests.some((request) => request.url.includes("/data-governance/sso-url"))).toBe(true);
    expect(open).toHaveBeenCalledWith("https://governance.example/sso?sig=1", "_blank", "noopener");
    open.mockRestore();
  });

  it("底部是用户与账号菜单；启动时不自动写偏好键，手动切换语言才写入 app-locale", async () => {
    signIn();
    granted.codes = ["ontology-modeling"];
    start("/wenshu/ontology-manager/#/playground");
    await settle();
    // 账号、语言、主题与退出都在平台侧栏的账号菜单里。窄屏时侧栏收起，展开后显示账号名。
    document.querySelector<HTMLButtonElement>(".rail-toggle")!.click();
    await settle();
    expect(document.querySelector(".account-name")?.textContent).toBe("Alice");
    // 启动自动识别或默认语言不得提前写入 app-locale。
    expect(localStorage.getItem("app-locale")).toBeNull();
    document.querySelector<HTMLButtonElement>(".account-trigger")!.click();
    await settle();
    document.querySelector<HTMLButtonElement>(".menu-submenu-trigger")!.click();
    await settle();
    const zhOption = [...document.querySelectorAll<HTMLButtonElement>(".account-submenu button[role='menuitemradio']")]
      .find((btn) => btn.textContent?.includes("简体中文"))!;
    expect(zhOption).toBeDefined();
    zhOption.click();
    await settle();
    expect(localStorage.getItem("app-locale")).toBe("zh-CN");
  });

  it("ontology-modeling 打开旧的可视化建模地址：落到面板，选中的类带进它的状态", async () => {
    signIn();
    granted.codes = ["ontology-modeling"];
    start("/wenshu/ontology-manager/#/visual-modeling?focus=object&id=Order&back=playground");
    await settle();
    const [path, query] = window.location.hash.split("?");
    expect(path).toBe("#/ontology/visual-modeling");
    const params = new URLSearchParams(query);
    expect(params.get("selectedNode")).toBe("Order");
    expect(params.has("state")).toBe(false);
    // 旧页面自己的查询不进新地址：面板只认自己的状态。
    expect(query).not.toContain("focus=");
  });

  it.each([
    [["ontology-modeling", "audit-logs"], "/wenshu/ontology-manager/", "#/ontology/playground"],
    [["data-browser", "audit-logs"], "/wenshu/ontology-manager/", "#/browser/data"],
    [["ontology-modeling", "system-monitoring"], "/wenshu/ontology-manager/#/admin", "#/settings/records/system-monitor"],
    [["audit-logs"], "/wenshu/ontology-manager/#/objects/Order", "#/settings/records/audit-log"],
    [["audit-logs"], "/wenshu/ontology-manager/", "#/settings/records/audit-log"],
    [["user-feedback"], "/wenshu/ontology-manager/", "#/ops/feedback"],
    [["ontology-modeling"], "/wenshu/ontology-manager/?view=assets", "#/ontology/assets/metrics"],
  ])("权限 %j 打开 %s 落到 %s", async (codes, url, landed) => {
    signIn();
    granted.codes = codes;
    start(url);
    await settle();
    expect(window.location.hash).toBe(landed);
  });
});

describe("只有 system-config 的账号", () => {
  /** 侧栏的一行，按应用名（收起时名字在 title 上）。 */
  const railRow = (name: string) =>
    [...document.querySelectorAll<HTMLElement>(".rail-row")].find((row) => row.getAttribute("title") === name);
  async function enter(name: string) {
    railRow(name)!.click();
    await settle();
  }

  it("看得到系统设置与智能体平台、看不到本体管理器与知识治理，旧模型直链转到系统设置的模型用途页", async () => {
    signIn();
    granted.codes = ["system-config"];
    start("/wenshu/ontology-manager/#/settings/model-config/usage");
    await settle();
    // 本体建模模型已收拢至系统设置的模型用途页，本体管理器不再对仅持 system-config 的账号出现。
    for (const name of ["System settings", "Agent platform"]) expect(railRow(name), name).toBeDefined();
    for (const name of ["Ontology manager", "Knowledge governance"]) expect(railRow(name), name).toBeUndefined();

    await enter("Agent platform");
    expect(window.location.hash.split("?")[0]).toBe("#/agents/chat");
    document.querySelector<HTMLButtonElement>(".shell-nav-body .nav-foot .nav-item")!.click();
    await settle();
    expect(window.location.hash.split("?")[0]).toBe("#/settings/model-config/usage");
  }, 15_000);

  it.each([
    ["/wenshu/ontology-manager/#/ontology/models", "#/settings/model-config/usage"],
    ["/wenshu/ontology-manager/#/settings/model-config/ontology", "#/settings/model-config/usage"],
    ["/wenshu/#/agents/settings/models", "#/settings/model-config/usage"],
    ["/wenshu/#/settings/model-config/agents", "#/settings/model-config/usage"],
    ["/wenshu/#/settings/model-config/app-builder", "#/settings/model-config/usage"],
  ])("旧模型直链 %s 转向 %s", async (url, expectedHash) => {
    signIn();
    granted.codes = ["system-config"];
    start(url);
    await settle();
    expect(window.location.hash).toBe(expectedHash);
  });

  it("智能体设置页对它进不去时，转到它能打开的模型页", async () => {
    signIn();
    granted.codes = ["system-config"];
    start("/wenshu/ontology-manager/#/ontology/agents");
    await settle();
    // 本体管理器的设置入口需要 ontology-modeling。无权时应落到已准入的原生页。
    expect(window.location.hash.split("?")[0]).not.toBe("#/ontology/agents");
  });
});

describe("企业工作台与面板路由的 401 失效跳转", () => {
  function startWorkbench(url: string) {
    resetPage();
    document.body.innerHTML = '<div id="app"></div>';
    window.history.replaceState(null, "", url);
    startPlatform();
  }

  it.each([
    ["个人工作台 /#/home", "/wenshu/#/home"],
    ["面板应用路由 /#/applications/app-1", "/wenshu/#/applications/app-1?standalone=1"],
    ["原生页面 /#/dashboards", "/wenshu/#/dashboards"],
  ])("%s 遇到多个并发 401 时只清一次登录态并整页去登录页，登录后回到原地址", async (_label, url) => {
    signIn();
    localStorage.setItem("data_agent_apikey", "key");
    statusFor = () => 401;
    startWorkbench(url);
    await settle();
    expect(localStorage.getItem("data_agent_token")).toBeNull();
    expect(localStorage.getItem("data_agent_apikey")).toBeNull();
    expect(localStorage.getItem("data_agent_user")).toBeNull();
    expect(reload).toHaveBeenCalledOnce();
    expect(replace).not.toHaveBeenCalled();
    expect(window.location.hash.startsWith("#/login?redirect=")).toBe(true);
    expect(new URLSearchParams(window.location.hash.split("?")[1]).get("redirect")).toBe(url);
  });

  it("非空查询串下（window.location.replace 路径）并发 401 也只跳转一次，不重复触发", async () => {
    signIn();
    statusFor = () => 401;
    startWorkbench("/wenshu/?lang=zh#/applications/app-1");
    await settle();
    expect(localStorage.getItem("data_agent_token")).toBeNull();
    expect(reload).not.toHaveBeenCalled();
    expect(replace).toHaveBeenCalledOnce();
    const target = new URL(replace.mock.calls[0][0] as string);
    expect(target.pathname).toBe("/wenshu/");
    expect(new URLSearchParams(target.hash.split("?")[1]).get("redirect")).toBe(
      "/wenshu/?lang=zh#/applications/app-1"
    );
  });
});


it.each([
  [["analysis-agent"], ["/agents/settings", "/agents/settings/detail"]],
  [["ontology-modeling"], ["/ontology/agents", "/ontology/agents/detail"]],
  [["analysis-agent", "ontology-modeling"], ["/agents/settings", "/agents/settings/detail", "/ontology/agents", "/ontology/agents/detail"]],
  [[], []],
])("按入口权限裁剪共享智能体目录与详情面板 %j", (codes, expected) => {
  const paths = enterpriseCatalogFixture(codes)
    .flatMap(app => app.panelUses ?? [])
    .filter(use => "panelId" in use &&
      (use.panelId === "builtin-product-agent-settings" || use.panelId === "builtin-product-agent-detail"))
    .map(use => use.path)
    .sort();
  expect(paths).toEqual(expected);
});
