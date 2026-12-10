import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import { productCatalogFixture, matchProductPanelApi } from "./catalog-fixture";
import type { App } from "vue";
import { AGENT_DEFINITION } from "@ontomato/contracts/platform-object-identifiers";
import { productPanelReadRequestSchema } from "@ontomato/contracts/panel-host";
import { registeredContent } from "../../../../../../packages/platform-web/src/__tests__/builtin-panel-fixture";
import { OPS_DIAGNOSIS_KIND } from "@ontomato/contracts/ops-diagnosis";
import { agentHostAgentListSchema, agentHostSessionPageSchema } from "@ontomato/contracts/agent-host";
import type { WorkbenchAppearance } from "@ontomato/contracts/workbench-appearance";
import { platformAuth } from "@ontomato/workbench-ui";
import { APPLICATION_OPEN_PATH, applicationOpenResponseSchema } from "@ontomato/contracts/product-panels";
import {
  builtinApplications, catalogPartitionFixture, nativeEntryConflicts,
} from "../../../../../../packages/platform-web/src/__tests__/fixtures";

/*
 * 守的是什么：每个应用自己的地址都把页面画进平台外壳的主区，侧栏每一行都能切过去。
 * 页面渲染时抛错只会让主区空着，页面自己的用例看不到；侧栏点了不动也只是卡在一个应用里，
 * 这两件都是外壳的缺陷，所以在真实产品装配上逐个走一遍。
 */

// 重的页面（图谱库、Markdown）与平台自带页面用替身：这里核对的是外壳有没有把页面挂上去。
vi.hoisted(() => { window.__APP_CONFIG__ = { API_BASE: "/wenshu/api" }; });
// 对象浏览器面板的 InstanceGraph 依赖 @antv/g6；路由渲染测试只核对壳层与面板挂载，图谱画布用轻量替身避免冷加载 @antv/g6 抖动超时。
vi.mock("../../../../../../packages/foundation-ui/src/graph/G6GraphCanvas.vue", async () => {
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
// The doubles are built inside each factory, which runs before this module's imports are initialised: it brings `vue`
// itself rather than closing over anything declared here (the Manager's barrel reaches these pages).
const doubled = vi.hoisted(() => (name: string) => ({
  __esModule: true as const,
  default: { name, render: () => null },
}));
for (const page of ["SystemMonitorPage"]) {
  vi.doMock(`../../../../../../packages/platform-admin/src/pages/${page}.vue`, () => doubled(`${page}Double`));
}
const watcher = vi.hoisted(() => ({ start: vi.fn() }));
vi.mock("@ontomato/platform-auth", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  startSessionWatcher: watcher.start,
}));

const { startPlatform } = await import("../../platform");

type Listener = Parameters<EventTarget["addEventListener"]>[1];
type ListenerOptions = Parameters<EventTarget["addEventListener"]>[2];
const listeners: [EventTarget, string, Listener][] = [];
for (const target of [window, document] as EventTarget[]) {
  const add = target.addEventListener.bind(target);
  vi.spyOn(target, "addEventListener").mockImplementation((type: string, listener: Listener, options?: ListenerOptions) => {
    listeners.push([target, type, listener]);
    add(type, listener, options);
  });
}
function resetPage() {
  listeners.splice(0).forEach(([target, type, listener]) => target.removeEventListener(type, listener));
  (document.querySelector("#app") as (Element & { __vue_app__?: { unmount(): void } }) | null)?.__vue_app__?.unmount();
}

/**
 * Node 接口按自己的结构回答，并用契约校验，替身就不会和契约脱节：智能体平台有可用的智能体（含运维诊断），
 * 没有会话，另有工作台外观；应用构建有它的智能体，还没有工作区。
 */
