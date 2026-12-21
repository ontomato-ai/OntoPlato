import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { ElMessage } from "element-plus";
import { PANEL_LOAD_ERROR_CODES, type DisplayLoad } from "@ontomato/contracts/agent-presentation";
import type { ApplicationPanelUse } from "@ontomato/contracts/product-panels";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { useApplicationCatalog } from "../catalog";
import { platformLayoutRoute } from "../layout-route";
import { servePanelEntries } from "../panel-entries";
import * as homeApi from "../features/home/api";
import { HOME_PREFERENCES_CHANGED } from "../features/home/api";
import { retiredDashboardPages } from "../workbench-routes";

const homeUse: ApplicationPanelUse = {
  id: "home",
  names: { en: "home" },
  pageKey: "home",
  panelId: "builtin-product-personal-workspace",
  path: "/home",
  pageComposer: "none",
};

const mountedPanels: { useId: string; panelId: string; pageComposer?: string }[] = [];
let resolvedEntryUse: ApplicationPanelUse = homeUse;
let failingPanelId: string | null = null;
let failingLoad: DisplayLoad | null = null;
let resolveEntryError: Error | null = null;
let resolveEntryCount = 0;

const selectPersonalBoardMock = vi.fn<[string], Promise<boolean>>(async () => true);
vi.mock("../features/personal-board/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../features/personal-board/api")>()),
  selectPersonalBoard: (panelId: string) => selectPersonalBoardMock(panelId),
}));

vi.mock("@ontomato/panel-runtime", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@ontomato/panel-runtime")>();
  return {
    ...actual,
    resolveApplicationEntry: async () => {
      resolveEntryCount += 1;
      if (resolveEntryError) throw resolveEntryError;
      return {
        applicationId: "home",
        use: resolvedEntryUse,
        allowStandalone: true,
        frame: null,
        content: null,
        menu: { singleEntry: true, groups: [], panelUses: [resolvedEntryUse] },
      };
    },
    platformPanelHost: (_applicationId: string, use: ApplicationPanelUse) => ({ use }),
    onPanelReadDenied: () => () => {},
    PanelHost: defineComponent({
      props: { port: { type: Object, required: true }, address: { type: String, required: true } },
      emits: ["display-loaded", "surface-ready"],
      setup(props, { emit }) {
        const use = (props.port as { use: ApplicationPanelUse }).use;
        mountedPanels.push({ useId: use.id, panelId: use.panelId, pageComposer: use.pageComposer });
        emit("surface-ready", true);
        if (failingPanelId === use.panelId && failingLoad) {
          emit("display-loaded", failingLoad);
        } else {
          emit("display-loaded", { status: "ready" });
        }
        return () => h("div", { "data-testid": "mock-panel-host", "data-panel-id": use.panelId, "data-page-composer": use.pageComposer ?? "bottom" });
      },
    }),
  };
});

const PanelApplicationRoute = (await import("../pages/PanelApplicationRoute.vue")).default;

beforeAll(() => {
  installWorkbenchI18n();
});

beforeEach(() => {
  mountedPanels.length = 0;
  resolvedEntryUse = homeUse;
  failingPanelId = null;
  failingLoad = null;
  resolveEntryError = null;
  resolveEntryCount = 0;
  selectPersonalBoardMock.mockReset();
  selectPersonalBoardMock.mockImplementation(async () => true);
});

const mountedWrappers: Array<ReturnType<typeof mount>> = [];

afterEach(() => {
  while (mountedWrappers.length) mountedWrappers.pop()!.unmount();
});

async function mountHomeRoute(address = "/home") {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        ...platformRoutes.home,
        component: PanelApplicationRoute,
        props: { applicationId: "home" },
        meta: { workbench: true, ownHeader: true },
      },
      { path: "/workspace", redirect: { name: platformRoutes.home.name } },
      ...retiredDashboardPages(),
    ],
  });
  await router.push(address);
  await router.isReady();
  const wrapper = mount(defineComponent({ render: () => h(RouterView) }), {
    global: { plugins: [router, workbenchI18n()] },
  });
  mountedWrappers.push(wrapper);
  await flushPromises();
  return { router, wrapper };
}

