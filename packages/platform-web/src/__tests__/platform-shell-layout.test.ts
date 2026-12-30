import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { computed, defineComponent, h, inject, onUnmounted, ref, type Component } from "vue";
import { createI18n } from "vue-i18n";
import { createMemoryHistory, createRouter } from "vue-router";
import en from "element-plus/es/locale/lang/en";
import type { CatalogApplication } from "@ontomato/contracts/platform-identity";
import { providePlatformHost } from "@ontomato/platform-admin";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";
import publicEn from "@ontomato/platform-core/locales/en";
import PlatformShellLayout from "../PlatformShellLayout.vue";
import { FAVORITES_CHANGED, HOME_PREFERENCES_CHANGED } from "../features/home/api";
import { conversationAgentKey } from "../conversation-agent";


installWorkbenchI18n();

const catalogApps = ([
  { id: "application-gallery", kind: "native", path: "/applications", label: "Gallery" },
  { id: "agents", kind: "native", path: "/agents", label: "Agent platform" },
  { id: "app-a", kind: "connected", path: "/applications/app-a", label: "Sales" },
  { id: "app-b", kind: "connected", path: "/applications/app-b", label: "Inventory" },
] as const).map(({ id, kind, path, label }, sort): CatalogApplication => ({
  id, kind, names: { en: label }, descriptions: {},
  ownerService: "workbench", icon: "pages", rail: kind === "native" ? "top" : "shortcuts", category: "business", sort,
  entry: { path, renderer: kind === "native" ? (id === "agents" ? "agents" : "application-gallery") : undefined },
  scheduleAdapter: null, releaseId: null, entryPaths: [], panelUses: [],
}));

const builtCatalogApps: CatalogApplication[] = [
  ...Array.from({ length: 6 }, (_, index): CatalogApplication => ({
    id: `built-${index + 1}`,
    kind: "product",
    names: { en: `Built ${index + 1}` },
    descriptions: {},
    ownerService: "workbench",
    icon: "pages",
    rail: "shortcuts",
    category: "business",
    sort: index + 1,
    entry: { path: `/applications/built-${index + 1}`, renderer: "panels" },
    scheduleAdapter: null,
    releaseId: null,
    entryPaths: [`/applications/built-${index + 1}/main`],
    panelUses: [],
  })),
];

const topSection = '.rail-section[data-section="top"]';
const applicationsSection = '.rail-section[data-section="applications"]';
const agentsSection = '.rail-section[data-section="agents"]';
const retry = `${topSection} button[aria-label*="${publicEn.common.retry}"]`;
const sales = `${applicationsSection} button[data-tooltip="Sales"]`;
const agentId = (n: number) => `00000000-0000-4000-8000-00000000000${n}`;
const agent = (n: number, name: string, enabled = true) => ({
  id: agentId(n), name, description: "", icon: null, enabled, applicationId: "agents",
  attachments: { files: true, images: false },
});

async function mountShell(canEnter: (path: string) => boolean = () => true, agentPage?: Component) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: ["/home", "/agents/chat", "/ontology/objects", "/settings/general", "/applications", "/applications/app-a", "/applications/app-b"].map((path) => ({
      path, component: path === "/agents/chat" && agentPage ? agentPage : { render: () => h("div", { "data-page": path }) },
    })),
  });
  await router.push("/home");
  const locale = ref("en");
  const i18n = createI18n({ legacy: false, locale: "en", messages: { en: publicEn, "zh-TW": publicEn, ar: publicEn } });
  const host = {
    access: { ready: true, error: null, canEnter, verifyEntry: async () => "allowed", load: async () => {} },
    navigation: computed(() => ({ groups: [], pages: [] })),
    account: null,
    preferences: {
      locales: ["en", "zh-TW", "ar"],
      locale,
      setLocale: (next: string) => {
        locale.value = next;
        i18n.global.locale.value = next as "en" | "zh-TW" | "ar";
      },
      theme: ref<"light" | "dark">("light"),
      setTheme: () => {},
    },
    blocked: computed(() => null),
  };
  const wrapper = mount(PlatformShellLayout, {
    attachTo: document.body,
    props: { renderers: { "application-gallery": { sections: [] } } },
    global: {
      plugins: [router, i18n],
      provide: providePlatformHost(host as never),
    },
  });
  await flushPromises();
  return { wrapper, router, host };
}