const AGENT = { id: "6a1f3c52-2d0e-4c1b-9a57-0f0e7c2a9b11", name: "analysis", kind: "regular", description: "", icon: null, enabled: true, applicationId: "agents", attachments: { files: true, images: true } };
const OPS_DIAGNOSIS_AGENT = {
  id: "64348621-8f48-4734-b498-a265598c19f0",
  name: "ops-diagnosis",
  description: "",
  icon: null,
  enabled: true,
  kind: OPS_DIAGNOSIS_KIND,
  applicationId: "operations",
  attachments: { files: true, images: true },
};
const NODE_ANSWERS: Readonly<Record<string, unknown>> = {
  "GET /assistant/agents": agentHostAgentListSchema.parse({ agents: [AGENT, OPS_DIAGNOSIS_AGENT] }),
  "GET /assistant/sessions": agentHostSessionPageSchema.parse({ sessions: [], nextCursor: null }),
  "GET /workbench-appearance": { brand: { name: "Ontomato", subtitle: "", logo: "" } } satisfies WorkbenchAppearance,
  "GET /workspaces": { items: [] },
  "GET /assistant/agent-definitions": { agents: [] },
  "GET /mcp/services": { services: [] },
  "GET /mcp/system/tools": { services: [] },
};

/** fetch 的两个参数类型；lint 的全局表里没有 DOM 的 RequestInfo、RequestInit 名字，从 fetch 本身取。 */
type FetchInput = Parameters<typeof fetch>[0];
type FetchInit = Parameters<typeof fetch>[1];

/** 平台接口替身：Node 接口见上；数据引擎接口套它的信封，权限读取返回全部权限码，其余为空。 */
function stubFetch() {
  const conversation = registeredContent("agents-conversation");
  const picker = registeredContent("agents-picker");
  const candidate = { className: AGENT_DEFINITION, primaryKey: AGENT.id, label: AGENT.name, fields: {},
    outputs: { applicationId: AGENT.applicationId, kind: AGENT.kind, attachmentFiles: true, attachmentImages: true } };
  vi.stubGlobal("fetch", vi.fn(async (input: FetchInput, init?: FetchInit) => {
    const request = input instanceof Request ? input : null;
    const url = new URL(request ? request.url : String(input), window.location.origin);
    const method = init?.method ?? request?.method ?? "GET";
    const key = `${method} ${url.pathname.replace(/^\/wenshu\/api/, "")}`;
    const json = (body: unknown) =>
      new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    if (key in NODE_ANSWERS) return json(NODE_ANSWERS[key]);
    if (key === "POST /product-panels/nested") {
      const { source, memberPath } = JSON.parse(String(init?.body));
      if (source.applicationId === "agents" && source.useId === "agents" && memberPath.length === 1 && memberPath[0].member === "agentPicker") {
        const { id, content, manifest, revision } = picker.panel;
        return json({ panel: { id, content, manifest, revision }, projections: picker.projections });
      }
    }
    if (key === "POST /product-panels/read") {
      const read = productPanelReadRequestSchema.parse(JSON.parse(String(init?.body)));
      if (read.source.kind === "registered" && read.source.applicationId === "agents" && read.source.useId === "agents") {
        if ("operations" in read) return json({ status: "ready", value: {} });
        if ("dataName" in read && (read.dataName === "rows" || read.dataName === "candidates")) return json({ status: "ready", value: [candidate] });
      }
    }
    const batch = key === "POST /product-panels/read-batch"
      ? JSON.parse(typeof init?.body === "string" ? init.body : await request!.text())
      : undefined;
    const panelResponse = matchProductPanelApi(url, method, ALL_CODES, batch);
    if (panelResponse?.ok && key === "GET " + APPLICATION_OPEN_PATH && url.searchParams.get("path") === "/agents/chat") {
      const opened = applicationOpenResponseSchema.parse(await panelResponse.json());
      return json({ ...opened, content: conversation });
    }
    if (panelResponse) return panelResponse;
    return json({ success: true, data: [] });
  }));
}

/**
 * 外壳画当前页面时坏掉的地方：组件的 setup、渲染或更新（Vue 交给应用的错误处理），或抛到 window 上的错误。
 * 每个用例结束时都必须为空。
 */
let drawErrors: unknown[] = [];

/**
 * 页面上出现过的全部权限码，授予它们让每个页面都在导航里：缺一个，那一页就被守卫转到账号的落点，
 * “停在自己的地址”会报出来（动作管理、业务知识、权限中心原来就缺）。
 */