describe("personal workspace /home cutover", () => {
  it("routes /home to PanelApplicationRoute with applicationId 'home' and keeps /workspace redirecting to /home", async () => {
    const layout = platformLayoutRoute([]);
    const homeChild = layout.children?.find((child) => child.name === platformRoutes.home.name);
    expect(homeChild).toBeDefined();
    expect(homeChild?.path).toBe("/home");
    expect(homeChild?.props).toEqual({ applicationId: "home" });
    expect(homeChild?.meta).toMatchObject({ workbench: true, ownHeader: true });

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          ...platformRoutes.layout,
          component: { render: () => null },
          children: [
            { ...platformRoutes.home, component: { render: () => null } },
            { path: "/workspace", redirect: { name: platformRoutes.home.name } },
          ],
        },
      ],
    });
    useApplicationCatalog().applications.value = [{
      id: "home",
      kind: "native",
      entry: { path: "/home", renderer: "home", home: "/home" },
      panelUses: [homeUse],
    } as never];
    servePanelEntries(router);
    const homeMatches = router.getRoutes().filter((record) => record.path === "/home");
    expect(homeMatches).toHaveLength(1);
    expect(homeMatches[0]?.name).toBe(platformRoutes.home.name);

    await router.push("/workspace");
    expect(router.currentRoute.value.path).toBe("/home");
  });

  it("always opens the built-in personal workspace, with no per-reader home panel to read or restore", async () => {
    expect("readHomePanel" in homeApi).toBe(false);
    expect("saveHomePanel" in homeApi).toBe(false);
    const { wrapper } = await mountHomeRoute();
    expect(mountedPanels).toEqual([
      { useId: "home", panelId: "builtin-product-personal-workspace", pageComposer: "none" },
    ]);

    // A change to the reader's applications or favourites re-reads the entry; the page stays the personal workspace.
    const resolvedBefore = resolveEntryCount;
    window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
    await flushPromises();
    expect(resolveEntryCount).toBe(resolvedBefore + 1);
    expect(wrapper.get("[data-testid='mock-panel-host']").attributes("data-panel-id")).toBe("builtin-product-personal-workspace");
    expect(wrapper.find("[data-testid='restore-default-home-btn']").exists()).toBe(false);
  });

  it("shows the panel's own failure when the personal workspace fails to mount, with no custom-home recovery", async () => {
    failingPanelId = "builtin-product-personal-workspace";
    failingLoad = {
      status: "error",
      error: { code: PANEL_LOAD_ERROR_CODES.scriptRejected, message: "Panel script rejected" },
    };
    const { wrapper } = await mountHomeRoute();
    expect(wrapper.find("[data-testid='mock-panel-host']").exists()).toBe(true);
    expect(wrapper.find("[data-testid='custom-home-mount-failed']").exists()).toBe(false);
    expect(wrapper.find("[data-testid='restore-default-home-btn']").exists()).toBe(false);
  });

  it("does not offer a custom-home restore when /home entry opening fails", async () => {
    resolveEntryError = new Error("500 Internal Server Error");
    const { wrapper } = await mountHomeRoute();
    expect(mountedPanels).toHaveLength(0);
    expect(wrapper.find("[data-testid='custom-home-mount-failed']").exists()).toBe(false);
    expect(wrapper.find("[data-testid='restore-default-home-btn']").exists()).toBe(false);
  });
});

describe("retired dashboards addresses and personal board tabs on /home", () => {
  it.each([
    ["/dashboards", "dashboards-moved", "status", "Dashboards are now personal boards"],
    ["/agents/dashboards", "dashboards-moved", "status", "Dashboards are now personal boards"],
    ["/dashboards?dashboardId=d1", "dashboard-retired", "alert", "no longer exists"],
    ["/dashboards/d1", "dashboard-retired", "alert", "no longer exists"],
    ["/dashboards?dashboardId=d1&cardId=c9", "dashboard-card-retired", "alert", "dashboard card this link pointed to"],
  ])("opens %s as the home page with the honest '%s' notice, and dismissing it clears the address", async (address, notice, role, text) => {
    const { router, wrapper } = await mountHomeRoute(address);

    expect(router.currentRoute.value.path).toBe("/home");
    expect(router.currentRoute.value.query).toEqual({ legacyNotice: notice });
    // The old identifiers are never carried on as if they still opened something.
    expect(router.currentRoute.value.fullPath).not.toMatch(/dashboardId|cardId/);
    const banner = wrapper.get(`[data-testid='legacy-notice-${notice}']`);
    expect(banner.attributes("role")).toBe(role);
    expect(banner.text()).toContain(text);
    expect(mountedPanels.at(-1)).toMatchObject({ panelId: "builtin-product-personal-workspace" });

    await wrapper.get("[data-testid='legacy-notice-dismiss']").trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query).toEqual({});
    expect(wrapper.find(`[data-testid='legacy-notice-${notice}']`).exists()).toBe(false);
  });

  it("ignores an unknown notice value", async () => {
    const { wrapper } = await mountHomeRoute("/home?legacyNotice=made-up");
    expect(wrapper.find("[data-testid^='legacy-notice-']").exists()).toBe(false);
  });

  it("remembers the opened board tab as the reader's selected board", async () => {
    const { router } = await mountHomeRoute("/home?board=board-7");
    expect(selectPersonalBoardMock).toHaveBeenCalledWith("board-7");
    await router.push("/home?board=board-8");
    await flushPromises();
    expect(selectPersonalBoardMock).toHaveBeenLastCalledWith("board-8");
  });

  it("tells the reader when the opened board tab could not be remembered as their selected board", async () => {
    const warning = vi.spyOn(ElMessage, "warning").mockImplementation((() => undefined) as never);
    selectPersonalBoardMock.mockRejectedValueOnce(new Error("503 Service Unavailable"));
    await mountHomeRoute("/home?board=board-7");
    await flushPromises();
    expect(selectPersonalBoardMock).toHaveBeenCalledWith("board-7");
    expect(warning).toHaveBeenCalledWith(
      workbenchI18n().global.t("personalBoard.selectFailed", { reason: "503 Service Unavailable" }),
    );
    warning.mockRestore();
  });
});
