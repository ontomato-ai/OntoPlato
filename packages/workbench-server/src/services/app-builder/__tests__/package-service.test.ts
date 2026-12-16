import { beforeEach, expect, it, vi } from "vitest";
import { createApplicationPackage, inspectApplicationPackage } from "../application-package";
import { serializeApplicationSource } from "../source-codec";
import { exportBuilderPackage, importBuilderPackage, inspectBuilderPackage } from "../package-service";

const mocks = vi.hoisted(() => ({
  access: vi.fn(),
  authorize: vi.fn(),
  request: vi.fn(),
  insert: vi.fn(),
  runtime: vi.fn(),
  relocateSource: vi.fn(),
  resolveComponent: vi.fn(),
  resolvePackage: vi.fn(),
  listAvailableComponents: vi.fn(),
}));
vi.mock("../access", () => ({ assertAppBuilderAccess: mocks.access }));
vi.mock("../project-service", () => ({ authorizeBuilderProject: mocks.authorize, appRuntimeClient: mocks.runtime }));
vi.mock("../project-store", () => ({ appBuilderProjectStore: { insertProject: mocks.insert } }));
vi.mock("../sdk", () => ({ readCurrentAppSdkRelease: async () => ({ manifest: { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 } }) }));
vi.mock("../../product-panels/application-catalogue", () => ({
  applicationCatalogueClient: () => ({ relocateSource: mocks.relocateSource }),
}));
vi.mock("../../product-panels/type-table", () => ({ readPanelTypeTable: async () => ({ objectTypes: {} }) }));
vi.mock("../../product-panels/component-catalogue", async importOriginal => ({
  ...await importOriginal<typeof import("../../product-panels/component-catalogue")>(),
  readPanelComponentCatalogue: async () => ({ components: new Map() }),
}));
vi.mock("../component-dependencies", async importOriginal => ({
  ...await importOriginal<typeof import("../component-dependencies")>(),
  createOperatorComponentContext: async () => ({
    resolveComponent: mocks.resolveComponent,
    resolvePackage: mocks.resolvePackage,
    listAvailableComponents: mocks.listAvailableComponents,
  }),
}));
vi.mock("../../../infrastructure/product-current", () => ({ findCurrentProducts: async () => new Map() }));
vi.mock("../../application-assets/store", () => ({ applicationAssetsStore: { listAll: async () => [] } }));
const owner = { domainId: "target-domain", userId: "target-author" };
const credentials = { token: "test-token", locale: "en" };
const sdk = { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 };
const files = serializeApplicationSource({
  kind: "panel", appId: "app-old", assets: [], projections: [],
  application: { declaration: { names: { en: "Portable app" }, descriptions: {}, icon: "app-window", groups: [] }, entry: { path: "/portable", renderer: "panels" }, initialOpenEntryIds: [], panelUses: [{ id: "main", pageKey: "main", path: "/portable/main", panelId: "portable", names: { en: "Main" } }] },
  panels: [{ id: "portable", revision: 1, input: { name: "Portable", description: "", visibility: "domain", manifest: { components: {}, state: {}, members: {} }, content: { html: "<p>Portable app</p>" } } }],
});
const workspace = { id: "11111111-1111-4111-8111-111111111111", name: "Portable", headCommit: "a".repeat(40), activeRunCount: 1, createdAt: "now", updatedAt: "now" };
beforeEach(() => {
  vi.clearAllMocks();
  mocks.resolveComponent.mockResolvedValue({ status: "missing", source: "sdk" });
  mocks.resolvePackage.mockResolvedValue({ status: "missing", source: "platform-package" });
  mocks.listAvailableComponents.mockResolvedValue([]);
  mocks.runtime.mockReturnValue({ request: mocks.request });
  mocks.request.mockImplementation(async (path: string) => path.endsWith("/export") ? { commit: workspace.headCommit, files } : path.endsWith("/import") ? { commit: "b".repeat(40) } : workspace);
  mocks.authorize.mockResolvedValue({ runtime: { request: mocks.request }, project: { workspaceId: workspace.id }, metadata: { names: { en: "Portable app" } } });
  mocks.relocateSource.mockImplementation(async (appId: string) => ({
    entry: { path: `/applications/${appId}`, renderer: "panels" },
    panelUses: [{ id: "main", pageKey: `${appId}:main`, path: `/applications/${appId}/main`, panelId: `${appId}-panel-1`, names: { en: "Main" } }],
    initialOpenEntryIds: [],
    panelIdMap: { portable: `${appId}-panel-1` },
    projectionIdMap: {},
    pathMap: { "/portable": `/applications/${appId}`, "/portable/main": `/applications/${appId}/main` },
    pageKeyMap: { main: `${appId}:main` },
  }));
});
it("exports an immutable commit without materializing or writing the workspace", async () => {
  const file = await exportBuilderPackage(owner, credentials, "app-old");
  expect(mocks.request).toHaveBeenCalledWith(`/v1/workspaces/${workspace.id}/export`, "POST", { commit: workspace.headCommit });
  expect(mocks.request.mock.calls.some(call => /import|commit/.test(call[0]))).toBe(false);
  expect(inspectApplicationPackage(Buffer.from(file.bytes), sdk).source.kind).toBe("panel-app");
  expect(mocks.insert).not.toHaveBeenCalled();
});
it("imports into the target author scope as a new draft via the single owner relocation rule without publishing or modifying the source", async () => {
  const result = await importBuilderPackage(owner, credentials, createApplicationPackage("Portable app", files, sdk));
  expect(mocks.relocateSource).toHaveBeenCalledWith(result.appId, expect.objectContaining({
    ownedPanelIds: ["portable"],
    ownedProjectionIds: [],
  }));
  expect(mocks.runtime).toHaveBeenCalledWith(owner, result.appId);
  expect(mocks.insert).toHaveBeenCalledWith(expect.objectContaining({ domainId: owner.domainId, createdBy: owner.userId, appId: result.appId, draftMeta: expect.objectContaining({ names: { en: "Portable app" } }) }));
  const imported = mocks.request.mock.calls.find(call => call[0].endsWith("/import"))![2].files;
  const appJson = JSON.parse(imported.find((file: { path: string }) => file.path === "application.json").content);
  expect(appJson.panelUses[0].pageKey).toBe(`${result.appId}:main`);
  expect(imported.find((file: { path: string }) => file.path === "IMPORT.md")).toBeDefined();
  expect(mocks.request.mock.calls.some(call => call[0].includes("publish"))).toBe(false);
});
it("requires target access before processing a package and removes a failed draft workspace", async () => {
  mocks.access.mockRejectedValueOnce(new Error("Forbidden"));
  await expect(importBuilderPackage(owner, credentials, Buffer.from("bad"))).rejects.toThrow("Forbidden");
  expect(mocks.request).not.toHaveBeenCalled();
  mocks.insert.mockRejectedValueOnce(new Error("Storage unavailable"));
  await expect(importBuilderPackage(owner, credentials, createApplicationPackage("Portable app", files, sdk))).rejects.toThrow("Storage unavailable");
  expect(mocks.request).toHaveBeenCalledWith(`/v1/workspaces/${workspace.id}`, "DELETE");
});