const ALL_CODES = [
  "ontology-modeling", "action-management", "data-browser", "business-knowledge", "observer", "system-config",
  "audit-logs", "system-monitoring", "user-feedback", "agent-platform", "analysis-agent",
  "user-management", "role-management", "position-management", "application-management", "skill-management", "mcp-service",
  "app-builder",
];

const DATA_AGENT_ROOT = "/applications/app-data-agent-workbench";

const settle = async () => {
  for (let index = 0; index < 12; index += 1) {
    await vi.dynamicImportSettled();
    await new Promise((resolve) => setTimeout(resolve));
  }
};

/**
 * `managerEntry`：按旧本体管理器文档的入口打开，地址带 `__manager=1`（网关把 `/ontology-manager/...` 转成这样，
 * 不认识的旧地址按本体管理器的旧页面换算）。平台自己的书签不经这个入口，用 `false`。
 */
async function open(path: string, { managerEntry = true }: { managerEntry?: boolean } = {}) {
  resetPage();
  drawErrors = [];
  // 注册在 resetPage 之后：它随本次页面的其他监听一起在下次 resetPage 时移除。
  window.addEventListener("error", (event: ErrorEvent) => drawErrors.push(event.error ?? event.message));
  document.body.innerHTML = '<div id="app"></div>';
  const entry = new URL(`/wenshu/#${path}`, window.location.origin);
  if (managerEntry) entry.searchParams.set("__manager", "1");
  window.history.replaceState(null, "", entry);
  startPlatform();
  // 应用同步挂载，首次导航在这之后才完成，所以路由画出的每个页面都把错误报到这里，而不是控制台。
  // 没有账号时守卫整页去登录页，不挂载应用。
  const app = (document.querySelector("#app") as (Element & { __vue_app__?: App }) | null)?.__vue_app__;
  if (app) app.config.errorHandler = (error) => drawErrors.push(error);
  await settle();
  servedRoutes = servedNow();
}

/**
 * 运行中的路由此刻服务的地址。路由带参数（`/browser/data/:className?`），侧栏打开时参数是空的，所以按第一个参数之前记；
 * 内置应用的面板入口在第一次打开其中一个时才加进路由。
 */
function servedNow() {
  const app = (document.querySelector("#app") as (Element & { __vue_app__?: App }) | null)?.__vue_app__;
  type Router = { getRoutes(): { path: string }[] };
  const router = app?.config.globalProperties.$router as Router | undefined;
  // A route serves its static address when what follows it is only optional parameters (\`/browser/data/:className?\`);
  // a screen under a page (\`/ontology/objects/:className/view\`) does not serve that page's address.
  return new Set((router?.getRoutes() ?? []).map((route) => route.path.replace(/(\/:[^/]+\?)+$/, ""))
    .filter((path) => path && !path.includes("/:")));
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.className = "";
  window.__APP_CONFIG__ = { API_BASE: "/wenshu/api", INITIAL_ROUTE: "/playground" };
  watcher.start.mockReset();
  // 有平台凭据：没有账号只会去登录页，看不到任何页面。
  localStorage.setItem("data_agent_token", "tok");
  localStorage.setItem("data_agent_user", JSON.stringify({ userId: "u1", userName: "Alice", domainId: "a" }));
  const auth = platformAuth();
  vi.spyOn(auth, "verifySession").mockResolvedValue("valid");
  vi.spyOn(auth, "verifySessionOnce").mockResolvedValue("valid");
  stubFetch();
  vi.spyOn(window.location, "replace").mockImplementation(vi.fn());
  vi.spyOn(window.location, "reload").mockImplementation(vi.fn());
});
afterEach(async () => {
  const errors = drawErrors;
  drawErrors = [];
  resetPage();
  // 外壳弹的 ElMessage 独立挂在页面上，不随 #app 卸载关闭；留着它，默认 3 秒的自动关闭会把离场动画
  // 拖到测试环境拆掉之后，离场里的 requestAnimationFrame 已被移除，vitest 记成未处理错误。每个用例
  // 结束时显式关掉全部消息，并等离场在环境存活期间跑完。
  ElMessage.closeAll();
  await settle();
  vi.mocked(window.location.replace).mockRestore();
  vi.mocked(window.location.reload).mockRestore();
  vi.unstubAllGlobals();
  // 先收拾好再断言，断言失败也不影响后面的用例。
  expect(errors, "外壳画页面时有页面坏掉").toEqual([]);
});

