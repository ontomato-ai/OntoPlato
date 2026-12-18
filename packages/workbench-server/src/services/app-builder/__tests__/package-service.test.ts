import { beforeEach, expect, it, vi } from "vitest";
import { createApplicationPackage, inspectApplicationPackage, inspectApplicationPayload, type PackageSource } from "../application-package";
import { serializeApplicationSource, parseApplicationSource } from "../source-codec";
import { exportMarketApplication, previewMarketApplicationExport } from "../market-export";
import { applicationInputSlots, bindApplicationInputs, validateApplicationInputs } from "../market-inputs";
import { readMarketPackage } from "../../market/manifest";

const mocks = vi.hoisted(() => ({
  authorize: vi.fn(),
  request: vi.fn(),
  readApplicationExportDependencies: vi.fn(),
  ontologyAttributes: vi.fn(),
  ontologyObjectTypeOptions: vi.fn(),
}));
vi.mock("../project-service", () => ({ authorizeBuilderProject: mocks.authorize }));
vi.mock("../market-owner", () => ({
  readApplicationExportDependencies: mocks.readApplicationExportDependencies,
}));
vi.mock("../../ontology-model/model-reads", () => ({
  createOntologyModelReadAdapter: () => ({
    list: mocks.ontologyAttributes,
    objectTypeOptions: mocks.ontologyObjectTypeOptions,
  }),
}));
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
  mocks.authorize.mockResolvedValue({
    published: true,
    live: { applicationMeta: { canMaintain: true } },
    runtime: { request: mocks.request },
    project: { workspaceId: workspace.id },
    metadata: { names: { en: "Portable app" } },
  });
  mocks.readApplicationExportDependencies.mockResolvedValue([]);
  mocks.ontologyAttributes.mockResolvedValue([]);
  mocks.ontologyObjectTypeOptions.mockResolvedValue({ options: [] });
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

