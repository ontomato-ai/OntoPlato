import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { PANEL_LOAD_ERROR_CODES, type DisplayLoad } from "@ontomato/contracts/agent-presentation";
import type { ApplicationPanelUse, ProductPanel } from "@ontomato/contracts/product-panels";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { useApplicationCatalog } from "../catalog";
import { platformLayoutRoute } from "../layout-route";
import { servePanelEntries } from "../panel-entries";
import { HOME_PREFERENCES_CHANGED } from "../features/home/api";

const homeUse: ApplicationPanelUse = {
  id: "home",
  names: { en: "home" },
  pageKey: "home",
  panelId: "builtin-product-personal-workspace",
  path: "/home",
  pageComposer: "none",
};

const mountedPanels: { useId: string; panelId: string; pageComposer?: string }[] = [];
const readHomePanelMock = vi.fn<[], Promise<{ panel: ProductPanel | null }>>();
const saveHomePanelMock = vi.fn<[string | null], Promise<{ homePanelId: string | null }>>();
let resolvedEntryUse: ApplicationPanelUse = homeUse;
let failingPanelId: string | null = null;
let failingLoad: DisplayLoad | null = null;
let resolveEntryError: Error | null = null;
let resolveEntryCount = 0;

vi.mock("../features/home/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../features/home/api")>()),
  readHomePanel: () => readHomePanelMock(),
  saveHomePanel: (homePanelId: string | null) => saveHomePanelMock(homePanelId),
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

function fakePanel(id: string, inlineComposer: boolean): ProductPanel {
  return {
    id,
    name: id,
    revision: 1,
    manifest: {
      state: {},
      members: inlineComposer
        ? {
            askInline: {
              component: "ConversationEntry",
              config: { presentation: "inline" },
            } as never,
          }
        : {},
    },
    content: {
      html: inlineComposer ? '<div id="app"><projection slot="askInline" presentation="inline"></projection></div>' : '<div id="app"></div>',
      module: "export default {};",
    },
  } as unknown as ProductPanel;
}

beforeAll(() => {
  installWorkbenchI18n();
});

beforeEach(() => {
  mountedPanels.length = 0;
  readHomePanelMock.mockReset();
  saveHomePanelMock.mockReset();
  resolvedEntryUse = homeUse;
  failingPanelId = null;
  failingLoad = null;
  resolveEntryError = null;
  resolveEntryCount = 0;
});

const mountedWrappers: Array<ReturnType<typeof mount>> = [];

afterEach(() => {
  while (mountedWrappers.length) mountedWrappers.pop()!.unmount();
});

async function mountHomeRoute() {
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
    ],
  });
  await router.push("/home");
  await router.isReady();
  const wrapper = mount(defineComponent({ render: () => h(RouterView) }), {
    global: { plugins: [router, workbenchI18n()] },
  });
  mountedWrappers.push(wrapper);
  await flushPromises();
  return { router, wrapper };
}

