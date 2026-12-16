import { beforeEach, expect, it, vi } from "vitest";
import { createApplicationPackage, inspectApplicationPackage, type PackageSource } from "../application-package";
import { serializeApplicationSource, parseApplicationSource } from "../source-codec";
import { exportMarketApplication, previewMarketApplicationExport } from "../market-export";
import { applicationInputSlots, bindApplicationInputs, validateApplicationInputs } from "../market-inputs";
import { readMarketPackage } from "../../market/manifest";

const mocks = vi.hoisted(() => ({ authorize: vi.fn(), request: vi.fn(), readMarketAccess: vi.fn() }));
vi.mock("../project-service", () => ({ authorizeBuilderProject: mocks.authorize }));
vi.mock("../../market/installation-store", () => ({ readMarketAccess: mocks.readMarketAccess }));
vi.mock("../../../identity/credential-identity", () => ({
  verifyCredentialIdentity: async () => ({ id: "target-author", domainId: "target-domain", domainName: "Example Research", userName: "Ada" }),
}));
vi.mock("../../../content/build-info", () => ({ readBuildInfo: () => ({ version: "5.1.0-dev-ci.10", sources: [] }) }));
vi.mock("../../governance/policy-catalog", () => ({ readPolicyWorkbenchObjects: async () => ({
  catalog: { panels: [{ id: "external-panel", label: "Shared inspection panel" }], projections: [], agents: [], components: [] },
}) }));
vi.mock("../sdk", () => ({ readCurrentAppSdkRelease: async () => ({ manifest: { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 } }) }));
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

const metadata = {
  id: "example:application:portable", version: "1.0.0", platformRange: "^5.0.0",
  title: "Portable", description: "Example application", sourceLevel: "public" as const,
  maintainer: { name: "Example", contact: "https://example.com/contact" },
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files } : workspace);
  mocks.authorize.mockResolvedValue({ runtime: { request: mocks.request },
    project: { workspaceId: workspace.id }, metadata: { names: { en: "Portable app" } } });
  mocks.readMarketAccess.mockResolvedValue({
    canRead: true, canChange: true, scope: { kind: "domain", domainId: owner.domainId }, installations: [],
  });
});

it("exports an immutable workspace commit with a verified market manifest", async () => {
  const bytes = await exportMarketApplication(owner, credentials, "app-old", metadata);
  expect(mocks.request).toHaveBeenCalledWith(`/v1/workspaces/${workspace.id}/export`, "POST", { commit: workspace.headCommit });
  expect(mocks.request.mock.calls.some(call => /import|commit/.test(call[0]))).toBe(false);
  const archive = readMarketPackage(bytes);
  expect(archive.manifest.id).toBe(metadata.id);
  expect(archive.manifest.provides).toEqual(["portable"]);
  expect(archive.files.has("ontoplato-package.json")).toBe(true);
});

it("refuses exporting a published application without maintenance authority", async () => {
  mocks.authorize.mockResolvedValueOnce({ published: true, live: { applicationMeta: { canMaintain: false } } });
  await expect(exportMarketApplication(owner, credentials, "app-other", metadata)).rejects.toMatchObject({ status: 403 });
  expect(mocks.request).not.toHaveBeenCalled();
});

it("extracts external input slots without implicitly matching identifiers in the target domain", () => {
  const external = files.map(file => file.path === "application.json"
    ? { ...file, content: file.content.replace('"panelId": "portable"', '"panelId": "external-panel"') }
    : file);
  const pack = inspectApplicationPackage(createApplicationPackage("External app", external, sdk), sdk);
  const inputs = applicationInputSlots(pack);
  const panel = inputs.find(input => input.inputType === "PANEL")!;
  expect(() => validateApplicationInputs(pack, [])).toThrow();
  validateApplicationInputs(pack, inputs);
  const bound = bindApplicationInputs(pack, inputs, {
    [panel.key]: { id: "target-panel", scope: { kind: "domain", domainId: owner.domainId } },
  }, new Map());
  const source = parseApplicationSource(bound) as PackageSource;
  expect(source.application.panelUses[0]).toMatchObject({ panelId: "target-panel" });
  expect(source.panels[0].id).toBe("portable");
});

