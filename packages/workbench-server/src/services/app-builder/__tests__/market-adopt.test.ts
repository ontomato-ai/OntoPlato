import AdmZip from "adm-zip";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { MarketInstallation } from "@ontomato/contracts/market";
import type { ProductPanelInput, ProductProjectionInput } from "@ontomato/contracts/product-panels";
import { createMarketPackage } from "../../market/manifest";
import { adoptMarketAsset, preflightMarketAdopt } from "../../market/adopt";
import { createApplicationPackage } from "../application-package";
import { applicationMarketOwner } from "../market-owner";
import { serializeApplicationSource } from "../source-codec";

const sdk = { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 };
const domainId = "domain-target";
const userId = "admin-1";
const credentials = { token: "domain-token", locale: "en" };
const caller = { userId, credentials };
const maintainer = { name: "Example", contact: "https://example.com" };
const emptyUsedBy = {
  applications: [], frames: [], panels: [], projections: [], objectDetails: [], components: [], agents: [],
  hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
};

const mocks = vi.hoisted(() => ({
  postStorage: vi.fn(),
  getStoredProducts: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  appRecord: vi.fn(),
  listAssets: vi.fn(),
  findResourceOwners: vi.fn(),
  claimUnclaimedResources: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  postStorage: mocks.postStorage,
  getStoredProducts: mocks.getStoredProducts,
  readStoredProductUsedBy: mocks.readStoredProductUsedBy,
  evictProductStorageCacheEntry: vi.fn(),
  parseProductStorageConflict: () => undefined,
}));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: async <T>(fn: (client: unknown) => Promise<T>) => fn({}),
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({
  lockProducts: async () => {},
}));
vi.mock("../../application-assets/store", () => ({
  applicationAssetsStore: { listAll: mocks.listAssets },
}));
vi.mock("../project-store", () => ({
  appBuilderProjectStore: {
    findResourceOwners: mocks.findResourceOwners,
    claimUnclaimedResources: mocks.claimUnclaimedResources,
  },
}));
vi.mock("../project-service", () => ({
  assertNoForeignResourceOwnership: () => {},
}));
vi.mock("../sdk", () => ({
  readCurrentAppSdkRelease: async () => ({ manifest: sdk }),
}));
vi.mock("../../product-panels/application-catalogue", () => ({
  applicationCatalogueClient: () => ({ record: mocks.appRecord }),
}));

