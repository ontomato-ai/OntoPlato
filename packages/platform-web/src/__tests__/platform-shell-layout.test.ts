import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { computed, h, ref } from "vue";
import { createI18n } from "vue-i18n";
import { createMemoryHistory, createRouter } from "vue-router";
import en from "element-plus/es/locale/lang/en";
import type { CatalogApplication } from "@ontomato/contracts/platform-identity";
import { providePlatformHost } from "@ontomato/platform-admin";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";
import publicEn from "@ontomato/platform-core/locales/en";
import PlatformShellLayout from "../PlatformShellLayout.vue";
import { HOME_PREFERENCES_CHANGED } from "../features/home/api";


installWorkbenchI18n();

const catalogApps = ([
  { id: "application-gallery", kind: "native", path: "/applications", label: "Gallery" },
  { id: "app-a", kind: "connected", path: "/applications/app-a", label: "Sales" },
  { id: "app-b", kind: "connected", path: "/applications/app-b", label: "Inventory" },
] as const).map(({ id, kind, path, label }, sort): CatalogApplication => ({
  id, kind, names: { en: label }, descriptions: {},
  ownerService: "workbench", icon: "pages", rail: "top", category: "business", sort,
  entry: { path, renderer: kind === "native" ? "application-gallery" : undefined },
  scheduleAdapter: null, releaseId: null, entryPaths: [], panelUses: [],
}));

const builtCatalogApps: CatalogApplication[] = [
  {
    id: "app-builder",
    kind: "native",
    names: { en: "App Builder" },
    descriptions: {},
    ownerService: "workbench",
    icon: "builder",
    rail: "apps",
    category: "build",
    sort: 0,
    entry: { path: "/app-builder", renderer: "app-builder" },
    scheduleAdapter: null,
    releaseId: null,
    entryPaths: [],
    panelUses: [],
  },
  ...Array.from({ length: 6 }, (_, index): CatalogApplication => ({
    id: `built-${index + 1}`,
    kind: "product",
    names: { en: `Built ${index + 1}` },
    descriptions: {},
    ownerService: "workbench",
    icon: "pages",
    rail: "apps",
    category: "business",
    sort: index + 1,
    entry: { path: `/applications/built-${index + 1}`, renderer: "panels" },
    scheduleAdapter: null,
    releaseId: null,
    entryPaths: [`/applications/built-${index + 1}/main`],
    panelUses: [],
  })),
];

const shortcutsSection = '.rail-section[data-section="top"]';
const retry = `${shortcutsSection} button[aria-label*="${publicEn.common.retry}"]`;
const sales = 'button[title="Sales"]';

async function mountShell() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: ["/home", "/agents/chat", "/ontology/objects", "/settings/general", "/applications"].map((path) => ({
      path, component: { render: () => h("div", { "data-page": path }) },
    })),
  });
  await router.push("/home");
  const host = {
    access: { ready: true, error: null, canEnter: () => true, verifyEntry: async () => "allowed", load: async () => {} },
    navigation: computed(() => ({ groups: [], pages: [] })),
    account: null,
    preferences: {
      locales: ["en"], locale: ref("en"), setLocale: () => {}, theme: ref<"light" | "dark">("light"), setTheme: () => {},
    },
    blocked: computed(() => null),
  };
  const wrapper = mount(PlatformShellLayout, {
    attachTo: document.body,
    props: { renderers: { "application-gallery": { sections: [] } } },
    global: {
      plugins: [router, createI18n({ legacy: false, locale: "en", messages: { en: publicEn } })],
      provide: providePlatformHost(host as never),
    },
  });
  await flushPromises();
  return { wrapper, router, shortcuts: () => wrapper.get(shortcutsSection) };
}