/** 地址栏里的地址，去掉查询串：侧栏行跳转到的就是它。 */
const locationHash = () => window.location.hash.replace(/^#/, "").split("?")[0]!;

/** 当前装配真正提供的地址，每次打开页面后重读。 */
let servedRoutes = new Set<string>();

/** 权限管理分区里的每个页面地址，按地址去重（含已退出 native-layouts 的权限管理面板入口）。 */
const permissionPanelPaths = (productCatalogFixture(["user-management", "role-management", "position-management"])
  .find((app) => app.id === "permissions")?.panelUses ?? [])
  .map((use: { path: string }) => use.path);

const pagePaths = [
  ...new Set([
    ...permissionPanelPaths,
    ...catalogPartitionFixture()
      .flatMap((app) => app.sections.flatMap((section) => "paths" in section ? section.paths : section.pages.map(page => page.id)))
      .filter((path) => !path.includes(":")),
  ]),
];

describe.each(pagePaths)("产品平台在 %s", (path) => {
  it("把页面画进主区", async () => {
    await open(path);

    const body = document.querySelector(".platform-page-body");
    expect(body, `${path} 没有主区`).not.toBeNull();
    expect(body!.innerHTML.trim(), `${path} 的主区是空的`).not.toBe("");
    expect(drawErrors, `${path} 画页面时坏掉了`).toEqual([]);
  });

  /*
   * 没有路由的地址会落到对话，对话也会把主区画满，上一条用例查不出来；只有地址能说明画的是这一页
   * （2026-11-06 看板路由被删，侧栏点“看板”落到了 /agents/chat）。页面停在自己的地址，
   * 或停在它下面自己的某一屏。
   */
  it("停在自己的地址", async () => {
    await open(path);
    const landed = locationHash();
    expect(landed === path || landed.startsWith(`${path}/`), `${path} 落到了 ${landed}`).toBe(true);
  });
});

describe("对象浏览器只有一页", () => {
  // 星空图已下线（DESIGN.md §10）：对象浏览器已全量面板化并接入通用外框，实例图谱与表格是它的两种模式，单页无左侧菜单栏。
  it("页头由内置面板渲染对象浏览器和它的一行说明，且通用外框不画多余菜单栏", async () => {
    await open("/browser/data");
    await vi.waitFor(() => {
      const header = document.querySelector(".sdk-page-header");
      expect(header, "对象浏览器没有面板页头").not.toBeNull();
      expect(header!.querySelector("h1")?.textContent?.trim()).toBeTruthy();
      expect(header!.querySelector(".sdk-page-header-description")?.textContent?.trim()).toBeTruthy();
    });
    expect(document.querySelector(".platform-frame .sdk-app-menu")).toBeNull();
  });

  /*
   * 星空图旧地址是工作台原来的 /graph 与对象浏览器原来的 /browser/graph。打开这样的旧书签（刷新它也是
   * 这样打开）落在对象浏览器上。这是平台自己的书签，不经旧本体管理器的入口。
   */
  it.each(["/browser/graph", "/graph"])("星空图旧地址 %s 落到对象浏览器", async (path) => {
    await open(path, { managerEntry: false });
    expect(window.location.hash).toBe("#/browser/data");
    await vi.waitFor(() => {
      expect(document.querySelector(".sdk-page-header h1")?.textContent?.trim()).toBeTruthy();
    });
  });

  it("旧深链 /browser/data/Order 重定向到对象浏览器表格视图并携带 selectedClass", async () => {
    await open("/browser/data/Order", { managerEntry: false });
    const [path, query] = window.location.hash.split("?");
    expect(path).toBe("#/browser/data");
    const params = new URLSearchParams(query);
    expect(params.get("selectedClass")).toBe("platform:ObjectType~Order");
    expect(params.get("viewMode")).toBe("table");
  });
});

describe("平台的能力库旧链接", () => {
  /*
   * 能力库的各个旧地址（智能体页的 `?tab=capabilities`、智能体设置里的技能和 MCP 页）还留在书签里。2026-11-12 起技能归
   * 本体管理器的能力层，外部 MCP 服务归系统设置，旧地址落到新位置。这是平台自己的书签，不经旧本体管理器的入口。
   */
  it.each([
    ["/agents?tab=capabilities", "/ontology/skills"],
    ["/agents/settings?tab=capabilities", "/ontology/skills"],
    ["/agents/settings/capabilities", "/ontology/skills"],
    ["/agents/settings/skills", "/ontology/skills"],
    ["/agents/settings/mcp", "/settings/external-mcp"],
    ["/ontology/mcp", "/settings/external-mcp"],
  ])("%s 落在 %s", async (path, target) => {
    await open(path, { managerEntry: false });
    expect(window.location.hash).toBe(`#${target}`);
  });
});

describe("技能与外部 MCP 服务的位置", () => {
  // 系统设置的页在它自己的第二栏里，技能在本体管理器的能力层；三个位置各有自己的地址。
  it("对外开放的 MCP 服务在系统设置", async () => {
    await open("/settings/mcp-services", { managerEntry: false });
    expect(window.location.hash).toBe("#/settings/mcp-services");
    expect(document.querySelector(".platform-page-body")!.innerHTML.trim()).not.toBe("");
  });

  it("外部 MCP 服务是系统设置里自己的一页", async () => {
    await open("/settings/external-mcp", { managerEntry: false });
    expect(window.location.hash).toBe("#/settings/external-mcp");
    expect(document.querySelector(".platform-page-body")!.innerHTML.trim()).not.toBe("");
  });

  it("技能在本体管理器能力层自己的地址上", async () => {
    await open("/ontology/skills", { managerEntry: false });
    expect(window.location.hash).toBe("#/ontology/skills");
    expect(document.querySelector(".platform-page-body")!.innerHTML.trim()).not.toBe("");
  });

  it("shows the Skill total in the ontology navigation, including zero", async () => {
    await open("/ontology/skills", { managerEntry: false });
    // 当前页面自己那一行的计数：没有技能时显示 0，而不是不显示（由本体管理器外框面板 ObjectCount 投影渲染）。
    await vi.waitFor(() => {
      const active = document.querySelector('.app-panel-pages .page-row[aria-current="page"]');
      expect(active?.querySelector(".sdk-object-count")?.textContent?.trim()).toBe("0");
    });
  });
});

describe("平台的对话", () => {
  // 验收发现智能体平台只画出外壳，没有可输入的对话。
  it("/agents/chat 画出能输入的对话", async () => {
    await open("/agents/chat");
    expect(locationHash()).toBe("/agents/chat");
    await vi.waitFor(() => expect(
      document.querySelector(".platform-page-body form.composer textarea:not([disabled])"),
      "/agents/chat 没有输入框",
    ).not.toBeNull());
  });

  // 运维诊断由平台标准对话外壳承接：/ops/diagnosis 是应用登记的 frame-conversation 入口，不再重定向 /agents/chat。
  it("运维诊断 /ops/diagnosis 由目录 frame-conversation 入口承接，不再被静态路由重定向到 /agents/chat", async () => {
    const operationsApp = productCatalogFixture(["observer", "user-feedback"]).find((app) => app.id === "operations")!;
    expect(operationsApp.framePanelId).toBeUndefined();
    const diagnosisUse = (operationsApp.panelUses ?? []).find((use: { path: string }) => use.path === "/ops/diagnosis");
    expect(diagnosisUse).toMatchObject({
      kind: "frame-conversation",
      defaultAgent: { kind: "preset", agentKind: "ops-diagnosis" },
    });
    expect(operationsApp.groups?.map((group: { key: string }) => group.key)).toContain("autotest");
  });
});

describe("平台的登录要求", () => {
  it("没有账号时定时任务页与其他七个应用一样去登录页", async () => {
    localStorage.removeItem("data_agent_token");
    localStorage.removeItem("data_agent_user");
    await open("/schedules");
    // 守卫整页送去登录页，而不是停在外壳里。
    expect(window.location.hash.startsWith("#/login?redirect=")).toBe(true);
    expect(document.querySelector(".platform-shell")).toBeNull();
  });
});

it("DataAgent 子路径按正式 use 直接解析，不再改写为旧工作台嵌套页", async () => {
  const fetchFixture = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : String(input), window.location.origin);
    if (url.pathname.endsWith(APPLICATION_OPEN_PATH)
      && url.searchParams.get("path") === `${DATA_AGENT_ROOT}/schedules`) {
      const names = { en: "DataAgent schedules", "zh-CN": "DataAgent 定时任务" };
      const use = { id: "data-agent-schedules-use", pageKey: "data-agent-schedules",
        panelId: "data-agent-schedules", path: `${DATA_AGENT_ROOT}/schedules`, names };
      const opened = applicationOpenResponseSchema.parse({
        applicationId: "app-data-agent-workbench", use, allowStandalone: true,
        content: {
          panel: {
            id: use.panelId, name: names.en, description: "", visibility: "domain", domainId: "a", ownerId: "u1",
            editable: false, revision: 1, createdAt: "2026-11-26T00:00:00.000Z", updatedAt: "2026-11-26T00:00:00.000Z",
            content: { html: "<main>schedules</main>" }, manifest: { state: {}, members: {} },
          },
          projections: {},
        },
        menu: { names, groups: [], singleEntry: true, panelUses: [use] },
      });
      return Response.json(opened);
    }
    return fetchFixture(input, init);
  });

  await open(`${DATA_AGENT_ROOT}/schedules?standalone=1&app=agents`, { managerEntry: false });
  expect(locationHash()).toBe(`${DATA_AGENT_ROOT}/schedules`);
  const query = new URLSearchParams(window.location.hash.slice(window.location.hash.indexOf("?") + 1));
  expect(query.get("standalone")).toBe("1");
  expect(query.get("app")).toBe("agents");
  expect(query.get("page")).toBeNull();
  await vi.waitFor(() => {
    expect(document.querySelector(".panel-application-area")).not.toBeNull();
    expect(document.querySelector(".legacy-schedules-surface")).toBeNull();
    expect(document.querySelector(".page-pane")).toBeNull();
  });
});