it("publishes a missing-input notice and retains the operation as an unmapped binding", () => {
  const source = parseApplicationSource(files) as PackageSource;
  const file = {
    path: "projections/optional.json", encoding: "utf8" as const,
    content: JSON.stringify({
      name: "Optional controls", description: "", visibility: "private",
      componentId: "domain-package:charts:Optional", data: {}, inputs: {}, outputs: {}, config: {},
      operations: { run: { operation: { kind: "Action", id: "supplier-action" } } },
    }),
  };
  const workspaceFiles = [...files.map(item => item.path === "panels/portable/panel.json"
    ? { ...item, content: JSON.stringify({ ...JSON.parse(item.content),
      manifest: { state: {}, members: { optional: { target: { projectionId: "optional" } } } } }) } : item), file];
  const inspected = inspectApplicationPackage(createApplicationPackage("Optional", workspaceFiles, sdk), sdk);
  const inputs = applicationInputSlots(inspected).map(input => ({
    ...input, required: false, disableWhenMissing: input.usePoints,
  }));
  expect(inputs.some(input => input.inputType === "ACTION")).toBe(true);
  validateApplicationInputs(inspected, inputs);
  const bound = bindApplicationInputs(inspected, inputs, {}, new Map());
  const projected = parseApplicationSource(bound) as PackageSource;
  const original = source.panels[0].id;
  expect(projected.panels[0].id).toBe(original);
  const [notice] = projected.projections;
  expect(notice.input).toMatchObject({ componentId: "@ontomato/sdk:InfoBanner", config: { tone: "warning" } });
  const key = notice.input.config.textKey as string;
  expect(projected.panels[0].input.content.messages?.en[key]).toContain(inputs[0].title);
  expect(projected.panels[0].input.content.messages?.["zh-CN"][key]).toContain("缺少输入");
  expect(projected.panels[0].input.content.messages?.en[key]).not.toContain(inputs[0].key);
  expect(notice.input.operations?.run).toEqual({ unmappedInput: expect.any(String) });
  const keyOfInput = inputs.find(input => input.inputType === "ACTION")!.key;
  const repaired = bindApplicationInputs(inspected, inputs.map(input => ({ ...input, required: true })),
    Object.fromEntries(inputs.map(input => [input.key, {
      id: input.key === keyOfInput ? "target-action" : String(input.constraints.sourceId),
      scope: { kind: "domain", domainId: owner.domainId },
    }])), new Map());
  const live = parseApplicationSource(repaired) as PackageSource;
  expect(live.projections[0].input.operations?.run).toEqual({ operation: { kind: "Action", id: "target-action" } });
  expect(live.projections[0].input.marketInputNames).toBeUndefined();
});


it("lists the export defaults and the source owner's input title before exporting", async () => {
  const external = files.map(file => file.path === "application.json"
    ? { ...file, content: file.content.replace('"panelId": "portable"', '"panelId": "external-panel"') } : file);
  mocks.request.mockResolvedValueOnce(workspace).mockResolvedValueOnce({ commit: workspace.headCommit, files: external });
  const preview = await previewMarketApplicationExport(owner, credentials, "app-old");
  expect(preview.defaults).toEqual({
    id: "example-research:application:portable-app", version: "1.0.0", title: "Portable app",
    description: "Portable app", platformRange: "~5.1.0", sourceLevel: "private", maintainerName: "Ada",
  });
  expect(preview.slots).toContainEqual(expect.objectContaining({ title: "Shared inspection panel", inputType: "PANEL" }));
  expect(mocks.request).toHaveBeenCalledTimes(2);

  const described = files.map(file => file.path === "application.json"
    ? { ...file, content: file.content.replace('"descriptions": {}', '"descriptions": {"en": "Maintained portable app"}') } : file);
  mocks.request.mockResolvedValueOnce(workspace).mockResolvedValueOnce({ commit: workspace.headCommit, files: described });
  const describedPreview = await previewMarketApplicationExport(owner, credentials, "app-old");
  expect(describedPreview.defaults.description).toBe("Maintained portable app");
});