it("refuses exporting a published application without maintenance authority or editable panel source", async () => {
  mocks.authorize.mockResolvedValueOnce({ published: true, live: { applicationMeta: { canMaintain: false } } });
  await expect(exportMarketApplication(owner, credentials, "app-other", metadata)).rejects.toMatchObject({ status: 403 });
  mocks.authorize.mockResolvedValueOnce({
    published: true,
    live: { applicationMeta: { canMaintain: true, canEditEntries: false } },
  });
  await expect(exportMarketApplication(owner, credentials, "app-registered-directory", metadata)).rejects.toMatchObject({ status: 403 });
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
  mocks.readApplicationExportDependencies.mockResolvedValue([installedBase]);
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
  mocks.readApplicationExportDependencies.mockResolvedValue([installedBase]);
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
  mocks.readApplicationExportDependencies.mockResolvedValue([installedBase]);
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

it("exports application dependencies on platform and domain component packages and rebinds across both scopes", async () => {
  const domainChartInstall = {
    instanceId: "44444444-4444-4444-8444-444444444444",
    id: "example:component-package:charts",
    title: "Charts Package",
    version: "1.2.0",
    platformRange: "^5.0.0",
    checksum: "sha256:" + "e".repeat(64),
    sourceLevel: "public" as const,
    acquisition: "source" as const,
    scope: { kind: "domain" as const, domainId: owner.domainId },
    inputs: {},
    grants: [],
    products: [
      { kind: "DOMAIN_COMPONENT_PACKAGE", id: "domain-package:@example/charts", version: "1.2.0", ownership: "installed" as const, sourceId: "@example/charts" },
      { kind: "COMPONENT", id: "domain-package:@example/charts:Chart", version: "1.2.0", ownership: "installed" as const, sourceId: "@example/charts:Chart" },
      { kind: "COMPONENT", id: "domain-package:@example/charts:Badge", version: "1.2.0", ownership: "installed" as const, sourceId: "@example/charts:Badge" },
    ],
  };
  mocks.readApplicationExportDependencies.mockResolvedValue([domainChartInstall]);

  const appWithCharts = serializeApplicationSource({
    kind: "panel",
    appId: "app-charts-consumer",
    assets: [],
    application: {
      declaration: { names: { en: "Charts Consumer" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/charts-consumer", renderer: "panels" },
      initialOpenEntryIds: [],
      delivery: { panels: [], projections: [], packages: ["domain-package:@example/charts"], agents: [], skills: [] },
      panelUses: [{ id: "main", pageKey: "main", path: "/charts-consumer/main", panelId: "home", names: { en: "Home" } }],
    },
    panels: [{
      id: "home",
      revision: 1,
      input: {
        name: "Home",
        description: "",
        visibility: "domain",
        manifest: {
          components: { "x-badge": "domain-package:@example/charts:Badge" },
          state: {},
          members: { chart: { target: { projectionId: "chart-view" } } },
        },
        content: {
          html: '<Projection slot="chart" /><x-badge />',
          module: 'export const badgeId = "domain-package:@example/charts:Badge";',
        },
      },
    }],
    projections: [{
      id: "chart-view",
      revision: 1,
      input: {
        name: "Chart View",
        description: "",
        visibility: "domain",
        componentId: "domain-package:@example/charts:Chart",
        data: {},
        inputs: {},
        outputs: {},
        config: {},
      },
    }],
  });
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: appWithCharts } : workspace);

  const exportedBytes = await exportMarketApplication(owner, credentials, "app-charts-consumer", {
    ...metadata,
    id: "example:application:charts-consumer",
  });
  const exported = readMarketPackage(exportedBytes);
  const pkgInput = exported.manifest.inputs.find(input => input.type === "package" && input.id === "example:component-package:charts");
  expect(pkgInput).toMatchObject({
    type: "package",
    id: "example:component-package:charts",
    versionRange: "^1.2.0",
    scopes: ["deployment", "domain"],
    uses: ["@example/charts:Badge", "@example/charts:Chart"],
  });

  // Exported archive is scope-neutral (canonical @example/charts IDs).
  const appJson = JSON.parse(Buffer.from(exported.files.get("application.json")!).toString("utf8"));
  expect(appJson.delivery.packages).toEqual(["@example/charts"]);
  const projJson = JSON.parse(Buffer.from(exported.files.get("projections/chart-view.json")!).toString("utf8"));
  expect(projJson.componentId).toBe("@example/charts:Chart");
  const panelJson = JSON.parse(Buffer.from(exported.files.get("panels/home/panel.json")!).toString("utf8"));
  expect(panelJson.manifest.components["x-badge"]).toBe("@example/charts:Badge");
  const panelScript = Buffer.from(exported.files.get("panels/home/panel.mjs")!).toString("utf8");
  expect(panelScript).toContain('"@example/charts:Badge"');

  // Rebind to a deployment-scoped platform component package.
  const platformInstall = {
    ...domainChartInstall,
    instanceId: "55555555-5555-4555-8555-555555555555",
    scope: { kind: "deployment" as const },
    products: [
      { kind: "PLATFORM_COMPONENT_PACKAGE", id: "@example/charts", version: "1.3.0", ownership: "installed" as const, sourceId: "@example/charts" },
      { kind: "COMPONENT", id: "@example/charts:Chart", version: "1.3.0", ownership: "installed" as const, sourceId: "@example/charts:Chart" },
      { kind: "COMPONENT", id: "@example/charts:Badge", version: "1.3.0", ownership: "installed" as const, sourceId: "@example/charts:Badge" },
    ],
  };
  const inspected = inspectApplicationPayload(exported.files, sdk);
  const boundPlatform = parseApplicationSource(bindApplicationInputs(
    inspected,
    exported.manifest.inputs,
    { [pkgInput!.key]: { id: "@example/charts", scope: { kind: "deployment" }, installationId: platformInstall.instanceId } },
    new Map([[pkgInput!.key, platformInstall]]),
  )) as PackageSource;
  expect(boundPlatform.application.delivery?.packages).toEqual(["@example/charts"]);
  expect(boundPlatform.projections[0]!.input.componentId).toBe("@example/charts:Chart");
  expect(boundPlatform.panels[0]!.input.manifest.components?.["x-badge"]).toBe("@example/charts:Badge");
  expect(boundPlatform.panels[0]!.input.content.module).toContain('"@example/charts:Badge"');

  // Rebind to a domain-scoped component package.
  const boundDomain = parseApplicationSource(bindApplicationInputs(
    inspected,
    exported.manifest.inputs,
    { [pkgInput!.key]: { id: "domain-package:@example/charts", scope: { kind: "domain", domainId: owner.domainId }, installationId: domainChartInstall.instanceId } },
    new Map([[pkgInput!.key, domainChartInstall]]),
  )) as PackageSource;
  expect(boundDomain.application.delivery?.packages).toEqual(["domain-package:@example/charts"]);
  expect(boundDomain.projections[0]!.input.componentId).toBe("domain-package:@example/charts:Chart");
  expect(boundDomain.panels[0]!.input.manifest.components?.["x-badge"]).toBe("domain-package:@example/charts:Badge");
  expect(boundDomain.panels[0]!.input.content.module).toContain('"domain-package:@example/charts:Badge"');

  // P1-4: export resolves dependencies via the application owner's export-dependencies endpoint
  // with only the product references actually used by the exported application (never market.read inventory).
  expect(mocks.readApplicationExportDependencies).toHaveBeenCalledWith(
    "app-charts-consumer",
    expect.arrayContaining([
      { kind: "COMPONENT_PACKAGE", id: "domain-package:@example/charts" },
      { kind: "COMPONENT", id: "domain-package:@example/charts:Chart" },
      { kind: "COMPONENT", id: "domain-package:@example/charts:Badge" },
    ]),
    false,
    credentials,
  );
});

it("extracts only ontology field names from projection params.filters, params.sort, and params.fields without operators or literal values", async () => {
  const filteredFiles = serializeApplicationSource({
    kind: "panel",
    appId: "app-filtered-directory",
    assets: [],
    application: {
      declaration: { names: { en: "Filtered Directory" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/filtered", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [{ id: "main", pageKey: "main", path: "/filtered/main", panelId: "dir", names: { en: "Main" } }],
    },
    panels: [{
      id: "dir",
      revision: 1,
      input: {
        name: "Directory",
        description: "",
        visibility: "domain",
        manifest: {
          components: {},
          state: {},
          members: {
            list: { target: { projectionId: "filtered-list" } },
            dynamicList: { target: { projectionId: "dynamic-list" } },
          },
        },
        content: { html: '<Projection slot="list" /><Projection slot="dynamicList" />' },
      },
    }],
    projections: [
      {
        id: "filtered-list",
        revision: 1,
        input: {
          name: "Filtered List",
          description: "",
          visibility: "domain",
          componentId: "@ontomato/sdk:ObjectList",
          inputs: {},
          outputs: {},
          config: {},
          data: {
            rows: {
              source: { type: { kind: "ObjectType", id: "staff" } },
              read: "query",
              params: {
                filters: {
                  literal: [
                    { field: "status", operator: "eq", value: "active" },
                    { field: "tier", operator: "contains", value: "gold" },
                  ],
                },
                sort: {
                  literal: { field: "name", order: "asc" },
                },
              },
            },
          },
          operations: {},
        },
      },
      {
        id: "dynamic-list",
        revision: 1,
        input: {
          name: "Dynamic List",
          description: "",
          visibility: "domain",
          componentId: "@ontomato/sdk:ObjectList",
          inputs: {
            filters: { kind: "json" },
            sort: { kind: "json" },
          },
          outputs: {},
          config: {},
          data: {
            rows: {
              source: { type: { kind: "ObjectType", id: "staff" } },
              read: "query",
              params: {
                filters: { input: "filters" },
                sort: { input: "sort" },
              },
            },
          },
          operations: {},
        },
      },
    ],
  });

  const inspected = inspectApplicationPackage(createApplicationPackage("Filtered Directory", filteredFiles, sdk), sdk);
  const slots = applicationInputSlots(inspected);
  const fieldNames = slots
    .filter(slot => slot.inputType === "FIELD")
    .map(slot => slot.constraints.sourceId)
    .sort();
  expect(fieldNames).toEqual(["name", "status", "tier"]);
  for (const bogus of ["eq", "active", "contains", "gold", "asc", "filters", "sort"]) {
    expect(fieldNames).not.toContain(bogus);
  }

  // Also verify alternate filter/sort/fields literal shapes ({ op, value }, sort: [{ field, direction }], fields: [...]).
  const alternateProjFile = {
    path: "projections/filtered-list.json",
    encoding: "utf8" as const,
    content: JSON.stringify({
      name: "Alternate Filtered List",
      description: "",
      visibility: "domain",
      componentId: "@ontomato/sdk:ObjectList",
      inputs: {},
      outputs: {},
      config: {},
      data: {
        rows: {
          source: { type: { kind: "ObjectType", id: "staff" } },
          read: "query",
          params: {
            filters: { literal: [{ field: "status", op: "eq", value: "active" }] },
            sort: { literal: [{ field: "name", direction: "asc" }] },
            fields: { literal: ["email", "department"] },
          },
        },
      },
      operations: {},
    }),
  };
  const alternateSlots = applicationInputSlots({
    files: filteredFiles.map(file => file.path === "projections/filtered-list.json" ? alternateProjFile : file),
    source: inspected.source,
  });
  expect(alternateSlots.filter(slot => slot.inputType === "FIELD").map(slot => slot.constraints.sourceId).sort())
    .toEqual(["department", "email", "name", "status"]);

  // Export preview and export succeed when the ontology only defines the real attributes (never looking up "eq"/"asc"/"active").
  mocks.ontologyObjectTypeOptions.mockResolvedValueOnce({
    options: [{ primaryKey: "staff", value: "staff", label: "Staff" }],
  }).mockResolvedValueOnce({
    options: [{ primaryKey: "staff", value: "staff", label: "Staff" }],
  });
  const realAttributes = ["status", "tier", "name"].map(name => ({
    primaryKey: JSON.stringify(["staff", name]),
    label: `Staff ${name}`,
    fields: { className: "staff", name, type: "varchar" },
  }));
  mocks.ontologyAttributes.mockResolvedValue(realAttributes);
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: filteredFiles } : workspace);

  const preview = await previewMarketApplicationExport(owner, credentials, "app-filtered-directory");
  expect(preview.slots.filter(slot => slot.inputType === "FIELD").map(slot => slot.constraints.sourceId).sort())
    .toEqual(["name", "status", "tier"]);

  const exportedBytes = await exportMarketApplication(owner, credentials, "app-filtered-directory", {
    ...metadata,
    id: "example:application:filtered-directory",
  });
  const exported = readMarketPackage(exportedBytes);
  const exportedFields = exported.manifest.inputs
    .filter((input): input is Extract<typeof input, { type: "site" }> => input.type === "site" && input.inputType === "FIELD")
    .map(input => input.constraints.sourceId)
    .sort();
  expect(exportedFields).toEqual(["name", "status", "tier"]);

  // Binding rewrites only the field names, preserving filter operators, literal values, and sort order.
  const bindings: Record<string, { id: string; scope: { kind: "domain"; domainId: string } }> = {};
  for (const input of exported.manifest.inputs) {
    if (input.type !== "site") continue;
    const sourceId = String(input.constraints.sourceId);
    bindings[input.key] = {
      id: input.inputType === "OBJECT_TYPE" ? "employee" : `emp_${sourceId}`,
      scope: { kind: "domain", domainId: owner.domainId },
    };
  }
  const rebound = parseApplicationSource(bindApplicationInputs(
    inspectApplicationPayload(exported.files, sdk),
    exported.manifest.inputs,
    bindings,
    new Map(),
  )) as PackageSource;
  const listProj = rebound.projections.find(p => p.id === "filtered-list")!.input;
  expect(listProj.data.rows?.params).toEqual({
    filters: {
      literal: [
        { field: "emp_status", operator: "eq", value: "active" },
        { field: "emp_tier", operator: "contains", value: "gold" },
      ],
    },
    sort: { literal: { field: "emp_name", order: "asc" } },
  });
});

it("scopes FIELD slots per data binding on multi-object-type projections and excludes column resultFrom.field", async () => {
  const multiFiles = serializeApplicationSource({
    kind: "panel",
    appId: "app-multi-and-result-from",
    assets: [],
    application: {
      declaration: { names: { en: "Multi And ResultFrom" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/multi", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [{ id: "main", pageKey: "main", path: "/multi/main", panelId: "main-panel", names: { en: "Main" } }],
    },
    panels: [{
      id: "main-panel",
      revision: 1,
      input: {
        name: "Main",
        description: "",
        visibility: "domain",
        manifest: {
          components: {},
          state: {},
          members: {
            joined: { target: { projectionId: "multi-binding-list" } },
            probed: { target: { projectionId: "result-from-list" } },
          },
        },
        content: { html: '<Projection slot="joined" /><Projection slot="probed" />' },
      },
    }],
    projections: [
      {
        id: "multi-binding-list",
        revision: 1,
        input: {
          name: "Multi Binding List",
          description: "",
          visibility: "domain",
          componentId: "@ontomato/sdk:ObjectList",
          inputs: {},
          outputs: {},
          config: {},
          data: {
            staffRows: {
              source: { type: { kind: "ObjectType", id: "staff" } },
              read: "query",
              params: {
                filters: { literal: [{ field: "staff_status", operator: "eq", value: "active" }] },
                sort: { literal: { field: "full_name", order: "asc" } },
              },
            },
            departmentRows: {
              source: { type: { kind: "ObjectType", id: "department" } },
              read: "query",
              params: {
                filters: { literal: [{ field: "dept_code", operator: "eq", value: "ENG" }] },
                sort: { literal: { field: "dept_name", order: "desc" } },
              },
            },
            platformInstances: {
              source: { type: { kind: "PlatformObjectType", id: "platform:ObjectType" } },
              read: "instances",
              params: {
                className: { literal: "platform:ObjectType" },
                filters: { literal: [{ field: "platform_only_field", operator: "eq", value: "x" }] },
              },
            },
          },
          operations: {},
        },
      },
      {
        id: "result-from-list",
        revision: 1,
        input: {
          name: "ResultFrom List",
          description: "",
          visibility: "domain",
          componentId: "@ontomato/sdk:ObjectList",
          inputs: {},
          outputs: {},
          config: {
            columns: [
              { key: "full_name" },
              { key: "probeStatus", resultFrom: { operation: "probe", field: "probe_result_status" } },
            ],
            rowActions: {
              items: [
                {
                  kind: "operation",
                  operation: "probe",
                  when: { field: "active_flag", equals: true },
                },
              ],
            },
          },
          data: {
            rows: {
              source: { type: { kind: "ObjectType", id: "staff" } },
              read: "query",
              params: {},
            },
          },
          operations: {
            probe: {
              operation: { kind: "PlatformOperation", id: "platform:Object.probe" },
              target: { rowField: "owner_id" },
              params: {
                payload: { literal: { field: "not_an_ontology_field" } },
              },
            },
          },
        },
      },
    ],
  });

  const inspected = inspectApplicationPackage(createApplicationPackage("Multi And ResultFrom", multiFiles, sdk), sdk);
  const slots = applicationInputSlots(inspected);

  const objectTypeKeys = new Map(
    slots
      .filter(slot => slot.inputType === "OBJECT_TYPE")
      .map(slot => [String(slot.constraints.sourceId), slot.key]),
  );
  expect([...objectTypeKeys.keys()].sort()).toEqual(["department", "staff"]);

  const fieldSlots = slots
    .filter(slot => slot.inputType === "FIELD")
    .map(slot => ({
      objectType: slot.constraints.objectType,
      sourceId: slot.constraints.sourceId,
      dependsOn: slot.dependsOn,
    }))
    .sort((a, b) => `${String(a.objectType)}:${String(a.sourceId)}`.localeCompare(`${String(b.objectType)}:${String(b.sourceId)}`));

  expect(fieldSlots).toEqual([
    { objectType: "department", sourceId: "dept_code", dependsOn: [objectTypeKeys.get("department")] },
    { objectType: "department", sourceId: "dept_name", dependsOn: [objectTypeKeys.get("department")] },
    { objectType: "staff", sourceId: "active_flag", dependsOn: [objectTypeKeys.get("staff")] },
    { objectType: "staff", sourceId: "full_name", dependsOn: [objectTypeKeys.get("staff")] },
    { objectType: "staff", sourceId: "owner_id", dependsOn: [objectTypeKeys.get("staff")] },
    { objectType: "staff", sourceId: "staff_status", dependsOn: [objectTypeKeys.get("staff")] },
  ]);

  const extractedFieldNames = fieldSlots.map(item => item.sourceId);
  expect(extractedFieldNames).not.toContain("probe_result_status");
  expect(extractedFieldNames).not.toContain("not_an_ontology_field");
  expect(extractedFieldNames).not.toContain("platform_only_field");

  // Also verify params.fields.literal on a multi-object-type projection binds each datum's fields to its own objectType.
  const multiWithFieldsProj = {
    path: "projections/multi-binding-list.json",
    encoding: "utf8" as const,
    content: JSON.stringify({
      name: "Multi Binding List",
      description: "",
      visibility: "domain",
      componentId: "@ontomato/sdk:ObjectList",
      inputs: {},
      outputs: {},
      config: {},
      data: {
        staffRows: {
          source: { type: { kind: "ObjectType", id: "staff" } },
          read: "query",
          params: { fields: { literal: ["email"] } },
        },
        departmentRows: {
          source: { type: { kind: "ObjectType", id: "department" } },
          read: "query",
          params: { fields: { literal: ["cost_center"] } },
        },
      },
      operations: {},
    }),
  };
  const multiWithFieldsSlots = applicationInputSlots({
    files: multiFiles.map(file => file.path === "projections/multi-binding-list.json" ? multiWithFieldsProj : file),
    source: inspected.source,
  });
  expect(
    multiWithFieldsSlots
      .filter(slot => slot.inputType === "FIELD")
      .map(slot => `${String(slot.constraints.objectType)}.${String(slot.constraints.sourceId)}`)
      .sort(),
  ).toEqual(["department.cost_center", "staff.active_flag", "staff.email", "staff.owner_id"]);

  // Export preview succeeds when ontology defines only the real staff & department fields (never looking up resultFrom.field).
  mocks.ontologyObjectTypeOptions.mockResolvedValue({
    options: [
      { primaryKey: "staff", value: "staff", label: "Staff" },
      { primaryKey: "department", value: "department", label: "Department" },
    ],
  });
  mocks.ontologyAttributes.mockResolvedValue([
    ...["staff_status", "full_name", "active_flag", "owner_id"].map(name => ({
      primaryKey: JSON.stringify(["staff", name]),
      label: `staff ${name}`,
      fields: { className: "staff", name, type: "varchar" },
    })),
    ...["dept_code", "dept_name"].map(name => ({
      primaryKey: JSON.stringify(["department", name]),
      label: `department ${name}`,
      fields: { className: "department", name, type: "varchar" },
    })),
  ]);
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: multiFiles } : workspace);

  const preview = await previewMarketApplicationExport(owner, credentials, "app-multi-and-result-from");
  expect(
    preview.slots
      .filter(slot => slot.inputType === "FIELD")
      .map(slot => `${String(slot.constraints.objectType)}.${String(slot.constraints.sourceId)}`)
      .sort(),
  ).toEqual([
    "department.dept_code",
    "department.dept_name",
    "staff.active_flag",
    "staff.full_name",
    "staff.owner_id",
    "staff.staff_status",
  ]);
});

it("extracts OBJECT_TYPE and FIELD slots from platform:ObjectType.instances static business className while excluding platform className", async () => {
  const instancesFiles = serializeApplicationSource({
    kind: "panel",
    appId: "app-instances-read",
    assets: [],
    application: {
      declaration: { names: { en: "Instances Read" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/instances", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [{ id: "main", pageKey: "main", path: "/instances/main", panelId: "main-panel", names: { en: "Main" } }],
    },
    panels: [{
      id: "main-panel",
      revision: 1,
      input: {
        name: "Main",
        description: "",
        visibility: "domain",
        manifest: {
          components: {},
          state: {},
          members: {
            list: { target: { projectionId: "instances-list" } },
          },
        },
        content: { html: '<Projection slot="list" />' },
      },
    }],
    projections: [{
      id: "instances-list",
      revision: 1,
      input: {
        name: "Instances List",
        description: "",
        visibility: "domain",
        componentId: "@ontomato/sdk:ObjectList",
        inputs: { dynamicClass: { kind: "scalar", type: "string" } },
        outputs: {},
        config: {},
        data: {
          staffInstances: {
            source: { type: { kind: "PlatformObjectType", id: "platform:ObjectType" } },
            read: "instances",
            params: {
              className: { literal: "staff" },
              filters: { literal: [{ field: "status", operator: "eq", value: "active" }] },
              sort: { literal: { field: "full_name", order: "asc" } },
            },
          },
          platformInstances: {
            source: { type: { kind: "PlatformObjectType", id: "platform:ObjectType" } },
            read: "instances",
            params: {
              className: { literal: "platform:ObjectType" },
              filters: { literal: [{ field: "platform_only_field", operator: "eq", value: "x" }] },
            },
          },
          dynamicInstances: {
            source: { type: { kind: "PlatformObjectType", id: "platform:ObjectType" } },
            read: "instances",
            params: {
              className: { input: "dynamicClass" },
              filters: { literal: [{ field: "dynamic_only_field", operator: "eq", value: "y" }] },
            },
          },
        },
        operations: {},
      },
    }],
  });

  const inspected = inspectApplicationPackage(createApplicationPackage("Instances Read", instancesFiles, sdk), sdk);
  const slots = applicationInputSlots(inspected);
  const objectTypeSlot = slots.find(slot => slot.inputType === "OBJECT_TYPE");
  expect(objectTypeSlot).toMatchObject({
    inputType: "OBJECT_TYPE",
    constraints: { sourceId: "staff" },
    usePoints: ["projections/instances-list.json#/data/staffInstances/params/className/literal"],
  });
  expect(
    slots
      .filter(slot => slot.inputType === "FIELD")
      .map(slot => ({
        objectType: slot.constraints.objectType,
        sourceId: slot.constraints.sourceId,
        dependsOn: slot.dependsOn,
      }))
      .sort((a, b) => String(a.sourceId).localeCompare(String(b.sourceId))),
  ).toEqual([
    { objectType: "staff", sourceId: "full_name", dependsOn: [objectTypeSlot!.key] },
    { objectType: "staff", sourceId: "status", dependsOn: [objectTypeSlot!.key] },
  ]);

  mocks.ontologyObjectTypeOptions.mockResolvedValue({
    options: [{ primaryKey: "staff", value: "staff", label: "Staff" }],
  });
  mocks.ontologyAttributes.mockResolvedValue(["status", "full_name"].map(name => ({
    primaryKey: JSON.stringify(["staff", name]),
    label: `Staff ${name}`,
    fields: { className: "staff", name, type: "varchar" },
  })));
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: instancesFiles } : workspace);

  const exportedBytes = await exportMarketApplication(owner, credentials, "app-instances-read", {
    ...metadata,
    id: "example:application:instances-read",
  });
  const exported = readMarketPackage(exportedBytes);
  const bindings: Record<string, { id: string; scope: { kind: "domain"; domainId: string } }> = {};
  for (const input of exported.manifest.inputs) {
    if (input.type !== "site") continue;
    const sourceId = String(input.constraints.sourceId);
    bindings[input.key] = {
      id: input.inputType === "OBJECT_TYPE" ? "employee" : `emp_${sourceId}`,
      scope: { kind: "domain", domainId: owner.domainId },
    };
  }
  const rebound = parseApplicationSource(bindApplicationInputs(
    inspectApplicationPayload(exported.files, sdk),
    exported.manifest.inputs,
    bindings,
    new Map(),
  )) as PackageSource;
  expect(rebound.projections[0]!.input.data.staffInstances?.params).toEqual({
    className: { literal: "employee" },
    filters: { literal: [{ field: "emp_status", operator: "eq", value: "active" }] },
    sort: { literal: { field: "emp_full_name", order: "asc" } },
  });
  expect(rebound.projections[0]!.input.data.platformInstances?.params).toEqual({
    className: { literal: "platform:ObjectType" },
    filters: { literal: [{ field: "platform_only_field", operator: "eq", value: "x" }] },
  });
});

it("extracts operation rowField only from target.rowField and params.<name>.rowField, ignoring literal JSON rowField keys", async () => {
  const opFiles = serializeApplicationSource({
    kind: "panel",
    appId: "app-op-rowfield",
    assets: [],
    application: {
      declaration: { names: { en: "Op RowField" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/op-rowfield", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [{ id: "main", pageKey: "main", path: "/op-rowfield/main", panelId: "main-panel", names: { en: "Main" } }],
    },
    panels: [{
      id: "main-panel",
      revision: 1,
      input: {
        name: "Main",
        description: "",
        visibility: "domain",
        manifest: {
          components: {},
          state: {},
          members: {
            list: { target: { projectionId: "op-list" } },
          },
        },
        content: { html: '<Projection slot="list" />' },
      },
    }],
    projections: [{
      id: "op-list",
      revision: 1,
      input: {
        name: "Op List",
        description: "",
        visibility: "domain",
        componentId: "@ontomato/sdk:ObjectList",
        inputs: {},
        outputs: {},
        config: {},
        data: {
          rows: {
            source: { type: { kind: "ObjectType", id: "staff" } },
            read: "query",
            params: {},
          },
        },
        operations: {
          approve: {
            operation: { kind: "PlatformOperation", id: "platform:Object.approve" },
            target: { rowField: "owner_id" },
            params: {
              reviewer: { rowField: "reviewer_id" },
              payload: {
                literal: {
                  rowField: "literal_top_row_field",
                  nested: { rowField: "literal_nested_row_field" },
                },
              },
            },
          },
        },
      },
    }],
  });

  const inspected = inspectApplicationPackage(createApplicationPackage("Op RowField", opFiles, sdk), sdk);
  const fieldSlots = applicationInputSlots(inspected).filter(slot => slot.inputType === "FIELD");
  expect(fieldSlots.map(slot => ({
    sourceId: slot.constraints.sourceId,
    usePoints: slot.usePoints,
  })).sort((a, b) => String(a.sourceId).localeCompare(String(b.sourceId)))).toEqual([
    { sourceId: "owner_id", usePoints: ["projections/op-list.json#/operations/approve/target/rowField"] },
    { sourceId: "reviewer_id", usePoints: ["projections/op-list.json#/operations/approve/params/reviewer/rowField"] },
  ]);

  mocks.ontologyObjectTypeOptions.mockResolvedValue({
    options: [{ primaryKey: "staff", value: "staff", label: "Staff" }],
  });
  mocks.ontologyAttributes.mockResolvedValue(["owner_id", "reviewer_id"].map(name => ({
    primaryKey: JSON.stringify(["staff", name]),
    label: `Staff ${name}`,
    fields: { className: "staff", name, type: "varchar" },
  })));
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: opFiles } : workspace);

  const exportedBytes = await exportMarketApplication(owner, credentials, "app-op-rowfield", {
    ...metadata,
    id: "example:application:op-rowfield",
  });
  const exported = readMarketPackage(exportedBytes);
  const bindings: Record<string, { id: string; scope: { kind: "domain"; domainId: string } }> = {};
  for (const input of exported.manifest.inputs) {
    if (input.type !== "site") continue;
    const sourceId = String(input.constraints.sourceId);
    bindings[input.key] = {
      id: input.inputType === "OBJECT_TYPE" ? "employee" : `emp_${sourceId}`,
      scope: { kind: "domain", domainId: owner.domainId },
    };
  }
  const rebound = parseApplicationSource(bindApplicationInputs(
    inspectApplicationPayload(exported.files, sdk),
    exported.manifest.inputs,
    bindings,
    new Map(),
  )) as PackageSource;
  expect(rebound.projections[0]!.input.operations?.approve).toEqual({
    operation: { kind: "PlatformOperation", id: "platform:Object.approve" },
    target: { rowField: "emp_owner_id" },
    params: {
      reviewer: { rowField: "emp_reviewer_id" },
      payload: {
        literal: {
          rowField: "literal_top_row_field",
          nested: { rowField: "literal_nested_row_field" },
        },
      },
    },
  });
});

it("exports an ordinary MetricChart and derives its metric input from data.result", async () => {
  const base = parseApplicationSource(files);
  if (base.kind !== "panel-app") throw new Error("Expected a panel application");
  const [page] = base.panels;
  const chartFile = {
    ontomato: {},
    dataset: [{ id: "metric", dimensions: ["name", "value"], source: [] }],
    series: [{ id: "main", type: "bar", datasetId: "metric", encode: { x: "name", y: "value" } }],
  };
  const chartFiles = serializeApplicationSource({
    kind: "panel", appId: "app-old", application: base.application,
    panels: [{ id: page.id, revision: 1, input: { ...page.input,
      manifest: { state: {}, members: { chart: { target: { projectionId: "sales-chart" } } } },
      content: { html: '<Projection slot="chart" />' },
    } }],
    projections: [{ id: "sales-chart", revision: 1, input: {
      name: "Sales chart", description: "", visibility: "private", componentId: "@ontomato/sdk:MetricChart",
      data: { result: { source: { object: { literal: { className: "platform:MetricView", primaryKey: "sales" } } }, read: "result", params: {} } },
      config: { chartFile }, inputs: {}, outputs: {},
    } }],
  });
  mocks.request.mockImplementation(async (path: string) =>
    path.endsWith("/export") ? { commit: workspace.headCommit, files: chartFiles } : workspace);
  const { PlatformOntologyOwnerReaders } = await import("../../platform-ontology/owners");
  const metricViews = vi.spyOn(PlatformOntologyOwnerReaders.prototype, "metricViews")
    .mockResolvedValue({ ok: true, data: [{ id: "sales", name: "Sales", status: "PUBLISHED" }] });
  try {
    const preview = await previewMarketApplicationExport(owner, credentials, "app-old");
    expect(preview.slots).toContainEqual(expect.objectContaining({
      inputType: "METRIC", constraints: { sourceId: "sales" },
      usePoints: ["projections/sales-chart.json#/data/result/source/object/literal/primaryKey"],
    }));
    const archive = readMarketPackage(await exportMarketApplication(owner, credentials, "app-old", metadata));
    const drawing = [...archive.files.entries()].find(([path]) => path.endsWith("projections/sales-chart.json"));
    expect(JSON.parse(drawing![1].toString())).toMatchObject({ componentId: "@ontomato/sdk:MetricChart", config: { chartFile } });
  } finally {
    metricViews.mockRestore();
  }
});
