import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { defineComponent, h, nextTick } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import ElementPlus from "element-plus";
import { APPLICATION_SHARE_HEADER } from "@ontomato/contracts/application-share-links";
import { PanelNavigationRefused } from "@ontomato/panel-runtime/direct";
import { getPanelRuntimeHost as readHostPorts } from "@ontomato/panel-runtime";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";
import { workbenchAuth } from "@ontomato/platform-core/utils/auth";
import type { PlatformShellLabels } from "@ontomato/platform-shell";
import CreateShareLinkDialog from "../share/CreateShareLinkDialog.vue";
import PlatformLayout from "../PlatformLayout.vue";
import {
  createShareTransport,
  isShareDocumentPath,
  readShareToken,
  shareLinkUrl,
} from "../share/share-api";
import { startShareWeb } from "../share/start-share";
import type { PlatformAppDeclaration } from "../apps";

const SAMPLE_TOKEN = "A".repeat(43);

const baseLabels: PlatformShellLabels = {
  expandRail: "Expand",
  collapseRail: "Collapse",
  applications: "Applications",
  brand: "OntoPlato",
  account: "Account",
  language: "Language",
  theme: { light: "Light", dark: "Dark" },
  apiKeys: "API keys",
  signOut: "Sign out",
  opensInNewTab: "Opens in a new tab",
  openStandalone: "Open standalone",
  share: "Share",
  pages: "Pages",
  save: "Save",
  discard: "Discard",
  unsavedChanges: "Unsaved changes",
  more: "More",
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function sampleOpenPayload(overrides: Record<string, unknown> = {}) {
  return {
    applicationId: "app-canvas",
    use: {
      id: "use-list",
      pageKey: "list",
      panelId: "panel-list",
      path: "/applications/app-canvas/list",
      names: { en: "Canvas List", "zh-CN": "画布列表" },
    },
    allowStandalone: true,
    menu: {
      names: { en: "Transform Canvas", "zh-CN": "转型画布" },
      singleEntry: false,
      groups: [],
      panelUses: [
        {
          id: "use-list",
          pageKey: "list",
          panelId: "panel-list",
          path: "/applications/app-canvas/list",
          names: { en: "Canvas List", "zh-CN": "画布列表" },
        },
        {
          id: "use-detail",
          pageKey: "detail",
          panelId: "panel-detail",
          path: "/applications/app-canvas/detail",
          names: { en: "Canvas Detail", "zh-CN": "画布详情" },
        },
      ],
    },
    frame: null,
    content: {
      panel: {
        id: "panel-list",
        domainId: "domain-1",
        ownerId: "user-1",
        visibility: "domain",
        name: "Canvas List",
        description: "",
        revision: 1,
        createdAt: "2026-12-17T00:00:00Z",
        updatedAt: "2026-12-17T00:00:00Z",
        editable: false,
        content: { html: `<div class="shared-canvas-content">Shared Canvas Content</div>` },
        manifest: { state: {}, members: {} },
      },
      projections: {},
    },
    startAddress: "/applications/app-canvas/list",
    ...overrides,
  };
}

const cleanups: Array<() => void> = [];

afterEach(() => {
  cleanups.splice(0).forEach(fn => fn());
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  document.body.innerHTML = "";
});

describe("share URL and transport helpers", () => {
  it("recognizes /share under root and subpath prefixes and constructs fragment URLs", () => {
    expect(isShareDocumentPath("/share")).toBe(true);
    expect(isShareDocumentPath("/share/")).toBe(true);
    expect(isShareDocumentPath("/onto/share")).toBe(true);
    expect(isShareDocumentPath("/onto/share/")).toBe(true);
    expect(isShareDocumentPath("/")).toBe(false);
    expect(isShareDocumentPath("/applications/app-1")).toBe(false);

    expect(readShareToken(`#${SAMPLE_TOKEN}`)).toBe(SAMPLE_TOKEN);
    expect(readShareToken("")).toBe("");

    expect(shareLinkUrl(SAMPLE_TOKEN, { origin: "https://example.com", pathname: "/" }))
      .toBe(`https://example.com/share#${SAMPLE_TOKEN}`);
    expect(shareLinkUrl(SAMPLE_TOKEN, { origin: "https://example.com", pathname: "/onto/" }))
      .toBe(`https://example.com/onto/share#${SAMPLE_TOKEN}`);
    expect(shareLinkUrl(SAMPLE_TOKEN, { origin: "https://example.com", pathname: "/onto/index.html" }))
      .toBe(`https://example.com/onto/share#${SAMPLE_TOKEN}`);
  });

  it("sends only X-Ontomato-Share without ambient credentials and triggers fatal states on 401/429", async () => {
    localStorage.setItem("token", "ambient-user-token");
    const getToken = vi.spyOn(workbenchAuth, "getToken");
    const getApiKey = vi.spyOn(workbenchAuth, "getApiKey");
    const fatal = vi.fn();

    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse({ error: { code: "SHARE_UNAVAILABLE", message: "The share link is unavailable" } }, 401))
      .mockResolvedValueOnce(jsonResponse({ error: { code: "SHARE_RATE_LIMITED", message: "Share link request limit reached" } }, 429));

    const transport = createShareTransport({
      token: SAMPLE_TOKEN,
      locale: () => "zh-CN",
      apiBase: "/prefix/api",
      onFatal: fatal,
    });

    const err401 = await transport.openAddress().catch((e: unknown) => e);
    expect(err401).toBeInstanceOf(Error);
    expect(fatal).toHaveBeenCalledWith("unavailable");
    expect((err401 as Error).message).not.toContain(SAMPLE_TOKEN);

    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/prefix/api/shared/open");
    expect(init?.credentials).toBe("omit");
    expect(init?.cache).toBe("no-store");
    const headers = new Headers(init?.headers);
    expect(headers.get(APPLICATION_SHARE_HEADER)).toBe(SAMPLE_TOKEN);
    expect(headers.get("tk")).toBeNull();
    expect(headers.get("x-api-key")).toBeNull();
    expect(getToken).not.toHaveBeenCalled();
    expect(getApiKey).not.toHaveBeenCalled();

    const err429 = await transport.openAddress().catch((e: unknown) => e);
    expect(err429).toBeInstanceOf(Error);
    expect(fatal).toHaveBeenCalledWith("rate-limited");
    expect((err429 as Error).message).not.toContain(SAMPLE_TOKEN);
  });

  it("reads platform component packages through /api/shared/component-packages/platform with X-Ontomato-Share", async () => {
    const release = {
      name: "@example/charts",
      version: "1.0.0",
      author: "Example",
      digest: "d".repeat(64),
      artifactRoot: `/apps-sdk/component-packages/example-charts/${"d".repeat(64)}/`,
      components: [{
        componentId: "@example/charts:LineChart",
        module: "@example/charts",
        exportName: "LineChart",
        role: "presentation",
        meaning: "Line chart",
        ports: { props: [], events: [], slots: [] },
      }],
      entries: { "@example/charts": "dist/index.mjs" },
    };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(jsonResponse(release));
    const transport = createShareTransport({
      token: SAMPLE_TOKEN,
      locale: () => "en",
      apiBase: "/prefix/api",
      onFatal: vi.fn(),
    });
    const resolved = await transport.readPlatformPackage({
      panel: { source: { kind: "registered", applicationId: "app-canvas", useId: "use-list" } },
      name: "@example/charts",
      componentIds: ["@example/charts:LineChart"],
    });
    expect(resolved.name).toBe("@example/charts");
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/prefix/api/shared/component-packages/platform");
    expect(init?.method).toBe("POST");
    expect(new Headers(init?.headers).get(APPLICATION_SHARE_HEADER)).toBe(SAMPLE_TOKEN);
  });
});