it("rewrites installed application dependency references back to source member IDs on export", async () => {
  const installedBase = {
    instanceId: "22222222-2222-4222-8222-222222222222",
    id: "example:application:base",
    title: "Base Application",
    version: "1.2.0",
    platformRange: "^5.0.0",
    checksum: "sha256:" + "a".repeat(64),
    sourceLevel: "public" as const,
    acquisition: "file" as const,
    scope: { kind: "domain" as const, domainId: owner.domainId },
    inputs: {},
    grants: [],
    products: [
      { kind: "APPLICATION", id: "app-base-author", version: "1.2.0", ownership: "installed" as const },
      { kind: "PANEL", id: "app-base-author-panel-1", version: "1", ownership: "installed" as const, sourceId: "base-panel" },
      { kind: "PROJECTION", id: "app-base-author-projection-1", version: "1", ownership: "installed" as const, sourceId: "base-summary" },
    ],
  };
  mocks.readMarketAccess.mockResolvedValue({
    canRead: true, canChange: true, scope: { kind: "domain", domainId: owner.domainId }, installations: [installedBase],
  });
  const dependentFiles = serializeApplicationSource({
    kind: "panel", appId: "app-sample-author", assets: [], projections: [],
    application: {
      declaration: { names: { en: "Sample app" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/sample", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [
        { id: "base-entry", pageKey: "base-entry", path: "/sample/base", panelId: "app-base-author-panel-1", names: { en: "Base" } },
        { id: "own-entry", pageKey: "own-entry", path: "/sample/own", panelId: "sample-home", names: { en: "Home" } },
        { id: "site-entry", pageKey: "site-entry", path: "/sample/site", panelId: "external-panel", names: { en: "Local" } },
      ],
    },
    panels: [{
      id: "sample-home", revision: 1,
      input: {
        name: "Sample home", description: "", visibility: "domain",
        manifest: {
          components: {}, state: {},
          members: {
            summary: { target: { projectionId: "app-base-author-projection-1" } },
          },
        },
        content: {
          html: '<Projection slot="summary" />',
          module: 'export const sharedPanel = "app-base-author-panel-1";',
        },
      },
    }],
  });
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: dependentFiles } : workspace);

  const preview = await previewMarketApplicationExport(owner, credentials, "app-sample-author");
  expect(preview.slots).toContainEqual(expect.objectContaining({
    title: "Base Application",
    inputType: "PACKAGE",
    constraints: { id: "example:application:base", versionRange: "^1.2.0", uses: ["base-panel", "base-summary"] },
    usePoints: [
      "application.json#/panelUses/0/panelId",
      "panels/sample-home/panel.json#/manifest/members/summary/target/projectionId",
      "panels/sample-home/panel.mjs#/literal/base-panel",
    ],
  }));
  expect(preview.slots).toContainEqual(expect.objectContaining({
    title: "Shared inspection panel",
    inputType: "PANEL",
    constraints: { sourceId: "external-panel" },
  }));

  const exportedBytes = await exportMarketApplication(owner, credentials, "app-sample-author", {
    ...metadata, id: "example:application:sample",
  });
  const exported = readMarketPackage(exportedBytes);
  expect(exported.manifest.provides).toEqual(["sample-home"]);
  expect(exported.manifest.inputs).toContainEqual(expect.objectContaining({
    type: "package",
    id: "example:application:base",
    versionRange: "^1.2.0",
    scopes: ["domain"],
    uses: ["base-panel", "base-summary"],
    usePoints: [
      "application.json#/panelUses/0/panelId",
      "panels/sample-home/panel.json#/manifest/members/summary/target/projectionId",
      "panels/sample-home/panel.mjs#/literal/base-panel",
    ],
  }));
  const appJson = JSON.parse(Buffer.from(exported.files.get("application.json")!).toString("utf8"));
  expect(appJson.panelUses[0].panelId).toBe("base-panel");
  const panelJson = JSON.parse(Buffer.from(exported.files.get("panels/sample-home/panel.json")!).toString("utf8"));
  expect(panelJson.manifest.members.summary.target.projectionId).toBe("base-summary");
  const panelScript = Buffer.from(exported.files.get("panels/sample-home/panel.mjs")!).toString("utf8");
  expect(panelScript).toContain('"base-panel"');
  expect(panelScript).not.toContain("app-base-author-panel-1");
});

it("exports a consumer application with no owned panels or projections using empty provides", async () => {
  const installedBase = {
    instanceId: "22222222-2222-4222-8222-222222222223",
    id: "example:application:base",
    title: "Base Application",
    version: "1.0.0",
    platformRange: "^5.0.0",
    checksum: "sha256:" + "b".repeat(64),
    sourceLevel: "public" as const,
    acquisition: "file" as const,
    scope: { kind: "domain" as const, domainId: owner.domainId },
    inputs: {},
    grants: [],
    products: [
      { kind: "APPLICATION", id: "app-base-only", version: "1.0.0", ownership: "installed" as const },
      { kind: "PANEL", id: "app-base-only-panel-1", version: "1", ownership: "installed" as const, sourceId: "base-panel" },
    ],
  };
  mocks.readMarketAccess.mockResolvedValue({
    canRead: true, canChange: true, scope: { kind: "domain", domainId: owner.domainId }, installations: [installedBase],
  });
  const wrapperFiles = serializeApplicationSource({
    kind: "panel", appId: "app-wrapper", assets: [], projections: [], panels: [],
    application: {
      declaration: { names: { en: "Wrapper app" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/wrapper", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [
        { id: "main", pageKey: "main", path: "/wrapper/main", panelId: "app-base-only-panel-1", names: { en: "Main" } },
      ],
    },
  });
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: wrapperFiles } : workspace);

  const exportedBytes = await exportMarketApplication(owner, credentials, "app-wrapper", {
    ...metadata, id: "example:application:wrapper",
  });
  const exported = readMarketPackage(exportedBytes);
  expect(exported.manifest.provides).toEqual([]);
  expect(exported.manifest.inputs).toEqual([expect.objectContaining({
    type: "package", id: "example:application:base", uses: ["base-panel"],
    usePoints: ["application.json#/panelUses/0/panelId"],
  })]);
});