describe("PlatformShellLayout home shortcuts refresh", () => {
  const failureReason = "Home preferences store is unavailable";
  let homeRequests: string[] = [];
  let favoriteIds: string[] = [];
  let savedBuiltAppOrder: string[] = [];
  let activeCatalog: CatalogApplication[] = catalogApps;
  let putRequests: Array<{ path: string; body: unknown }> = [];
  let saveOrderFails = false;
  let homeFails = false;

  beforeEach(() => {
    localStorage.clear();
    homeRequests = [];
    favoriteIds = ["app-a"];
    savedBuiltAppOrder = [];
    activeCatalog = catalogApps;
    putRequests = [];
    saveOrderFails = false;
    homeFails = false;
    vi.stubGlobal("fetch", async (input: string | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname === "/api/platform/home") {
        homeRequests.push(url.pathname + url.search);
        if (homeFails) return Response.json({ error: { message: failureReason } }, { status: 500 });
        return Response.json({
          favorites: favoriteIds.map((id) => ({ kind: "application", id })),
          dashboardIds: [],
          builtAppOrder: savedBuiltAppOrder,
          recentApplications: [],
          recentConversations: [],
        });
      }
      if (url.pathname === "/api/platform/home/built-app-order" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body ?? "{}")) as { ids: string[] };
        putRequests.push({ path: url.pathname, body });
        if (saveOrderFails) return Response.json({ error: { message: "Save failed" } }, { status: 500 });
        savedBuiltAppOrder = [...body.ids];
        return Response.json({ ids: savedBuiltAppOrder });
      }
      if (url.pathname === "/api/platform/home/favorites" && init?.method === "PUT") {
        putRequests.push({ path: url.pathname, body: JSON.parse(String(init.body ?? "{}")) });
        return Response.json({ items: [] });
      }
      if (url.pathname === "/api/data-query/platform/applications") {
        return Response.json({ success: true, data: activeCatalog });
      }
      if (url.pathname === "/api/platform/home/applications/application-gallery/open") {
        return Response.json({ applicationId: "application-gallery", lastOpenedAt: "2026-11-27T00:00:00Z" });
      }
      return Response.json({});
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows an initial read failure where shortcuts belong and retries without blocking navigation", async () => {
    homeFails = true;
    vi.spyOn(console, "error").mockImplementation(() => {});
    const { wrapper, router, shortcuts } = await mountShell();
    try {
      expect(wrapper.find('[data-page="/home"]').exists()).toBe(true);
      const retryButton = wrapper.get(retry);
      expect(retryButton.find("svg").exists()).toBe(true);
      await retryButton.trigger("mouseenter");
      await vi.waitFor(() => {
        expect(document.querySelector('[role="tooltip"]')?.textContent).toContain(failureReason);
      });

      await shortcuts().get('button[title="Gallery"]').trigger("click");
      await flushPromises();
      expect(router.currentRoute.value.path).toBe("/applications");

      homeFails = false;
      await wrapper.get(retry).trigger("click");
      await flushPromises();
      expect(homeRequests).toHaveLength(2);
      expect(wrapper.find(retry).exists()).toBe(false);
      expect(shortcuts().find(sales).exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it("reads /api/platform/home on mount and HOME_PREFERENCES_CHANGED without re-fetching on route changes", async () => {
    const { wrapper, router, shortcuts } = await mountShell();
    try {
      expect(homeRequests).toEqual(["/api/platform/home"]);
      expect(shortcuts().find(sales).exists()).toBe(true);

      // Routine route changes must not re-fetch /api/platform/home.
      await router.push("/agents/chat");
      await flushPromises();
      await router.push("/ontology/objects");
      await flushPromises();
      await router.push("/settings/general");
      await flushPromises();
      await router.push("/home");
      await flushPromises();
      expect(homeRequests).toEqual(["/api/platform/home"]);

      // Explicit shortcut preference changes still refresh pinned applications.
      favoriteIds = ["app-a", "app-b"];
      window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
      await flushPromises();
      expect(homeRequests).toHaveLength(2);
      expect(shortcuts().find('button[title="Inventory"]').exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }

    // Listener is removed on unmount.
    window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
    await flushPromises();
    expect(homeRequests).toHaveLength(2);
  });

  it.each([
    { state: "pinned", favorites: ["app-a"] },
    { state: "empty", favorites: [] },
  ])("keeps the last successful shortcuts when a refresh fails ($state)", async ({ favorites }) => {
    favoriteIds = favorites;
    vi.spyOn(console, "error").mockImplementation(() => {});
    const { wrapper, shortcuts } = await mountShell();
    try {
      homeFails = true;
      window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
      await flushPromises();
      expect(homeRequests).toHaveLength(2);
      expect(wrapper.find(retry).exists()).toBe(false);
      expect(shortcuts().find(sales).exists()).toBe(favorites.length > 0);
    } finally {
      wrapper.unmount();
    }
  });

  it("loads builtAppOrder from home state, persists drag-reorder via PUT /built-app-order without touching favorites, and rolls back on failure", async () => {
    activeCatalog = [...catalogApps, ...builtCatalogApps];
    savedBuiltAppOrder = ["built-3", "built-1"];
    const { wrapper } = await mountShell();
    try {
      const builderLabels = () =>
        wrapper.findAll('.rail-section[data-section="builders"] .rail-label').map((el) => el.text().trim());
      // Ordered apps come first, then unlisted built apps in catalog order, folded at 5 + More (1).
      expect(builderLabels()).toEqual(["Built 3", "Built 1", "Built 2", "Built 4", "Built 5", publicEn.common.more]);

      // Expand More to drag Built 6 into the top 5 (before Built 3).
      await wrapper.get(".rail-more-toggle").trigger("click");
      expect(builderLabels()).toEqual([
        "Built 3",
        "Built 1",
        "Built 2",
        "Built 4",
        "Built 5",
        "Built 6",
        publicEn.common.collapse,
      ]);

      const row6 = wrapper.get('li[data-app-id="built-6"]');
      const row3 = wrapper.get('li[data-app-id="built-3"]');
      vi.spyOn(row3.element, "getBoundingClientRect").mockReturnValue({
        top: 100, bottom: 136, height: 36, left: 0, right: 200, width: 200, x: 0, y: 100, toJSON: () => ({}),
      });
      await row6.trigger("dragstart");
      await row3.trigger("dragover", { clientY: 105 });
      await row3.trigger("drop", { clientY: 105 });
      await flushPromises();

      expect(putRequests).toEqual([
        {
          path: "/api/platform/home/built-app-order",
          body: { ids: ["built-6", "built-3", "built-1", "built-2", "built-4", "built-5"] },
        },
      ]);
      // Collapsing More keeps Built 6 visible in the top 5 and folds Built 5.
      await wrapper.get(".rail-more-toggle").trigger("click");
      expect(builderLabels()).toEqual(["Built 6", "Built 3", "Built 1", "Built 2", "Built 4", publicEn.common.more]);

      // A failed save reverts back to the last confirmed server order.
      saveOrderFails = true;
      vi.spyOn(console, "error").mockImplementation(() => {});
      const row4 = wrapper.get('li[data-app-id="built-4"]');
      const row6After = wrapper.get('li[data-app-id="built-6"]');
      vi.spyOn(row6After.element, "getBoundingClientRect").mockReturnValue({
        top: 100, bottom: 136, height: 36, left: 0, right: 200, width: 200, x: 0, y: 100, toJSON: () => ({}),
      });
      await row4.trigger("dragstart");
      await row6After.trigger("dragover", { clientY: 105 });
      await row6After.trigger("drop", { clientY: 105 });
      await flushPromises();

      expect(builderLabels()).toEqual(["Built 6", "Built 3", "Built 1", "Built 2", "Built 4", publicEn.common.more]);
    } finally {
      wrapper.unmount();
    }
  });
});