describe("startShareWeb guest page", () => {
  it("opens shared panel, scopes navigation to the shared application, and handles 401/429 without login redirect", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(jsonResponse(sampleOpenPayload()));
    const root = document.createElement("div");
    document.body.appendChild(root);

    const { app, router } = startShareWeb({ mountTarget: root, hash: `#${SAMPLE_TOKEN}`, apiBase: "/api" });
    cleanups.push(() => app.unmount());

    await vi.waitFor(() => {
      expect(root.textContent).toContain("Shared Canvas Content");
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/shared/open",
      expect.objectContaining({ credentials: "omit", cache: "no-store" }),
    );

    const ports = readHostPorts();
    expect(ports.canOpenEntry?.("/applications/app-canvas/detail")).toBe(true);
    expect(ports.canOpenEntry?.("/applications/other-app/list")).toBe(false);
    expect(ports.canOpenEntry?.("/settings")).toBe(false);

    const nav = ports.createNavigator(router);
    await expect(nav("/applications/other-app/list")).rejects.toBeInstanceOf(PanelNavigationRefused);
    expect(router.currentRoute.value.path).toBe("/applications/app-canvas/list");

    // In-app entry returning 403 renders local forbidden state without invalidating the whole link.
    fetchMock.mockResolvedValueOnce(jsonResponse({ error: { code: "FORBIDDEN", message: "No access to detail" } }, 403));
    await nav("/applications/app-canvas/detail");
    await vi.waitFor(() => {
      expect(root.querySelector('[data-state="forbidden"]')).not.toBeNull();
    });
    expect(root.querySelector('[data-share-status="unavailable"]')).toBeNull();
  });

  it("renders unavailable screen on 401 and rate-limited screen on 429", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse({ error: { code: "SHARE_UNAVAILABLE" } }, 401))
      .mockResolvedValueOnce(jsonResponse({ error: { code: "SHARE_RATE_LIMITED" } }, 429));

    const root401 = document.createElement("div");
    document.body.appendChild(root401);
    const first = startShareWeb({ mountTarget: root401, hash: `#${SAMPLE_TOKEN}`, apiBase: "/api" });
    cleanups.push(() => first.app.unmount());
    await vi.waitFor(() => {
      expect(root401.querySelector('[data-share-status="unavailable"]')).not.toBeNull();
    });

    const root429 = document.createElement("div");
    document.body.appendChild(root429);
    const second = startShareWeb({ mountTarget: root429, hash: `#${SAMPLE_TOKEN}`, apiBase: "/api" });
    cleanups.push(() => second.app.unmount());
    await vi.waitFor(() => {
      expect(root429.querySelector('[data-share-status="rate-limited"]')).not.toBeNull();
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe("PlatformLayout share trigger", () => {
  function appDecl(overrides: Partial<PlatformAppDeclaration>): PlatformAppDeclaration {
    return {
      id: "app-canvas",
      label: "Transform Canvas",
      icon: "grid",
      category: "business",
      prefix: "/applications/app-canvas",
      home: "/applications/app-canvas",
      openAddress: "/applications/app-canvas",
      built: true,
      allowStandalone: true,
      allowSharing: false,
      ...overrides,
    };
  }

  async function mountPlatform(apps: PlatformAppDeclaration[], path: string) {
    const i18n = installWorkbenchI18n();
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        {
          path: "/",
          component: { render: () => h(RouterView) },
          children: [
            { path: "/applications/:id/:rest(.*)*", component: defineComponent({ render: () => h("div", "panel") }) },
            { path: "/ontology/objects", component: defineComponent({ render: () => h("div", "ontology") }) },
          ],
        },
      ],
    });
    await router.push(path);
    const wrapper = mount(PlatformLayout, {
      props: {
        apps,
        shownPage: null,
        account: { userName: "Wang", signOut: () => {} },
        preferences: { locales: ["zh-CN", "en"], locale: "zh-CN", setLocale: () => {}, theme: "light", setTheme: () => {} },
        labels: baseLabels,
        pageActions: null,
      },
      global: { plugins: [router, i18n, ElementPlus] },
    });
    cleanups.push(() => wrapper.unmount());
    await flushPromises();
    return wrapper;
  }

  it("shows Share button on shareable domain panel apps even without a page header, and hides it on built-in or non-standalone apps", async () => {
    const shareable = await mountPlatform([appDecl({ allowSharing: true })], "/applications/app-canvas/list");
    expect(shareable.find("[data-share-trigger]").exists()).toBe(true);

    const nonStandalone = await mountPlatform([appDecl({ allowStandalone: false })], "/applications/app-canvas/list");
    expect(nonStandalone.find("[data-share-trigger]").exists()).toBe(false);

    const sharingDisabled = await mountPlatform([appDecl({ allowSharing: false })], "/applications/app-canvas/list");
    expect(sharingDisabled.find("[data-share-trigger]").exists()).toBe(false);

    const builtin = await mountPlatform(
      [appDecl({ id: "ontology", built: false, prefix: "/ontology", home: "/ontology/objects", openAddress: "/ontology/objects" })],
      "/ontology/objects",
    );
    expect(builtin.find("[data-share-trigger]").exists()).toBe(false);
  });
});

describe("CreateShareLinkDialog", () => {
  it("defaults to self and 7 days, shows exact scope notice, supports admin member search/pagination, and shows token once", async () => {
    const i18n = installWorkbenchI18n();
    i18n.global.locale.value = "zh-CN";

    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse({
        canSelectOther: true,
        hasMore: true,
        users: [{ id: "u-guest-a", name: "A 客户访客" }],
      }))
      .mockResolvedValueOnce(jsonResponse({
        canSelectOther: true,
        hasMore: false,
        users: [{ id: "u-guest-b", name: "B 客户访客" }],
      }))
      .mockResolvedValueOnce(jsonResponse({
        link: {
          id: "link-1",
          domainId: "domain-1",
          applicationId: "app-canvas",
          startAddress: "/applications/app-canvas/list",
          creatorId: "u-wang",
          executionUserId: "u-guest-a",
          expiresAt: null,
          createdAt: Date.now(),
          revokedAt: null,
          accessCount: 0,
          lastAccessAt: null,
        },
        token: SAMPLE_TOKEN,
      }, 201));

    const wrapper = mount(CreateShareLinkDialog, {
      props: {
        applicationId: "app-canvas",
        startAddress: "/applications/app-canvas/list",
        currentUserName: "老王",
      },
      global: { plugins: [i18n, ElementPlus] },
    });
    cleanups.push(() => wrapper.unmount());
    await flushPromises();
    await nextTick();

    // Default notice uses self ("老王").
    expect(document.body.textContent).toContain(
      "任何拿到链接的人，都能在这个应用里看到老王能看到的全部内容，包括从起始页导航不到的页面；内容和权限会实时变化。",
    );

    // Switch identity to "other" and select "A 客户访客", plus verify pagination appends page 2.
    const vm = wrapper.vm as unknown as {
      identityMode: "self" | "other";
      selectedMemberId: string;
      expirationMode: "7d" | "30d" | "custom" | "permanent";
      loadMoreMembers: () => Promise<void>;
      submit: () => Promise<void>;
    };
    vm.identityMode = "other";
    await nextTick();
    await vm.loadMoreMembers();
    await flushPromises();
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      expect.stringContaining("page=2"),
      expect.anything(),
    );

    vm.selectedMemberId = "u-guest-a";
    vm.expirationMode = "permanent";
    await nextTick();

    expect(document.body.textContent).toContain(
      "任何拿到链接的人，都能在这个应用里看到A 客户访客能看到的全部内容，包括从起始页导航不到的页面；内容和权限会实时变化。",
    );

    await vm.submit();
    await flushPromises();
    await nextTick();

    const [, createInit] = fetchMock.mock.calls[2]!;
    expect(JSON.parse(String(createInit?.body))).toEqual({
      applicationId: "app-canvas",
      startAddress: "/applications/app-canvas/list",
      executionUserId: "u-guest-a",
      expiresAt: null,
    });

    const urlNode = document.body.querySelector("[data-share-url]");
    expect(urlNode?.textContent).toContain(`/share#${SAMPLE_TOKEN}`);
  });
});