describe("personal workspace /home cutover and custom home panel lifecycle", () => {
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

  it("mounts default builtin-product-personal-workspace and switches reactively on HOME_PREFERENCES_CHANGED", async () => {
    readHomePanelMock.mockResolvedValueOnce({ panel: null });
    const { wrapper } = await mountHomeRoute();
    expect(mountedPanels).toEqual([
      { useId: "home", panelId: "builtin-product-personal-workspace", pageComposer: "none" },
    ]);

    // Switch to a custom home panel WITHOUT an inline composer -> should enable bottom pageComposer.
    readHomePanelMock.mockResolvedValueOnce({ panel: fakePanel("user-custom-plain", false) });
    window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
    await flushPromises();
    expect(mountedPanels).toHaveLength(2);
    expect(mountedPanels[1]).toEqual({
      useId: "home",
      panelId: "user-custom-plain",
      pageComposer: "bottom",
    });
    expect(wrapper.get("[data-testid='mock-panel-host']").attributes("data-panel-id")).toBe("user-custom-plain");

    // Switch to a custom home panel WITH an inline ConversationEntry -> should keep pageComposer: "none".
    readHomePanelMock.mockResolvedValueOnce({ panel: fakePanel("user-custom-inline", true) });
    window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
    await flushPromises();
    expect(mountedPanels).toHaveLength(3);
    expect(mountedPanels[2]).toEqual({
      useId: "home",
      panelId: "user-custom-inline",
      pageComposer: "none",
    });
  });

  it("shows recovery banner when custom home panel is unavailable and restores default workspace on click", async () => {
    readHomePanelMock.mockRejectedValueOnce(new Error("403 Forbidden"));
    saveHomePanelMock.mockImplementationOnce(async (homePanelId) => {
      expect(homePanelId).toBeNull();
      return { homePanelId: null };
    });
    readHomePanelMock.mockResolvedValueOnce({ panel: null });

    const { wrapper } = await mountHomeRoute();
    expect(wrapper.find("[data-testid='custom-home-unavailable']").exists()).toBe(true);
    expect(mountedPanels).toHaveLength(0);

    await wrapper.get("[data-testid='restore-default-home-btn']").trigger("click");
    await flushPromises();

    expect(saveHomePanelMock).toHaveBeenCalledWith(null);
    expect(wrapper.find("[data-testid='custom-home-unavailable']").exists()).toBe(false);
    expect(mountedPanels).toEqual([
      { useId: "home", panelId: "builtin-product-personal-workspace", pageComposer: "none" },
    ]);
  });

  it("shows localized recovery banner on custom home mount failure and restores default workspace even when resolve-entry initially returned the broken custom panel", async () => {
    const brokenPanelId = "broken-custom-home";
    resolvedEntryUse = { ...homeUse, panelId: brokenPanelId };
    failingPanelId = brokenPanelId;
    failingLoad = {
      status: "error",
      error: {
        code: PANEL_LOAD_ERROR_CODES.scriptRejected,
        message: "Application 'home' does not provide asset 'assets/4a/1-1-1.png'",
      },
    };
    readHomePanelMock.mockResolvedValueOnce({ panel: fakePanel(brokenPanelId, false) });
    saveHomePanelMock.mockImplementationOnce(async (homePanelId) => {
      expect(homePanelId).toBeNull();
      resolvedEntryUse = homeUse;
      failingPanelId = null;
      failingLoad = null;
      // Match real saveHomePanel(), which synchronously dispatches HOME_PREFERENCES_CHANGED.
      window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
      return { homePanelId: null };
    });
    readHomePanelMock.mockResolvedValueOnce({ panel: null });

    const { wrapper } = await mountHomeRoute();
    expect(wrapper.find("[data-testid='custom-home-mount-failed']").exists()).toBe(true);
    expect(wrapper.get("[data-testid='custom-home-mount-failed']").text())
      .toContain(workbenchI18n().global.t("home.customHomeMountFailed"));
    expect(wrapper.find("[data-testid='restore-default-home-btn']").exists()).toBe(true);
    // Keeps PanelHost mounted beneath the recovery banner so its shared 1202 ErrorDisplay remains visible.
    expect(wrapper.find("[data-testid='mock-panel-host']").exists()).toBe(true);

    const resolveBeforeRestore = resolveEntryCount;
    await wrapper.get("[data-testid='restore-default-home-btn']").trigger("click");
    await flushPromises();

    expect(saveHomePanelMock).toHaveBeenCalledWith(null);
    expect(resolveEntryCount).toBe(resolveBeforeRestore + 1);
    expect(readHomePanelMock).toHaveBeenCalledTimes(2);
    expect(wrapper.find("[data-testid='custom-home-mount-failed']").exists()).toBe(false);
    expect(mountedPanels.at(-1)).toEqual({
      useId: "home",
      panelId: "builtin-product-personal-workspace",
      pageComposer: "none",
    });
  });

  it("shows restore-default button when /home entry opening fails before PanelHost mounts and recovers on click", async () => {
    resolveEntryError = new Error("500 Internal Server Error");
    saveHomePanelMock.mockImplementationOnce(async (homePanelId) => {
      expect(homePanelId).toBeNull();
      resolveEntryError = null;
      resolvedEntryUse = homeUse;
      window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
      return { homePanelId: null };
    });
    readHomePanelMock.mockResolvedValueOnce({ panel: null });

    const { wrapper } = await mountHomeRoute();
    expect(wrapper.find("[data-testid='custom-home-mount-failed']").exists()).toBe(true);
    expect(wrapper.find("[data-testid='restore-default-home-btn']").exists()).toBe(true);
    expect(mountedPanels).toHaveLength(0);

    await wrapper.get("[data-testid='restore-default-home-btn']").trigger("click");
    await flushPromises();

    expect(saveHomePanelMock).toHaveBeenCalledWith(null);
    expect(wrapper.find("[data-testid='custom-home-mount-failed']").exists()).toBe(false);
    expect(mountedPanels).toEqual([
      { useId: "home", panelId: "builtin-product-personal-workspace", pageComposer: "none" },
    ]);
  });
});