it("refuses exporting when an owned panel ID collides with a dependency member ID", async () => {
  const installedBase = {
    instanceId: "22222222-2222-4222-8222-222222222224",
    id: "example:application:base",
    title: "Base Application",
    version: "1.0.0",
    platformRange: "^5.0.0",
    checksum: "sha256:" + "c".repeat(64),
    sourceLevel: "public" as const,
    acquisition: "file" as const,
    scope: { kind: "domain" as const, domainId: owner.domainId },
    inputs: {},
    grants: [],
    products: [
      { kind: "APPLICATION", id: "app-base-collide", version: "1.0.0", ownership: "installed" as const },
      { kind: "PANEL", id: "app-base-collide-panel-1", version: "1", ownership: "installed" as const, sourceId: "portable" },
    ],
  };
  mocks.readMarketAccess.mockResolvedValue({
    canRead: true, canChange: true, scope: { kind: "domain", domainId: owner.domainId }, installations: [installedBase],
  });
  const collidingFiles = files.map(file => file.path === "application.json"
    ? {
        ...file,
        content: JSON.stringify({
          ...JSON.parse(file.content),
          panelUses: [
            ...JSON.parse(file.content).panelUses,
            { id: "dep", pageKey: "dep", path: "/portable/dep", panelId: "app-base-collide-panel-1", names: { en: "Dep" } },
          ],
        }),
      }
    : file);
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: collidingFiles } : workspace);

  await expect(exportMarketApplication(owner, credentials, "app-old", metadata)).rejects.toMatchObject({
    status: 409, code: "MARKET_APPLICATION_MEMBER_CONFLICT",
  });
});

it("preserves component-package componentId member-name binding unchanged", () => {
  const componentProjection = {
    path: "projections/chart.json", encoding: "utf8" as const,
    content: JSON.stringify({
      name: "Chart", description: "", visibility: "private",
      componentId: "domain-package:charts:Pie", data: {}, inputs: {}, outputs: {}, config: {},
    }),
  };
  const withChart = [...files.map(item => item.path === "panels/portable/panel.json"
    ? { ...item, content: JSON.stringify({ ...JSON.parse(item.content),
      manifest: { state: {}, members: { chart: { target: { projectionId: "chart" } } } } }) } : item), componentProjection];
  const inspected = inspectApplicationPackage(createApplicationPackage("Charts app", withChart, sdk), sdk);
  const pkgInput = {
    key: "charts-pkg", title: "Charts", type: "package" as const,
    id: "example:component-package:charts", versionRange: "^1.0.0",
    scopes: ["domain" as const], uses: ["Pie"], required: true,
    usePoints: ["projections/chart.json#/componentId", "application.json#/delivery/packages/0"].slice(0, 1),
  };
  validateApplicationInputs(inspected, [pkgInput]);
  const bound = bindApplicationInputs(inspected, [pkgInput], {
    "charts-pkg": { id: "domain-package:installed-charts", scope: { kind: "domain", domainId: owner.domainId } },
  }, new Map([["charts-pkg", {
    instanceId: "33333333-3333-4333-8333-333333333333",
    id: "example:component-package:charts", version: "1.0.0", platformRange: "^5.0.0",
    checksum: "sha256:" + "d".repeat(64), sourceLevel: "public", acquisition: "file",
    scope: { kind: "domain", domainId: owner.domainId }, inputs: {}, grants: [],
    products: [
      { kind: "COMPONENT_PACKAGE", id: "domain-package:installed-charts", version: "1.0.0", ownership: "installed" },
      { kind: "COMPONENT", id: "domain-package:installed-charts:Pie", version: "1.0.0", ownership: "installed" },
    ],
  }]]));
  const parsed = parseApplicationSource(bound) as PackageSource;
  expect(parsed.projections[0].input.componentId).toBe("domain-package:installed-charts:Pie");
});