describe("平台的侧栏", () => {
  it("每一行都能切到该应用的入口", async () => {
    await open("/");
    // 按页面上画出来的行走，不从一份手抄的名单推：应用增删由侧栏自己决定。
    const rows = [...document.querySelectorAll<HTMLElement>(".rail-row:not(.external):not(.unavailable)")];
    expect(rows.length, "侧栏没有可点的应用").toBeGreaterThan(0);

    for (const row of rows) {
      const name = row.getAttribute("aria-label") ?? row.textContent?.trim() ?? "";
      row.click();
      await settle();
      const landed = locationHash();
      // 每一行都落在本版真正提供的地址上：落点若是本版没有的地址，路由会掉进兜底并停在原页，
      // 这正是智能体平台、运维诊断、定时任务点了不动的原因。
      expect(servedNow().has(landed), `${name} 的侧栏行打开了本版没有的地址 ${landed}`).toBe(true);
      const main = document.querySelector(".platform-page-body, .agent-shell");
      expect(main?.innerHTML.trim(), `${name} 的主区是空的`).not.toBe("");
    }
  });
});

// 内置应用的面板入口和原生菜单表（大主控 2026-11-21）：进菜单的入口在表里有位置；表里每个地址要么是本版的原生页面，
// 要么是声明了的面板入口，不能两样都是，也不能两样都不是。规则在公共的 nativeEntryConflicts 里，这里用产品自己的路由核。
// permissions.json 已退出 permission-layout / hostMenu，由通用外框直接按 panelUses（含 icon）画菜单。
describe("内置应用的面板入口", () => {
  it("在原生菜单表里有位置，表里每个地址只有原生页面或面板入口之一", async () => {
    await open("/home");
    const permissionsApp = productCatalogFixture(["user-management", "role-management", "position-management"])
      .find((app) => app.id === "permissions")!;
    const productPanelEntryPaths = new Set<string>(
      (permissionsApp.panelUses ?? []).map((use: { path: string }) => use.path),
    );
    const menuIcons = Object.fromEntries(
      (permissionsApp.panelUses ?? [])
        .filter(use => use.inMenu !== false)
        .map((use: { path: string; icon?: string }) => [use.path, use.icon]),
    );
    expect(menuIcons).toEqual({
      "/permissions/members": "users",
      "/permissions/user-attributes": "tags",
      "/permissions/roles": "user-cog",
      "/permissions/policies": "shield-check",
      "/permissions/organization": "building-2",
    });
    expect(productPanelEntryPaths.has("/permissions/members")).toBe(true);
    expect(servedRoutes.has("/permissions/members")).toBe(false);
    expect(productPanelEntryPaths.has("/permissions/members/detail")).toBe(true);
    expect(servedRoutes.has("/permissions/members/detail")).toBe(false);
    expect(productPanelEntryPaths.has("/permissions/organization")).toBe(true);
    expect(servedRoutes.has("/permissions/organization")).toBe(false);
    expect(productPanelEntryPaths.has("/permissions/user-attributes")).toBe(true);
    expect(servedRoutes.has("/permissions/user-attributes")).toBe(false);
    expect(productPanelEntryPaths.has("/permissions/roles")).toBe(true);
    expect(servedRoutes.has("/permissions/roles")).toBe(false);
    expect(productPanelEntryPaths.has("/permissions/roles/detail")).toBe(true);
    expect(servedRoutes.has("/permissions/roles/detail")).toBe(false);
    expect(productPanelEntryPaths.has("/permissions/policies")).toBe(true);
    expect(servedRoutes.has("/permissions/policies")).toBe(false);
    expect(productPanelEntryPaths.has("/permissions/policies/detail")).toBe(true);
    expect(servedRoutes.has("/permissions/policies/detail")).toBe(false);
    const ontologyApp = productCatalogFixture(["user-management", "role-management", "position-management"])
      .find((app) => app.id === "ontology")!;
    const ontologyPanelEntryPaths = new Set<string>(
      (ontologyApp.panelUses ?? []).map((use: { path: string }) => use.path),
    );
    const ontologyGovernanceIcons = Object.fromEntries(
      (ontologyApp.panelUses ?? [])
        .filter(use => use.groupKey === "governance" && use.inMenu !== false)
        .map((use: { path: string; icon?: string }) => [use.path, use.icon]),
    );
    expect(ontologyGovernanceIcons).toEqual({
      "/ontology/members": "users",
      "/ontology/user-attributes": "tags",
      "/ontology/roles": "user-cog",
      "/ontology/policies": "shield-check",
      "/ontology/organization": "building-2",
    });
    for (const path of [
      "/ontology/members",
      "/ontology/members/detail",
      "/ontology/user-attributes",
      "/ontology/roles",
      "/ontology/roles/detail",
      "/ontology/policies",
      "/ontology/policies/detail",
      "/ontology/organization",
    ]) {
      expect(ontologyPanelEntryPaths.has(path)).toBe(true);
      expect(servedRoutes.has(path)).toBe(false);
    }
    // 运维诊断不再拥有专属外框；目录登记 frame-conversation /ops/diagnosis 与全量产品层面板（含 /ops/test、/ops/cases、/ops/live-logs 等）。
    const operationsApp = productCatalogFixture(["observer", "user-feedback"]).find((app) => app.id === "operations")!;
    expect(operationsApp.framePanelId).toBeUndefined();
    const operationsUses = operationsApp.panelUses ?? [];
    expect(operationsUses.find(use => use.path === "/ops/cases")).toMatchObject({
      panelId: "builtin-product-ops-autotest-cases",
    });
    expect(servedRoutes.has("/ops/cases")).toBe(false);
    expect(operationsUses.find(use => use.path === "/ops/test")).toMatchObject({
      panelId: "builtin-product-ops-test-run",
    });
    expect(servedRoutes.has("/ops/test")).toBe(false);
    expect(operationsUses.find(use => use.path === "/ops/live-logs")).toMatchObject({
      panelId: "builtin-product-ops-live-logs",
    });
    expect(operationsUses.find(use => use.path === "/ops/diagnosis")).toMatchObject({ kind: "frame-conversation" });
    expect(servedRoutes.has("/ops/diagnosis")).toBe(false);
    expect(nativeEntryConflicts(servedRoutes, builtinApplications(), (path) => !productPanelEntryPaths.has(path))).toEqual([]);
  });
});