function buildAppPackageWithInputs(options: { includeUnwiredPanel?: boolean } = {}) {
  const ownPanel: ProductPanelInput = {
    name: "Home",
    description: "",
    visibility: "private",
    manifest: {
      components: {},
      state: {},
      members: { chart: { target: { projectionId: "chart-proj" } } },
    },
    content: { html: '<Projection slot="chart" />' },
  };
  const ownProjection: ProductProjectionInput = {
    name: "Chart",
    description: "",
    visibility: "private",
    componentId: "@example/charts:Chart",
    data: {},
    inputs: {},
    outputs: {},
    config: {},
  };
  const panels = [
    { id: "home", revision: 1, input: ownPanel },
    ...(options.includeUnwiredPanel
      ? [{
          id: "unwired-panel",
          revision: 1,
          input: {
            name: "Unwired",
            description: "",
            visibility: "private" as const,
            manifest: { components: {}, state: {}, members: {} },
            content: { html: "<p>Unwired</p>" },
          },
        }]
      : []),
  ];
  const files = serializeApplicationSource({
    kind: "panel",
    appId: "app-source",
    assets: [],
    application: {
      declaration: { names: { en: "Source App" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/source", renderer: "panels" },
      initialOpenEntryIds: [],
      delivery: { panels: [], projections: [], packages: ["@example/charts"], agents: [], skills: [] },
      panelUses: [
        { id: "main", pageKey: "main", path: "/source/main", panelId: "home", names: { en: "Main" } },
        { id: "ext", pageKey: "ext", path: "/source/ext", panelId: "external-ref-panel", names: { en: "External" } },
      ],
    },
    panels,
    projections: [{ id: "chart-proj", revision: 1, input: ownProjection }],
  });
  const zip = new AdmZip(createApplicationPackage("Source App", files, sdk));
  const payload = new Map<string, Uint8Array>(zip.getEntries().map(entry => [entry.entryName, entry.getData()]));
  const bytes = createMarketPackage(payload, {
    id: "example:application:wired-app",
    kind: "application",
    version: "1.0.0",
    platformRange: "^5.0.0",
    title: "Wired App",
    description: "App with external panel and component package inputs",
    provides: options.includeUnwiredPanel ? ["home", "unwired-panel", "chart-proj"] : ["home", "chart-proj"],
    inputs: [
      {
        key: "charts-pkg",
        title: "Charts",
        type: "package",
        id: "example:component-package:charts",
        versionRange: "^1.0.0",
        scopes: ["deployment", "domain"],
        uses: ["@example/charts:Chart"],
        required: true,
        usePoints: ["application.json#/delivery/packages/0", "projections/chart-proj.json#/componentId"],
      },
      {
        key: "ext-panel",
        title: "External Panel",
        type: "site",
        inputType: "PANEL",
        constraints: { sourceId: "external-ref-panel" },
        required: true,
        usePoints: ["application.json#/panelUses/1/panelId"],
      },
    ],
    maintainer,
  }, "public");
  return { bytes, ownPanel, ownProjection };
}

describe("application in-place adoption verification (P1-1 & P1-2)", () => {
  const platformChartsInstallId = "11111111-1111-4111-8111-111111111111";
  const platformChartsInstallation: MarketInstallation = {
    instanceId: platformChartsInstallId,
    id: "example:component-package:charts",
    title: "Charts",
    version: "1.2.0",
    platformRange: "^5.0.0",
    checksum: "sha256:" + "a".repeat(64),
    sourceLevel: "public",
    acquisition: "source",
    scope: { kind: "deployment" },
    inputs: {},
    grants: [],
    products: [
      { kind: "PLATFORM_COMPONENT_PACKAGE", id: "@example/charts", version: "1.2.0", ownership: "installed", sourceId: "@example/charts" },
      { kind: "COMPONENT", id: "@example/charts:Chart", version: "1.2.0", ownership: "installed", sourceId: "@example/charts:Chart" },
    ],
  };

  let adoptCalls: Array<{ path: string; body: Record<string, unknown> }>;
  let livePanels: Map<string, { id: string; kind: "PANEL"; revision: number; definition: ProductPanelInput }>;
  let liveProjections: Map<string, { id: string; kind: "PROJECTION"; revision: number; definition: ProductProjectionInput }>;

  beforeEach(() => {
    vi.clearAllMocks();
    adoptCalls = [];
    livePanels = new Map([
      ["live-home", {
        id: "live-home",
        kind: "PANEL",
        revision: 5,
        definition: {
          name: "Home",
          description: "",
          visibility: "domain",
          manifest: { components: {}, state: {}, members: { chart: { target: { projectionId: "live-chart" } } } },
          content: { html: '<Projection slot="chart" />' },
        },
      }],
    ]);
    liveProjections = new Map([
      ["live-chart", {
        id: "live-chart",
        kind: "PROJECTION",
        revision: 7,
        definition: {
          name: "Chart",
          description: "",
          visibility: "domain",
          componentId: "@example/charts:Chart",
          data: {},
          inputs: {},
          outputs: {},
          config: {},
        },
      }],
    ]);

    mocks.listAssets.mockResolvedValue([]);
    mocks.findResourceOwners.mockResolvedValue(new Map());
    mocks.claimUnclaimedResources.mockResolvedValue({ panels: new Map(), projections: new Map() });
    mocks.readStoredProductUsedBy.mockResolvedValue(emptyUsedBy);
    mocks.appRecord.mockResolvedValue({
      id: "app-live",
      source: "domain",
      canMaintain: true,
      names: { en: "Live App" },
      descriptions: {},
      icon: "app-window",
      groups: [],
      entry: { path: "/live-custom", renderer: "panels" },
      delivery: { panels: [], projections: [], packages: ["@example/charts"], agents: [], skills: [] },
      panelUses: [
        { id: "main", pageKey: "live-main", path: "/live-custom/main", panelId: "live-home", names: { en: "Main" } },
        { id: "ext", pageKey: "live-ext", path: "/live-custom/ext", panelId: "ext-panel-live", names: { en: "External" } },
      ],
    });
    mocks.getStoredProducts.mockImplementation(async (_domain: string, kind: string, ids: readonly string[]) => {
      const source = kind === "PANEL" ? livePanels : liveProjections;
      const result = new Map<string, unknown>();
      for (const id of ids) {
        const rec = source.get(id);
        if (rec) result.set(id, rec);
      }
      return result;
    });
    mocks.postStorage.mockImplementation(async (_op: string, path: string, body: Record<string, unknown>) => {
      if (path === "/internal/product-storage/market-installations/access") {
        return { domainId, canRead: true, canChange: true, installations: [] };
      }
      if (path === "/internal/product-storage/market-installations/list") {
        return { domainId, installations: [] };
      }
      if (path === "/internal/platform/applications/app-live/market/adopt") {
        adoptCalls.push({ path, body });
        const { instanceId, ...artifactFacts } = body.artifact as Record<string, unknown>;
        const defs = body.definitions as Array<{ kind: string; id: string; sourceId: string; expectedRevision: number }>;
        return {
          instanceId: String(instanceId),
          domainId,
          facts: {
            ...artifactFacts,
            products: [
              { kind: "APPLICATION", id: "app-live", version: String(artifactFacts.version), ownership: "installed" },
              ...defs.map(d => ({
                kind: d.kind, id: d.id, version: String(d.expectedRevision), ownership: "installed", sourceId: d.sourceId,
              })),
            ],
            grants: [],
          },
        };
      }
      throw new Error(`Unexpected postStorage path: ${path}`);
    });
  });

  function spyAuthorizedCandidates(options: { includeExtPanel?: boolean; includeCharts?: boolean } = {}) {
    const includeExtPanel = options.includeExtPanel ?? true;
    const includeCharts = options.includeCharts ?? true;
    return vi.spyOn(applicationMarketOwner, "preflight").mockResolvedValue({
      prepared: {
        pack: {} as never,
        installations: new Map(includeCharts ? [[platformChartsInstallId, platformChartsInstallation]] : []),
      },
      candidates: new Map([
        ["charts-pkg", includeCharts
          ? [{
              target: { id: "@example/charts", scope: { kind: "deployment" }, installationId: platformChartsInstallId },
              label: "@example/charts (Deployment)",
              package: { id: "example:component-package:charts", version: "1.2.0", provides: ["@example/charts:Chart"] },
            }]
          : []],
        ["ext-panel", includeExtPanel
          ? [{
              target: { id: "ext-panel-live", scope: { kind: "domain", domainId } },
              label: "External Panel",
            }]
          : []],
      ]),
      issues: [],
      impacts: [],
    });
  }

  it("verifies ownership, normalized payload, revisions, and live input wiring, keeping external panels out of installed definitions", async () => {
    const { bytes } = buildAppPackageWithInputs();
    const preflightSpy = spyAuthorizedCandidates();
    try {
      const pre = await preflightMarketAdopt(caller, { kind: "application", assetId: "app-live" }, [bytes]);
      expect(pre.ok).toBe(true);
      expect(pre.issues).toEqual([]);

      const adopted = await adoptMarketAsset(caller, { kind: "application", assetId: "app-live" }, [bytes]);
      expect(adoptCalls).toHaveLength(1);
      expect(adoptCalls[0]!.body.expectedEntryIds).toEqual(["main", "ext"]);
      expect(adoptCalls[0]!.body.definitions).toEqual([
        { kind: "PANEL", id: "live-home", sourceId: "home", expectedRevision: 5 },
        { kind: "PROJECTION", id: "live-chart", sourceId: "chart-proj", expectedRevision: 7 },
      ]);
      // External panel is persisted as a verified input, NEVER locked as an installed definition.
      expect(adopted.installation.products.some(product => product.id === "ext-panel-live")).toBe(false);
      expect(adopted.installation.inputs["ext-panel"]).toMatchObject({
        id: "ext-panel-live",
        scope: { kind: "domain", domainId },
        inputType: "PANEL",
      });
      expect(adopted.installation.inputs["charts-pkg"]).toMatchObject({
        id: "@example/charts",
        scope: { kind: "deployment" },
        installationId: platformChartsInstallId,
        inputType: "PACKAGE",
      });
      expect(mocks.claimUnclaimedResources).toHaveBeenCalledTimes(1);
    } finally {
      preflightSpy.mockRestore();
    }
  });

  it("rejects adoption when live panel/projection payload or static assets differ from the market package (P1-1)", async () => {
    const { bytes } = buildAppPackageWithInputs();
    const preflightSpy = spyAuthorizedCandidates();
    try {
      livePanels.get("live-home")!.definition.content.html = '<Projection slot="chart" /><p>Tampered</p>';
      const pre = await preflightMarketAdopt(caller, { kind: "application", assetId: "app-live" }, [bytes]);
      expect(pre.ok).toBe(false);
      expect(pre.issues).toContainEqual(expect.objectContaining({ code: "MARKET_ADOPT_MISMATCH", reference: "live-home" }));
      await expect(adoptMarketAsset(caller, { kind: "application", assetId: "app-live" }, [bytes]))
        .rejects.toMatchObject({ status: 409, code: "MARKET_ADOPT_MISMATCH" });
      expect(adoptCalls).toHaveLength(0);

      // Restore panel HTML, mismatch static assets instead.
      livePanels.get("live-home")!.definition.content.html = '<Projection slot="chart" />';
      mocks.listAssets.mockResolvedValue([
        { path: "assets/extra.png", digest: "e".repeat(64), mime: "image/png", size: 3, bytes: Buffer.from("png") },
      ]);
      const assetPre = await preflightMarketAdopt(caller, { kind: "application", assetId: "app-live" }, [bytes]);
      expect(assetPre.ok).toBe(false);
      expect(assetPre.issues).toContainEqual(expect.objectContaining({ code: "MARKET_ADOPT_MISMATCH" }));
    } finally {
      preflightSpy.mockRestore();
    }
  });

  it("refuses locking foreign-owned, externally shared, or unwired domain panels as installed assets (P1-1)", async () => {
    const { bytes } = buildAppPackageWithInputs();
    const preflightSpy = spyAuthorizedCandidates();
    try {
      // 1. Panel owned by another application.
      mocks.findResourceOwners.mockResolvedValueOnce(new Map([["live-home", "other-app"]]));
      const foreignPre = await preflightMarketAdopt(caller, { kind: "application", assetId: "app-live" }, [bytes]);
      expect(foreignPre.ok).toBe(false);
      expect(foreignPre.issues).toContainEqual(expect.objectContaining({ code: "MARKET_ADOPT_MISMATCH", reference: "live-home" }));

      // 2. Unclaimed panel shared by another application.
      mocks.readStoredProductUsedBy.mockResolvedValueOnce({
        ...emptyUsedBy,
        applications: [{ applicationId: "other-app", entryId: "e1", path: "/other" }],
      });
      const sharedPre = await preflightMarketAdopt(caller, { kind: "application", assetId: "app-live" }, [bytes]);
      expect(sharedPre.ok).toBe(false);
      expect(sharedPre.issues).toContainEqual(expect.objectContaining({ code: "MARKET_ADOPT_MISMATCH", reference: "live-home" }));

      // 3. Unwired domain panel exists with same ID as package's unwired-panel, but is NOT reachable from app-live.
      const { bytes: withUnwired } = buildAppPackageWithInputs({ includeUnwiredPanel: true });
      livePanels.set("unwired-panel", {
        id: "unwired-panel",
        kind: "PANEL",
        revision: 1,
        definition: {
          name: "Unwired",
          description: "",
          visibility: "domain",
          manifest: { components: {}, state: {}, members: {} },
          content: { html: "<p>Unwired</p>" },
        },
      });
      const unwiredPre = await preflightMarketAdopt(caller, { kind: "application", assetId: "app-live" }, [withUnwired]);
      expect(unwiredPre.ok).toBe(false);
      expect(unwiredPre.issues).toContainEqual(expect.objectContaining({
        code: "MARKET_ADOPT_MISMATCH",
        reference: "unwired-panel",
      }));
    } finally {
      preflightSpy.mockRestore();
    }
  });

  it("rejects unauthorized targets, spoofed request.inputs, and unknown inputs in both preflight and adopt (P1-2)", async () => {
    const { bytes } = buildAppPackageWithInputs();

    // 1. Live wiring points to a panel the caller is not authorized to use (absent from owner candidates).
    const unauthorizedSpy = spyAuthorizedCandidates({ includeExtPanel: false });
    try {
      const pre = await preflightMarketAdopt(caller, { kind: "application", assetId: "app-live" }, [bytes]);
      expect(pre.ok).toBe(false);
      expect(pre.issues).toContainEqual(expect.objectContaining({ code: "MARKET_ADOPT_INPUT_INVALID", input: "ext-panel" }));
      await expect(adoptMarketAsset(caller, { kind: "application", assetId: "app-live" }, [bytes]))
        .rejects.toMatchObject({ status: 409, code: "MARKET_ADOPT_INPUT_INVALID" });
    } finally {
      unauthorizedSpy.mockRestore();
    }

    // 2. Spoofed request.inputs disagrees with live wiring / uses cross-domain scope / unknown key.
    const authorizedSpy = spyAuthorizedCandidates();
    try {
      const spoofedReq = {
        kind: "application" as const,
        assetId: "app-live",
        inputs: {
          "ext-panel": { id: "spoofed-panel", scope: { kind: "domain" as const, domainId: "other-domain" } },
          "unknown-key": { id: "x", scope: { kind: "domain" as const, domainId } },
        },
      };
      const spoofPre = await preflightMarketAdopt(caller, spoofedReq, [bytes]);
      expect(spoofPre.ok).toBe(false);
      expect(spoofPre.issues).toContainEqual(expect.objectContaining({ code: "MARKET_ADOPT_INPUT_INVALID", input: "ext-panel" }));
      expect(spoofPre.issues).toContainEqual(expect.objectContaining({ code: "MARKET_ADOPT_INPUT_INVALID", input: "unknown-key" }));
      await expect(adoptMarketAsset(caller, spoofedReq, [bytes]))
        .rejects.toMatchObject({ status: 409, code: "MARKET_ADOPT_INPUT_INVALID" });
      expect(adoptCalls).toHaveLength(0);
    } finally {
      authorizedSpy.mockRestore();
    }
  });
});