it("refuses exporting a published application without maintenance authority", async () => {
  mocks.authorize.mockResolvedValueOnce({ published: true, live: { applicationMeta: { canMaintain: false } } });
  await expect(exportBuilderPackage(owner, credentials, "app-other")).rejects.toMatchObject({ status: 403 });
  expect(mocks.request).not.toHaveBeenCalled();
});

it("reports a missing external panel before creating any target draft", async () => {
  const external = files.map(file => file.path === "application.json" ? {
    ...file, content: file.content.replace('"panelId": "portable"', '"panelId": "external-panel"'),
  } : file);
  const inspection = await inspectBuilderPackage(owner, credentials, createApplicationPackage("External app", external, sdk));
  expect(inspection.dependencyChecks).toContainEqual({ kind: "PANEL", id: "external-panel", state: "missing" });
  expect(mocks.insert).not.toHaveBeenCalled();
  expect(mocks.request).not.toHaveBeenCalled();
});

it("keeps domain-relative component references in review even when same-named wiring-compatible entry exists, and lists candidates in IMPORT.md", async () => {
  const domainCompId = "domain-component:11111111-1111-4111-8111-111111111111";
  const pillDecl = {
    componentId: domainCompId,
    role: "presentation" as const,
    meaning: "Status pill",
    ports: { props: [], events: [], slots: [] },
  };
  const domainFiles = serializeApplicationSource({
    kind: "panel",
    appId: "app-domain",
    assets: [],
    projections: [],
    application: {
      declaration: { names: { en: "Domain app" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/portable", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [{ id: "main", pageKey: "main", path: "/portable/main", panelId: "portable", names: { en: "Main" } }],
      delivery: { panels: [], projections: [], packages: ["charts", "domain-package:charts"], agents: [], skills: [] },
    },
    panels: [{
      id: "portable",
      revision: 1,
      input: {
        name: "Portable",
        description: "",
        visibility: "domain",
        manifest: {
          components: { badge: domainCompId },
          state: {},
          members: {},
        },
        content: { html: "<badge></badge>" },
      },
    }],
  });

  // Target domain has the exact same domain component ID, domain package, and platform package — all authorized and compatible.
  mocks.resolvePackage.mockImplementation(async (ref: string) => ({
    status: "available",
    source: ref.startsWith("domain-package:") ? "domain-package" : "platform-package",
  }));
  mocks.resolveComponent.mockImplementation(async (id: string) => id === domainCompId
    ? { status: "available", source: "domain-component", label: "StatusPill", declaration: pillDecl }
    : { status: "missing", source: "sdk" });
  mocks.listAvailableComponents.mockResolvedValue([
    { componentId: domainCompId, source: "domain-component", label: "StatusPill", declaration: pillDecl },
    {
      componentId: "domain-package:charts:Pie",
      source: "domain-package",
      label: "charts:Pie",
      packageRef: "domain-package:charts",
      declaration: { componentId: "charts:Pie", role: "presentation", meaning: "Pie", ports: { props: [], events: [], slots: [] } },
    },
  ]);

  const zip = createApplicationPackage("Domain app", domainFiles, sdk, "zh-CN");
  const inspection = await inspectBuilderPackage(owner, { ...credentials, locale: "zh-CN" }, zip, "zh-CN");
  expect(inspection.dependencyChecks).toContainEqual(expect.objectContaining({
    kind: "COMPONENT_PACKAGE",
    id: "charts",
    source: "platform-package",
    state: "available",
  }));
  expect(inspection.dependencyChecks).toContainEqual(expect.objectContaining({
    kind: "COMPONENT_PACKAGE",
    id: "domain-package:charts",
    source: "domain-package",
    state: "review",
  }));
  expect(inspection.dependencyChecks).toContainEqual(expect.objectContaining({
    kind: "COMPONENT",
    id: domainCompId,
    source: "domain-component",
    state: "review",
    locations: ["panels/portable/panel.json#manifest.components.badge"],
    candidates: expect.arrayContaining([
      expect.objectContaining({ componentId: domainCompId, source: "domain-component", compatible: true }),
    ]),
  }));

  await importBuilderPackage(owner, { ...credentials, locale: "zh-CN" }, zip, "zh-CN");
  const importedFiles = mocks.request.mock.calls.find(call => call[0].endsWith("/import"))![2].files as Array<{ path: string; content: string }>;
  const appJson = JSON.parse(importedFiles.find(f => f.path === "application.json")!.content);
  const panelJson = JSON.parse(importedFiles.find(f => f.path.endsWith("/panel.json"))!.content);
  const importMd = importedFiles.find(f => f.path === "IMPORT.md")!.content;

  expect(appJson.delivery.packages).toEqual(["charts", "unconfirmed:domain-package:charts"]);
  expect(panelJson.manifest.components.badge).toBe(`unconfirmed:${domainCompId}`);
  expect(importMd).toContain("删除本文件（`IMPORT.md`）不会跳过确认");
  expect(importMd).toContain(domainCompId);
  expect(importMd).toContain("domain-package:charts");
});
