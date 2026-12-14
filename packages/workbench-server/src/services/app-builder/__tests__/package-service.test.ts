import { beforeEach, expect, it, vi } from "vitest";
import { createApplicationPackage, inspectApplicationPackage } from "../application-package";
import { serializeApplicationSource } from "../source-codec";
import { exportBuilderPackage, importBuilderPackage, inspectBuilderPackage } from "../package-service";

const mocks = vi.hoisted(() => ({ access: vi.fn(), authorize: vi.fn(), request: vi.fn(), insert: vi.fn(), runtime: vi.fn() }));
vi.mock("../access", () => ({ assertAppBuilderAccess: mocks.access }));
vi.mock("../project-service", () => ({ authorizeBuilderProject: mocks.authorize, appRuntimeClient: mocks.runtime }));
vi.mock("../project-store", () => ({ appBuilderProjectStore: { insertProject: mocks.insert } }));
vi.mock("../sdk", () => ({ readCurrentAppSdkRelease: async () => ({ manifest: { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 } }) }));
vi.mock("../../product-panels/type-table", () => ({ readPanelTypeTable: async () => ({ objectTypes: {} }) }));
vi.mock("../../product-panels/component-catalogue", () => ({ readPanelComponentCatalogue: async () => ({ components: new Map() }) }));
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
  mocks.runtime.mockReturnValue({ request: mocks.request });
  mocks.request.mockImplementation(async (path: string) => path.endsWith("/export") ? { commit: workspace.headCommit, files } : path.endsWith("/import") ? { commit: "b".repeat(40) } : workspace);
  mocks.authorize.mockResolvedValue({ runtime: { request: mocks.request }, project: { workspaceId: workspace.id }, metadata: { names: { en: "Portable app" } } });
});
it("exports an immutable commit without materializing or writing the workspace", async () => {
  const file = await exportBuilderPackage(owner, credentials, "app-old");
  expect(mocks.request).toHaveBeenCalledWith(`/v1/workspaces/${workspace.id}/export`, "POST", { commit: workspace.headCommit });
  expect(mocks.request.mock.calls.some(call => /import|commit/.test(call[0]))).toBe(false);
  expect(inspectApplicationPackage(Buffer.from(file.bytes), sdk).source.kind).toBe("panel-app");
  expect(mocks.insert).not.toHaveBeenCalled();
});
it("imports into the target author scope as a new draft without publishing or modifying the source", async () => {
  const result = await importBuilderPackage(owner, credentials, createApplicationPackage("Portable app", files, sdk));
  expect(mocks.runtime).toHaveBeenCalledWith(owner, result.appId);
  expect(mocks.insert).toHaveBeenCalledWith(expect.objectContaining({ domainId: owner.domainId, createdBy: owner.userId, appId: result.appId, draftMeta: expect.objectContaining({ names: { en: "Portable app" } }) }));
  const imported = mocks.request.mock.calls.find(call => call[0].endsWith("/import"))![2].files;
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