describe("PlatformShellLayout home shortcuts refresh", () => {
  const failureReason = "Home preferences store is unavailable";
  let homeRequests: string[] = [];
  let favorites: Array<{ kind: "application" | "agent"; id: string }> = [];
  let railDefaults: Array<{ kind: "application" | "agent"; id: string }> = [];
  let activeCatalog: CatalogApplication[] = catalogApps;
  let putRequests: Array<{ path: string; body: unknown }> = [];
  let saveFails = false;
  let homeFails = false;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    homeRequests = [];
    favorites = [{ kind: "application", id: "app-a" }];
    railDefaults = [];
    activeCatalog = catalogApps;
    putRequests = [];
    saveFails = false;
    homeFails = false;
    vi.stubGlobal("fetch", async (input: string | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname === "/api/platform/home") {
        homeRequests.push(url.pathname + url.search);
        if (homeFails) return Response.json({ error: { message: failureReason } }, { status: 500 });
        return Response.json({ favorites, dashboardIds: [], railDefaults, recentApplications: [], recentConversations: [] });
      }
      if (url.pathname === "/api/platform/home/favorites" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body ?? "{}")) as { items: typeof favorites };
        putRequests.push({ path: url.pathname, body });
        if (saveFails) return Response.json({ error: { message: "Save failed" } }, { status: 500 });
        favorites = body.items;
        return Response.json({ items: favorites });
      }
      if (url.pathname === "/api/assistant/agents" && url.searchParams.get("applicationId") === "agents") {
        return Response.json({ agents: [agent(1, "Analyst"), agent(2, "Retired", false), agent(3, "Writer")] });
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
    const { wrapper, router } = await mountShell();
    try {
      expect(wrapper.find('[data-page="/home"]').exists()).toBe(true);
      const retryButton = wrapper.get(retry);
      expect(retryButton.find("svg").exists()).toBe(true);
      await retryButton.trigger("mouseenter");
      await vi.waitFor(() => {
        const tip = document.querySelector('[role="tooltip"]')?.textContent ?? "";
        expect(tip).toContain(publicEn.platform.errorGenericFallback);
        expect(tip).not.toContain(failureReason);
      });

      await wrapper.get(`${topSection} button[data-tooltip="Gallery"]`).trigger("click");
      await flushPromises();
      expect(router.currentRoute.value.path).toBe("/applications");

      homeFails = false;
      await wrapper.get(retry).trigger("click");
      await flushPromises();
      expect(homeRequests).toHaveLength(2);
      expect(wrapper.find(retry).exists()).toBe(false);
      expect(wrapper.find(sales).exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it("reads /api/platform/home on mount and HOME_PREFERENCES_CHANGED without re-fetching on route changes", async () => {
    const { wrapper, router } = await mountShell();
    try {
      expect(homeRequests).toEqual(["/api/platform/home"]);
      expect(wrapper.find(sales).exists()).toBe(true);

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
      favorites = [{ kind: "application", id: "app-a" }, { kind: "application", id: "app-b" }];
      window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
      await flushPromises();
      expect(homeRequests).toHaveLength(2);
      expect(wrapper.find(`${applicationsSection} button[data-tooltip="Inventory"]`).exists()).toBe(true);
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
  ])("keeps the last successful shortcuts when a refresh fails ($state)", async ({ favorites: ids }) => {
    favorites = ids.map(id => ({ kind: "application" as const, id }));
    vi.spyOn(console, "error").mockImplementation(() => {});
    const { wrapper } = await mountShell();
    try {
      homeFails = true;
      window.dispatchEvent(new Event(HOME_PREFERENCES_CHANGED));
      await flushPromises();
      expect(homeRequests).toHaveLength(2);
      expect(wrapper.find(retry).exists()).toBe(false);
      expect(wrapper.find(sales).exists()).toBe(ids.length > 0);
    } finally {
      wrapper.unmount();
    }
  });

  it("shows the domain's defaults ahead of the reader's favorites, without repeating one in both", async () => {
    railDefaults = [{ kind: "application", id: "app-b" }, { kind: "agent", id: agentId(1) }];
    favorites = [{ kind: "application", id: "app-a" }, { kind: "application", id: "app-b" }, { kind: "agent", id: agentId(2) }, { kind: "agent", id: agentId(3) }];
    const { wrapper, router } = await mountShell();
    try {
      const titles = (section: string) => wrapper.findAll(`${section} .rail-row`).map(row => row.attributes("data-tooltip"));
      expect(titles(applicationsSection)).toEqual(["Inventory", "Sales"]);
      // A disabled agent is not offered, so a favorite naming it is not shown.
      expect(titles(agentsSection)).toEqual(["Analyst", "Writer"]);
      // Only the reader's own rows can be dragged.
      expect(wrapper.get('li[data-app-id="app-b"]').attributes("draggable")).toBe("false");

      await wrapper.get(`${agentsSection} button[data-tooltip="Writer"]`).trigger("click");
      await flushPromises();
      expect(router.currentRoute.value.fullPath).toBe(`/agents/chat?agentId=${agentId(3)}`);
    } finally {
      wrapper.unmount();
    }
  });

  it("shows the open off-rail application as one replaceable temporary row and pins it into favorites", async () => {
    favorites = [];
    localStorage.setItem("ontomato.platform.railCollapsed", "false");
    const { wrapper, router } = await mountShell();
    try {
      await router.push("/applications/app-a");
      await flushPromises();
      expect(wrapper.find('li[data-app-id="app-a"] .rail-pin').exists()).toBe(true);
      expect(wrapper.find('li[data-app-id="app-a"] .rail-item').classes()).toContain("temporary");

      await router.push("/applications/app-b");
      await flushPromises();
      expect(wrapper.find('li[data-app-id="app-a"]').exists()).toBe(false);
      const temporary = wrapper.get('li[data-app-id="app-b"] .rail-item');
      expect(temporary.classes()).toContain("temporary");
      expect(temporary.find(".rail-pin").exists()).toBe(true);

      await router.push("/home");
      await flushPromises();
      expect(wrapper.find('li[data-app-id="app-b"]').exists()).toBe(true);

      await wrapper.get('li[data-app-id="app-b"] .rail-pin').trigger("click");
      await flushPromises();
      expect(putRequests.at(-1)).toEqual({
        path: "/api/platform/home/favorites",
        body: { items: [{ kind: "application", id: "app-b" }] },
      });
      const pinned = wrapper.get('li[data-app-id="app-b"] .rail-item');
      expect(pinned.classes()).not.toContain("temporary");
      expect(pinned.find(".rail-unpin").exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it("does not carry a temporary row into a fresh login in the same tab", async () => {
    favorites = [];
    localStorage.setItem("data_agent_token", "login-a");
    const first = await mountShell();
    try {
      await first.router.push("/applications/app-a");
      await flushPromises();
      expect(first.wrapper.find('li[data-app-id="app-a"] .rail-item.temporary').exists()).toBe(true);
    } finally {
      first.wrapper.unmount();
    }

    localStorage.setItem("data_agent_token", "login-b");
    const second = await mountShell();
    try {
      expect(second.wrapper.find('li[data-app-id="app-a"]').exists()).toBe(false);
    } finally {
      second.wrapper.unmount();
    }
  });

  it("keeps the agent platform marked when it was opened itself, whichever agent its conversation reports", async () => {
    favorites = [];
    localStorage.setItem("ontomato.platform.railCollapsed", "false");
    const probe = defineComponent({
      setup() {
        const report = inject(conversationAgentKey)?.claim("agents");
        report?.update(agentId(3));
        onUnmounted(() => report?.release());
        return () => h("div", { "data-page": "/agents/chat" });
      },
    });
    const { wrapper, router } = await mountShell(() => true, probe);
    try {
      await router.push("/home");
      await flushPromises();
      await router.push("/agents/chat");
      await flushPromises();
      expect(wrapper.find(`li[data-app-id="agent:${agentId(3)}"]`).exists()).toBe(false);
      expect(wrapper.get('li[data-app-id="agents"] .rail-row').classes()).toContain("active");
    } finally {
      wrapper.unmount();
    }
  });

  it("shows an agent opened by its address as the agents section's temporary row", async () => {
    favorites = [];
    localStorage.setItem("ontomato.platform.railCollapsed", "false");
    const probe = defineComponent({
      setup() {
        const report = inject(conversationAgentKey)?.claim("agents");
        report?.update(agentId(3));
        onUnmounted(() => report?.release());
        return () => h("div", { "data-page": "/agents/chat" });
      },
    });
    const { wrapper, router } = await mountShell(() => true, probe);
    try {
      await router.push(`/agents/chat?agentId=${agentId(3)}`);
      await flushPromises();
      const temporary = wrapper.get(`li[data-app-id="agent:${agentId(3)}"] .rail-item`);
      expect(temporary.classes()).toContain("temporary");
      expect(temporary.classes()).toContain("active");
      // Like an application's row, an agent's row opens on its own where the agent opens (its conversation).
      expect(wrapper.get(`li[data-app-id="agent:${agentId(3)}"] .rail-standalone`).attributes("href")).toContain(`agentId=${agentId(3)}`);

      await router.push("/home");
      await flushPromises();
      expect(wrapper.find(`li[data-app-id="agent:${agentId(3)}"]`).exists()).toBe(true);

      await wrapper.get(`li[data-app-id="agent:${agentId(3)}"] .rail-pin`).trigger("click");
      await flushPromises();
      expect(putRequests.at(-1)).toEqual({
        path: "/api/platform/home/favorites",
        body: { items: [{ kind: "agent", id: agentId(3) }] },
      });
    } finally {
      wrapper.unmount();
    }
  });

  it("writes an unpin back as the whole favorites list and turns the still-open row back into the temporary one", async () => {
    localStorage.setItem("ontomato.platform.railCollapsed", "false");
    const { wrapper, router } = await mountShell();
    try {
      await router.push("/applications/app-a");
      await flushPromises();
      const personal = wrapper.get('li[data-app-id="app-a"] .rail-item');
      expect(personal.classes()).not.toContain("temporary");
      expect(personal.find(".rail-unpin").exists()).toBe(true);

      await wrapper.get('li[data-app-id="app-a"] .rail-unpin').trigger("click");
      await flushPromises();
      expect(putRequests.at(-1)).toEqual({ path: "/api/platform/home/favorites", body: { items: [] } });
      const temporary = wrapper.get('li[data-app-id="app-a"] .rail-item');
      expect(temporary.classes()).toContain("temporary");
      expect(temporary.find(".rail-pin").exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it("writes a drag back as the whole favorites list, keeping the favorites it did not show, and rolls back on failure", async () => {
    activeCatalog = [...catalogApps, ...builtCatalogApps];
    railDefaults = [{ kind: "application", id: "built-2" }];
    favorites = [
      { kind: "application", id: "built-1" },
      { kind: "agent", id: agentId(1) },
      { kind: "application", id: "built-2" },
      { kind: "application", id: "missing-app" },
      { kind: "application", id: "built-3" },
      { kind: "application", id: "built-4" },
    ];
    const refreshes = vi.fn();
    window.addEventListener(FAVORITES_CHANGED, refreshes);
    const { wrapper } = await mountShell();
    try {
      const row4 = wrapper.get('li[data-app-id="built-4"]');
      const row1 = wrapper.get('li[data-app-id="built-1"]');
      vi.spyOn(row1.element, "getBoundingClientRect").mockReturnValue({
        top: 100, bottom: 136, height: 36, left: 0, right: 200, width: 200, x: 0, y: 100, toJSON: () => ({}),
      });
      await row4.trigger("dragstart");
      await row1.trigger("dragover", { clientY: 105 });
      await row1.trigger("drop", { clientY: 105 });
      await flushPromises();

      expect(putRequests).toEqual([{
        path: "/api/platform/home/favorites",
        body: { items: [
          { kind: "application", id: "built-4" },
          { kind: "agent", id: agentId(1) },
          { kind: "application", id: "built-2" },
          { kind: "application", id: "missing-app" },
          { kind: "application", id: "built-1" },
          { kind: "application", id: "built-3" },
        ] },
      }]);
      // A page showing the favorites reads them again.
      expect(refreshes).toHaveBeenCalledTimes(1);

      saveFails = true;
      vi.spyOn(console, "error").mockImplementation(() => {});
      const personal = () => wrapper.findAll(`${applicationsSection} li[draggable="true"]`).map(row => row.attributes("data-app-id"));
      expect(personal()).toEqual(["built-4", "built-1", "built-3"]);
      const row3 = wrapper.get('li[data-app-id="built-3"]');
      const row4After = wrapper.get('li[data-app-id="built-4"]');
      vi.spyOn(row4After.element, "getBoundingClientRect").mockReturnValue({
        top: 100, bottom: 136, height: 36, left: 0, right: 200, width: 200, x: 0, y: 100, toJSON: () => ({}),
      });
      await row3.trigger("dragstart");
      await row4After.trigger("dragover", { clientY: 105 });
      await row4After.trigger("drop", { clientY: 105 });
      await flushPromises();
      expect(personal()).toEqual(["built-4", "built-1", "built-3"]);
    } finally {
      window.removeEventListener(FAVORITES_CHANGED, refreshes);
      wrapper.unmount();
    }
  });
  it("shows no agent rows to a reader who may not open the conversation", async () => {
    railDefaults = [{ kind: "agent", id: agentId(1) }];
    const { wrapper } = await mountShell(path => path !== "/agents/chat");
    try {
      expect(wrapper.find(agentsSection).exists()).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it("keeps an earlier drag when another section is dragged before the first save returns", async () => {
    activeCatalog = [...catalogApps, ...builtCatalogApps];
    favorites = [
      { kind: "application", id: "built-1" }, { kind: "application", id: "built-2" },
      { kind: "agent", id: agentId(1) }, { kind: "agent", id: agentId(3) },
    ];
    const pending: Array<() => void> = [];
    const realFetch = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: string | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname === "/api/platform/home/favorites" && init?.method === "PUT") {
        await new Promise<void>(resolve => pending.push(resolve));
      }
      return realFetch(input, init);
    });
    const { wrapper } = await mountShell();
    try {
      const drag = async (from: string, onto: string) => {
        const target = wrapper.get(`li[data-app-id="${onto}"]`);
        vi.spyOn(target.element, "getBoundingClientRect").mockReturnValue({
          top: 100, bottom: 136, height: 36, left: 0, right: 200, width: 200, x: 0, y: 100, toJSON: () => ({}),
        });
        await wrapper.get(`li[data-app-id="${from}"]`).trigger("dragstart");
        await target.trigger("dragover", { clientY: 105 });
        await target.trigger("drop", { clientY: 105 });
        await flushPromises();
      };
      await drag("built-2", "built-1");
      await drag(`agent:${agentId(3)}`, `agent:${agentId(1)}`);
      pending.splice(0).forEach(resolve => resolve());
      await flushPromises();
      expect(putRequests.at(-1)).toEqual({
        path: "/api/platform/home/favorites",
        body: { items: [
          { kind: "application", id: "built-2" }, { kind: "application", id: "built-1" },
          { kind: "agent", id: agentId(3) }, { kind: "agent", id: agentId(1) },
        ] },
      });
    } finally {
      wrapper.unmount();
    }
  });

  it("reloads navigation catalog and rail agents without re-reading shortcuts or blocking on transient refresh failure when the UI locale changes", async () => {
    activeCatalog = catalogApps.map((app) => ({
      ...app,
      names: {
        en: app.names.en,
        "zh-TW": app.id === "app-a" ? "銷售" : app.id === "agents" ? "智慧體平台" : app.names.en,
        ar: app.id === "app-a" ? "المبيعات" : app.id === "agents" ? "منصة الوكلاء" : app.names.en,
      },
    }));
    railDefaults = [{ kind: "agent", id: agentId(1) }];
    favorites = [{ kind: "application", id: "app-a" }];
    let currentAgentName = "Analyst";
    let catalogFetches = 0;
    let agentFetches = 0;
    let failCatalog = false;
    const baseFetch = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: string | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname === "/api/data-query/platform/applications") {
        catalogFetches += 1;
        if (failCatalog) return Response.json({ success: false, message: "Temporary outage" }, { status: 503 });
        return Response.json({ success: true, data: activeCatalog });
      }
      if (url.pathname === "/api/assistant/agents" && url.searchParams.get("applicationId") === "agents") {
        agentFetches += 1;
        return Response.json({ agents: [agent(1, currentAgentName)] });
      }
      return baseFetch(input, init);
    });

    const { wrapper, host } = await mountShell();
    try {
      expect(wrapper.get(`${applicationsSection} .rail-row`).attributes("data-tooltip")).toBe("Sales");
      expect(wrapper.get(`${agentsSection} .rail-row`).attributes("data-tooltip")).toBe("Analyst");
      const initialCatalogFetches = catalogFetches;
      const initialAgentFetches = agentFetches;
      const initialHomeFetches = homeRequests.length;

      currentAgentName = "分析助手";
      host.preferences.setLocale("zh-TW");
      await flushPromises();

      expect(catalogFetches).toBe(initialCatalogFetches + 1);
      expect(agentFetches).toBe(initialAgentFetches + 1);
      // Home shortcuts carry ID references only, so switching locale must not race with in-flight favorite saves.
      expect(homeRequests.length).toBe(initialHomeFetches);
      expect(wrapper.get(`${applicationsSection} .rail-row`).attributes("data-tooltip")).toBe("銷售");
      expect(wrapper.get(`${agentsSection} .rail-row`).attributes("data-tooltip")).toBe("分析助手");

      // A transient catalog failure during locale refresh keeps the active page mounted instead of blocking the shell.
      vi.spyOn(console, "error").mockImplementation(() => {});
      failCatalog = true;
      currentAgentName = "مساعد التحليل";
      host.preferences.setLocale("ar");
      await flushPromises();

      expect(catalogFetches).toBe(initialCatalogFetches + 2);
      expect(agentFetches).toBe(initialAgentFetches + 2);
      expect(homeRequests.length).toBe(initialHomeFetches);
      expect(wrapper.find(".platform-blocked").exists()).toBe(false);
      expect(wrapper.get(`${applicationsSection} .rail-row`).attributes("data-tooltip")).toBe("المبيعات");
      expect(wrapper.get(`${agentsSection} .rail-row`).attributes("data-tooltip")).toBe("مساعد التحليل");
    } finally {
      wrapper.unmount();
    }
  });
});
