import AdmZip from "adm-zip";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import type { MarketInstallation } from "@ontomato/contracts/market";
import type { ProductPanelInput, ProductProjectionInput } from "@ontomato/contracts/product-panels";
import { createMarketPackage, readMarketPackage, type MarketPackage } from "../../market/manifest";
import { MarketInstaller } from "../../market/installer";
import { javaMarketInstallations } from "../../market/installation-store";
import type { MarketOwner } from "../../market/owners";
import { componentPackageDependencyTarget } from "../../component-packages/market-owner";
import { skillDependencyTarget } from "../../skills/market-owner";
import { createApplicationPackage } from "../application-package";
import { exportMarketApplication } from "../market-export";
import { bindApplicationInputs } from "../market-inputs";
import { applicationMarketOwner, installedApplicationId } from "../market-owner";
import { serializeApplicationSource, type LivePanelApplicationSnapshot } from "../source-codec";

const sdk = { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 };
const domainId = "domain-target";
const userId = "admin-user";
const credentials = { token: "test-token", locale: "en" };
const actor = { userId, credentials, scope: { kind: "domain" as const, domainId } };
const maintainer = { name: "Example", contact: "https://example.com/contact" };

interface StoredApplication {
  id: string;
  names: Record<string, string>;
  descriptions: Record<string, string>;
  icon: string;
  entry: { path: string; renderer: "panels" };
  framePanelId?: string;
  delivery?: { panels: string[]; projections: string[]; packages: string[]; agents: string[]; skills: unknown[] };
  panelUses: Array<Record<string, unknown>>;
}

interface JavaInstallation {
  instanceId: string;
  domainId: string;
  facts: Omit<MarketInstallation, "instanceId" | "scope">;
}

const state = vi.hoisted(() => ({
  products: new Map<string, StoredProductRecord>(),
  applications: new Map<string, StoredApplication>(),
  installations: new Map<string, JavaInstallation>(),
  domainPackages: [] as Array<Record<string, unknown>>,
  domainSkills: new Set<string>(),
  validatedPanels: [] as Array<{ applicationId?: string; uses: Array<{ id: string; panelId: string }> }>,
}));

function productKey(domain: string, kind: "PANEL" | "PROJECTION" | "COMPONENT", id: string) {
  return `${domain}:${kind}:${id}`;
}

vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: async <T>(fn: (client: unknown) => Promise<T>) => fn({}),
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({
  lockProducts: async () => {},
}));
vi.mock("../../product-panels/definition-stream", () => ({
  notifyProductDefinitionChanged: async () => {},
}));
vi.mock("../../application-assets/store", () => ({
  applicationAssetsStore: {
    replaceAll: async () => {},
    listAll: async () => [],
    listManifest: async () => ({}),
  },
}));
vi.mock("../project-store", () => ({
  appBuilderProjectStore: {
    claimUnclaimedResources: async () => ({ panels: new Map(), projections: new Map() }),
    removeOwnedResources: async () => {},
  },
}));
vi.mock("../sdk", () => ({
  readCurrentAppSdkRelease: async () => ({ manifest: sdk }),
  readCurrentAppSdkComponents: async () => ({
    version: "1.1",
    digest: "d".repeat(64),
    catalogue: {
      version: "1.1",
      components: [{
        componentId: "InfoBanner",
        module: "@ontomato/sdk/base",
        exportName: "InfoBanner",
        role: "presentation" as const,
        meaning: "Banner",
        data: {},
        ports: { props: [], events: [], slots: [] },
      }],
    },
  }),
}));
vi.mock("../../product-governance/authorization", async importOriginal => {
  const actual = await importOriginal<typeof import("../../product-governance/authorization")>();
  return {
    ...actual,
    decideObjects: async (items: readonly unknown[]) => items.map(() => ({ allowed: true, code: "ALLOWED", reason: "" })),
    requireAllowed: () => {},
    requireObject: async () => {},
    readObjectRanges: async () => ({ USE: { all: true, objectIds: [], authorId: null } }),
  };
});
vi.mock("../../skills/view", () => ({
  readSkillView: async () => ({
    registry: {
      getSkills: () => [...state.domainSkills].map(name => ({
        skill: { namespace: { kind: "domain" as const, domainId }, name },
        source: { kind: "domain" as const, revision: 1 },
      })),
    },
  }),
}));
vi.mock("../../skills/skill-manager", () => ({
  skillManager: { countSkills: async () => state.domainSkills.size },
}));
vi.mock("../../product-panels/application-catalogue", () => ({
  applicationCatalogueClient: () => ({
    record: async (id: string) => {
      const app = state.applications.get(id);
      if (!app) {
        const { HttpError } = await import("../../../utils/errors");
        throw new HttpError(404, `Application ${id} not found`, "NOT_FOUND");
      }
      return {
        ...app,
        source: "domain",
        canMaintain: true,
        canEditEntries: true,
        canCopy: true,
        entryCount: app.panelUses.length,
        allowStandalone: true,
      };
    },
  }),
}));
vi.mock("../project-service", () => ({
  assertNoForeignResourceOwnership: () => {},
  deleteBuilderRecords: async () => {},
  authorizeBuilderProject: async (_owner: unknown, _creds: unknown, appId: string) => {
    const app = state.applications.get(appId)!;
    const ownedPanels = [...state.products.values()]
      .filter(record => record.kind === "PANEL" && record.id.startsWith(`${appId}-panel-`))
      .map(record => ({ id: record.id, revision: record.revision, input: record.definition as unknown as ProductPanelInput }));
    const ownedProjections = [...state.products.values()]
      .filter(record => record.kind === "PROJECTION" && record.id.startsWith(`${appId}-projection-`))
      .map(record => ({ id: record.id, revision: record.revision, input: record.definition as unknown as ProductProjectionInput }));
    const snapshot: LivePanelApplicationSnapshot = {
      kind: "panel",
      appId,
      application: {
        declaration: { names: app.names, descriptions: app.descriptions, icon: app.icon, groups: [] },
        entry: app.entry,
        initialOpenEntryIds: [],
        panelUses: app.panelUses as unknown as LivePanelApplicationSnapshot["application"]["panelUses"],
        ...(app.framePanelId && { framePanelId: app.framePanelId }),
        ...(app.delivery && { delivery: app.delivery as unknown as LivePanelApplicationSnapshot["application"]["delivery"] }),
      },
      panels: ownedPanels,
      projections: ownedProjections,
      assets: [],
    };
    return {
      published: true,
      metadata: { names: app.names },
      live: { applicationMeta: { canMaintain: true }, snapshot },
    };
  },
}));
vi.mock("../../../infrastructure/product-storage-client", () => ({
  getStoredProduct: async (domain: string, kind: "PANEL" | "PROJECTION" | "COMPONENT", id: string) =>
    state.products.get(productKey(domain, kind, id)),
  getStoredProducts: async (domain: string, kind: "PANEL" | "PROJECTION" | "COMPONENT", ids: readonly string[]) => {
    const found = new Map<string, StoredProductRecord>();
    for (const id of ids) {
      const record = state.products.get(productKey(domain, kind, id));
      if (record) found.set(id, record);
    }
    return found;
  },
  listStoredProducts: async (query: { domainId?: string; kind?: string }) => ({
    items: [...state.products.values()].filter(record =>
      (!query.domainId || record.domainId === query.domainId)
      && (!query.kind || record.kind === query.kind)),
  }),
  postStorage: async (_op: string, path: string, body: Record<string, unknown>) => {
    if (path === "/internal/product-storage/platform-component-packages/list") {
      return { releases: [] };
    }
    if (path === "/internal/product-storage/domain-component-packages/list") {
      return { releases: state.domainPackages };
    }
    if (path === "/internal/product-storage/component-packages/resolve") {
      return { packages: state.domainPackages };
    }
    if (path === "/internal/product-storage/market-installations/dependency-inventory") {
      return [...state.installations.values()];
    }
    if (path === "/internal/product-storage/market-installations/access") {
      return { domainId, canRead: true, canChange: true, installations: [...state.installations.values()] };
    }
    if (path === "/internal/product-storage/market-installations/list") {
      return { domainId, installations: [...state.installations.values()] };
    }
    const getMatch = /^\/internal\/product-storage\/market-installations\/([^/]+)\/get$/u.exec(path);
    if (getMatch) {
      return state.installations.get(getMatch[1]!)!;
    }
    const exportDepsMatch = /^\/internal\/platform\/applications\/([^/]+)\/market\/export-dependencies$/u.exec(path);
    if (exportDepsMatch) {
      const references = (body.references as Array<{ kind: string; id: string }> | undefined) ?? [];
      const wanted = new Set(references.map(ref => `${ref.kind.toUpperCase()}:${ref.id}`));
      return [...state.installations.values()].flatMap(installation => {
        const matched = installation.facts.products.filter(product => {
          if (product.ownership !== "installed") return false;
          const kind = product.kind.toUpperCase();
          if (kind === "PLATFORM_COMPONENT_PACKAGE" || kind === "DOMAIN_COMPONENT_PACKAGE" || kind === "COMPONENT_PACKAGE") {
            return wanted.has(`COMPONENT_PACKAGE:${product.id}`);
          }
          return wanted.has(`${kind}:${product.id}`);
        });
        if (!matched.length) return [];
        return [{
          instanceId: installation.instanceId,
          domainId: installation.domainId,
          facts: { ...installation.facts, inputs: {}, products: matched, grants: [] },
        }];
      });
    }
    const marketMatch = /^\/internal\/platform\/applications\/([^/]+)\/market\/(relocate|prepare|publish)$/u.exec(path);
    if (!marketMatch) throw new Error(`Unexpected postStorage path: ${path}`);
    const [, encodedAppId, action] = marketMatch;
    const appId = decodeURIComponent(encodedAppId!);

    if (action === "relocate") {
      const source = body.source as {
        entry: { path: string; renderer: "panels" };
        panelUses: Array<Record<string, unknown>>;
        framePanelId?: string;
        delivery?: { panels: string[]; projections: string[]; packages: string[]; agents: string[]; skills: unknown[] };
        ownedPanelIds: string[];
        ownedProjectionIds: string[];
      };
      const prior = [...state.installations.values()].find(record =>
        record.facts.products.some(p => p.kind === "APPLICATION" && p.id === appId && p.ownership === "installed"));
      const existingPanels = new Map(prior?.facts.products.filter(p => p.kind === "PANEL" && p.sourceId).map(p => [p.sourceId!, p.id]) ?? []);
      const existingProjections = new Map(prior?.facts.products.filter(p => p.kind === "PROJECTION" && p.sourceId).map(p => [p.sourceId!, p.id]) ?? []);
      const panelIdMap: Record<string, string> = {};
      let panelIndex = existingPanels.size;
      for (const sourceId of source.ownedPanelIds) {
        panelIdMap[sourceId] = existingPanels.get(sourceId) ?? `${appId}-panel-${++panelIndex}`;
      }
      const projectionIdMap: Record<string, string> = {};
      let projectionIndex = existingProjections.size;
      for (const sourceId of source.ownedProjectionIds) {
        projectionIdMap[sourceId] = existingProjections.get(sourceId) ?? `${appId}-projection-${++projectionIndex}`;
      }
      const root = `/applications/${appId}`;
      const pathMap: Record<string, string> = { [source.entry.path]: root };
      const pageKeyMap: Record<string, string> = {};
      const panelUses = source.panelUses.map(use => {
        const useId = String(use.id);
        const newPath = `${root}/${useId}`;
        const newPageKey = `${appId}:${useId}`;
        if (typeof use.path === "string") pathMap[use.path] = newPath;
        if (typeof use.pageKey === "string") pageKeyMap[use.pageKey] = newPageKey;
        return {
          ...use,
          path: newPath,
          pageKey: newPageKey,
          ...(typeof use.panelId === "string" && { panelId: panelIdMap[use.panelId] ?? use.panelId }),
        };
      });
      return {
        entry: { path: root, renderer: "panels" },
        panelUses,
        initialOpenEntryIds: [],
        ...(source.framePanelId && { framePanelId: panelIdMap[source.framePanelId] ?? source.framePanelId }),
        ...(source.delivery && {
          delivery: {
            ...source.delivery,
            panels: source.delivery.panels.map(id => panelIdMap[id] ?? id),
            projections: source.delivery.projections.map(id => projectionIdMap[id] ?? id),
          },
        }),
        panelIdMap,
        projectionIdMap,
        pathMap,
        pageKeyMap,
      };
    }

    if (action === "prepare") {
      const registration = body.registration as {
        framePanelId?: string;
        panelUses: Array<{ id: string; panelId?: string; inputs?: Record<string, unknown>; defaultAgent?: unknown; icon?: string; pageComposer?: string }>;
        delivery?: { panels?: string[]; projections?: string[] };
      };
      const uses = registration.panelUses
        .filter((use): use is typeof use & { panelId: string } => typeof use.panelId === "string")
        .map(({ id, panelId, inputs, defaultAgent, icon, pageComposer }) => ({
          id, panelId, ...(inputs && { inputs }), ...(defaultAgent ? { defaultAgent } : {}),
          ...(icon && { icon }), ...(pageComposer && { pageComposer }),
        }));
      state.validatedPanels.push({ applicationId: appId, uses: uses.map(({ id, panelId }) => ({ id, panelId })) });
      return {
        references: {
          applicationId: appId,
          domainId,
          ...(registration.framePanelId && { framePanelId: registration.framePanelId }),
          uses,
          delivery: {
            panels: registration.delivery?.panels ?? [],
            projections: registration.delivery?.projections ?? [],
          },
        },
      };
    }

    if (action === "publish") {
      const artifact = body.artifact as Omit<MarketInstallation, "scope" | "products" | "grants">;
      const registration = body.registration as {
        declaration: { names: Record<string, string>; descriptions: Record<string, string>; icon: string };
        entry: { path: string; renderer: "panels" };
        framePanelId?: string;
        delivery?: StoredApplication["delivery"];
        panelUses: Array<Record<string, unknown>>;
      };
      const definitions = body.definitions as Array<{
        sourceId: string;
        product: { id: string; kind: "PANEL" | "PROJECTION"; ownerId: string; name: string; status: "ACTIVE"; expectedRevision: number; definition: Record<string, unknown> };
      }>;
      const now = new Date().toISOString();
      // Mirror MarketApplicationService.java:128-130: products[0] is APPLICATION, followed by PANEL/PROJECTION with sourceId.
      const owned: MarketInstallation["products"] = [
        { kind: "APPLICATION", id: appId, version: artifact.version, ownership: "installed" },
      ];
      for (const { sourceId, product } of definitions) {
        const key = productKey(domainId, product.kind, product.id);
        const revision = (state.products.get(key)?.revision ?? 0) + 1;
        state.products.set(key, {
          domainId,
          kind: product.kind,
          id: product.id,
          ownerId: product.ownerId,
          name: product.name,
          status: product.status,
          revision,
          definition: product.definition,
          references: [],
          storageVersion: "v1",
          createdAt: now,
          updatedAt: now,
        });
        owned.push({
          kind: product.kind,
          id: product.id,
          version: String(revision),
          ownership: "installed",
          sourceId,
        });
      }
      state.applications.set(appId, {
        id: appId,
        names: registration.declaration.names,
        descriptions: registration.declaration.descriptions,
        icon: registration.declaration.icon,
        entry: registration.entry,
        framePanelId: registration.framePanelId,
        delivery: registration.delivery,
        panelUses: registration.panelUses,
      });
      const record: JavaInstallation = {
        instanceId: artifact.instanceId,
        domainId,
        facts: {
          id: artifact.id,
          title: artifact.title,
          version: artifact.version,
          platformRange: artifact.platformRange,
          checksum: artifact.checksum,
          sourceLevel: artifact.sourceLevel,
          acquisition: artifact.acquisition,
          inputs: artifact.inputs,
          products: owned,
          grants: [],
        },
      };
      state.installations.set(record.instanceId, record);
      return record;
    }

    throw new Error(`Unhandled market action: ${action}`);
  },
}));

function buildAppMarketPackage(options: {
  id: string;
  version?: string;
  title: string;
  appSlug: string;
  panels: Array<{ id: string; input: ProductPanelInput }>;
  projections?: Array<{ id: string; input: ProductProjectionInput }>;
  panelUses: Array<{ id: string; pageKey: string; path: string; panelId: string; names: Record<string, string> }>;
  provides: string[];
  inputs?: unknown[];
}): MarketPackage {
  const files = serializeApplicationSource({
    kind: "panel",
    appId: `app-${options.appSlug}`,
    assets: [],
    application: {
      declaration: { names: { en: options.title }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: `/${options.appSlug}`, renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: options.panelUses,
    },
    panels: options.panels.map(panel => ({ ...panel, revision: 1 })),
    projections: (options.projections ?? []).map(projection => ({ ...projection, revision: 1 })),
  });
  const payloadZip = createApplicationPackage(options.title, files, sdk);
  const payload = new Map(new AdmZip(payloadZip).getEntries().map(entry => [entry.entryName, entry.getData()]));
  const bytes = createMarketPackage(payload, {
    id: options.id,
    kind: "application",
    version: options.version ?? "1.0.0",
    platformRange: "^5.0.0",
    title: options.title,
    description: `${options.title} description`,
    provides: options.provides,
    inputs: options.inputs ?? [],
    maintainer,
  }, "public");
  return readMarketPackage(bytes);
}

function makeBasePackage(version = "1.0.0") {
  return buildAppMarketPackage({
    id: "example:application:market-acceptance-base",
    version,
    title: "Market Acceptance Base",
    appSlug: "market-acceptance-base",
    panels: [{
      id: "base-panel",
      input: {
        name: "Base Panel",
        description: "",
        visibility: "domain",
        manifest: {
          components: {},
          state: {},
          members: {
            banner: { target: { projectionId: "base-banner" } },
          },
        },
        content: { html: '<Projection slot="banner" />' },
      },
    }],
    projections: [{
      id: "base-banner",
      input: {
        name: "Base Banner",
        description: "",
        visibility: "domain",
        componentId: "@ontomato/sdk:InfoBanner",
        inputs: {},
        outputs: {},
        data: {},
        config: { tone: "info", textKey: "notice" },
      },
    }],
    panelUses: [{
      id: "base-entry",
      pageKey: "base-entry",
      path: "/market-acceptance-base/main",
      panelId: "base-panel",
      names: { en: "Base" },
    }],
    provides: ["base-panel", "base-banner"],
  });
}

function makeSamplePackage(options: {
  version?: string;
  usedPanelMember?: string;
  usedProjectionMember?: string;
  declaredUses?: string[];
  includeOwnPanel?: boolean;
} = {}) {
  const panelMember = options.usedPanelMember ?? "base-panel";
  const includeOwnPanel = options.includeOwnPanel ?? false;
  const projectionMember = options.usedProjectionMember;
  const usePoints = ["application.json#/panelUses/0/panelId"];
  const panels: Array<{ id: string; input: ProductPanelInput }> = [];
  const panelUses = [{
    id: "shared-entry",
    pageKey: "shared-entry",
    path: "/market-acceptance-sample/shared",
    panelId: panelMember,
    names: { en: "Shared Panel" },
  }];
  if (includeOwnPanel) {
    panels.push({
      id: "sample-host",
      input: {
        name: "Sample Host",
        description: "",
        visibility: "domain",
        manifest: {
          components: {},
          state: {},
          members: projectionMember ? { embedded: { target: { projectionId: projectionMember } } } : {},
        },
        content: { html: projectionMember ? '<Projection slot="embedded" />' : "<p>Sample</p>" },
      },
    });
    panelUses.push({
      id: "host-entry",
      pageKey: "host-entry",
      path: "/market-acceptance-sample/host",
      panelId: "sample-host",
      names: { en: "Sample Host" },
    });
    if (projectionMember) {
      usePoints.push("panels/sample-host/panel.json#/manifest/members/embedded/target/projectionId");
    }
  }
  const uses = options.declaredUses ?? [panelMember, ...(projectionMember ? [projectionMember] : [])];
  return buildAppMarketPackage({
    id: "example:application:market-acceptance-sample",
    version: options.version ?? "1.0.0",
    title: "Market Acceptance Sample",
    appSlug: "market-acceptance-sample",
    panels,
    panelUses,
    provides: panels.map(panel => panel.id),
    inputs: [{
      key: "base-app",
      title: "Base Application",
      type: "package",
      id: "example:application:market-acceptance-base",
      versionRange: "^1.0.0",
      scopes: ["domain"],
      uses,
      required: true,
      usePoints,
    }],
  });
}

function makeInstaller() {
  return new MarketInstaller(
    new Map([["application", applicationMarketOwner]]),
    javaMarketInstallations,
    () => "5.1.0-dev",
  );
}

beforeEach(() => {
  state.products.clear();
  state.applications.clear();
  state.installations.clear();
  state.validatedPanels.length = 0;
});

describe("application-depends-on-application market binding", () => {
  it("installs base and sample in the same batch, rewrites usePoints to base's relocated panel and projection IDs, and passes validateApplicationPanelReferences", async () => {
    const base = makeBasePackage();
    const sample = makeSamplePackage({ includeOwnPanel: true, usedProjectionMember: "base-banner" });
    const installer = makeInstaller();

    const result = await installer.apply(
      actor,
      { operation: "install", artifact: { id: sample.manifest.id, version: sample.manifest.version } },
      [sample, base],
      "file",
    );

    expect(result.completed.map(item => item.installation.id)).toEqual([
      "example:application:market-acceptance-base",
      "example:application:market-acceptance-sample",
    ]);
    const baseInstall = result.completed[0]!.installation;
    const sampleInstall = result.completed[1]!.installation;
    const baseAppId = installedApplicationId(baseInstall.products)!;
    const baseRelocatedPanelId = baseInstall.products.find(p => p.kind === "PANEL" && p.sourceId === "base-panel")!.id;
    const baseRelocatedProjectionId = baseInstall.products.find(p => p.kind === "PROJECTION" && p.sourceId === "base-banner")!.id;
    const sampleAppId = installedApplicationId(sampleInstall.products)!;
    const sampleHostPanelId = sampleInstall.products.find(p => p.kind === "PANEL" && p.sourceId === "sample-host")!.id;

    // Base products[0] is the application ID, while sample's use points must target base's relocated panel/projection IDs.
    expect(baseInstall.products[0]).toMatchObject({ kind: "APPLICATION", id: baseAppId });
    expect(baseRelocatedPanelId).toBe(`${baseAppId}-panel-1`);
    expect(baseRelocatedProjectionId).toBe(`${baseAppId}-projection-1`);

    const installedSampleApp = state.applications.get(sampleAppId)!;
    expect(installedSampleApp.panelUses[0]).toMatchObject({ id: "shared-entry", panelId: baseRelocatedPanelId });
    expect(installedSampleApp.panelUses[1]).toMatchObject({ id: "host-entry", panelId: sampleHostPanelId });
    const sampleHostRecord = state.products.get(productKey(domainId, "PANEL", sampleHostPanelId))!;
    expect((sampleHostRecord.definition as unknown as ProductPanelInput).manifest.members.embedded?.target)
      .toEqual({ projectionId: baseRelocatedProjectionId });

    // Real validateApplicationPanelReferences ran on sample with the relocated base panel ID.
    expect(state.validatedPanels).toContainEqual({
      applicationId: sampleAppId,
      uses: [
        { id: "shared-entry", panelId: baseRelocatedPanelId },
        { id: "host-entry", panelId: sampleHostPanelId },
      ],
    });
  });

  it("reuses an already-installed base application, checks its member provides in preflight, binds sample to the relocated panel ID, and supports upgrading sample", async () => {
    const base = makeBasePackage();
    const sample = makeSamplePackage();
    const installer = makeInstaller();

    // Step 1: install base first.
    const baseResult = await installer.apply(
      actor,
      { operation: "install", artifact: { id: base.manifest.id, version: base.manifest.version } },
      [base],
      "file",
    );
    const baseInstall = baseResult.completed[0]!.installation;
    const baseRelocatedPanelId = baseInstall.products.find(p => p.kind === "PANEL" && p.sourceId === "base-panel")!.id;

    // Step 2: preflight sample alone — base should be auto-selected from already-installed inventory.
    const plan = await installer.preflight(
      actor,
      { operation: "install", artifact: { id: sample.manifest.id, version: sample.manifest.version } },
      [sample],
    );
    expect(plan).toHaveLength(1);
    expect(plan[0]!.issues).toEqual([]);
    expect(plan[0]!.inputs[0]).toMatchObject({
      key: "base-app",
      selected: { id: base.manifest.id, scope: actor.scope, installationId: baseInstall.instanceId },
    });

    // Step 3: apply sample alone — binds to base's relocated panel ID and passes validateApplicationPanelReferences.
    const sampleResult = await installer.apply(
      actor,
      { operation: "install", artifact: { id: sample.manifest.id, version: sample.manifest.version } },
      [sample],
      "file",
    );
    expect(sampleResult.completed).toHaveLength(1);
    const sampleInstall = sampleResult.completed[0]!.installation;
    const sampleAppId = installedApplicationId(sampleInstall.products)!;
    expect(state.applications.get(sampleAppId)!.panelUses[0]).toMatchObject({
      id: "shared-entry",
      panelId: baseRelocatedPanelId,
    });
    expect(state.validatedPanels).toContainEqual({
      applicationId: sampleAppId,
      uses: [{ id: "shared-entry", panelId: baseRelocatedPanelId }],
    });

    // Step 4: upgrade sample to v1.1.0 — previous binding matches the installed base candidate cleanly.
    const sampleV2 = makeSamplePackage({ version: "1.1.0" });
    const upgradeResult = await installer.apply(
      actor,
      {
        operation: "upgrade",
        instanceId: sampleInstall.instanceId,
        artifact: { id: sampleV2.manifest.id, version: sampleV2.manifest.version },
      },
      [sampleV2],
      "file",
    );
    expect(upgradeResult.completed[0]!.installation.version).toBe("1.1.0");
    expect(state.applications.get(sampleAppId)!.panelUses[0]).toMatchObject({
      id: "shared-entry",
      panelId: baseRelocatedPanelId,
    });
  });

  it("rejects sample when base does not provide the required member (same-batch, already-installed, and bind-time)", async () => {
    const base = makeBasePackage();
    const missingMemberSample = makeSamplePackage({ usedPanelMember: "missing-panel" });
    const installer = makeInstaller();

    // 1. Same-batch install: base.manifest.provides does not contain "missing-panel".
    await expect(installer.apply(
      actor,
      { operation: "install", artifact: { id: missingMemberSample.manifest.id, version: missingMemberSample.manifest.version } },
      [missingMemberSample, base],
      "file",
    )).rejects.toMatchObject({
      status: 409,
      code: "MARKET_DEPENDENCY_CONFLICT",
      details: {
        id: base.manifest.id,
        constraints: [expect.objectContaining({ uses: ["missing-panel"] })],
      },
    });

    // 2. Already-installed base: preflight exposes base's sourceId members, marks candidate unavailable, and rejects install.
    await installer.apply(
      actor,
      { operation: "install", artifact: { id: base.manifest.id, version: base.manifest.version } },
      [base],
      "file",
    );
    await expect(installer.preflight(
      actor,
      { operation: "install", artifact: { id: missingMemberSample.manifest.id, version: missingMemberSample.manifest.version } },
      [missingMemberSample],
    )).rejects.toMatchObject({
      status: 409,
      code: "MARKET_DEPENDENCY_CONFLICT",
    });

    // Explicitly choosing the installed base that lacks the member is also refused in preflight.
    const installedBase = [...state.installations.values()][0]!;
    const explicitPlan = await installer.preflight(
      actor,
      {
        operation: "install",
        artifact: { id: missingMemberSample.manifest.id, version: missingMemberSample.manifest.version },
        choices: {
          [missingMemberSample.manifest.id]: {
            inputs: {
              "base-app": { id: base.manifest.id, scope: actor.scope, installationId: installedBase.instanceId },
            },
          },
        },
      },
      [missingMemberSample],
    );
    expect(explicitPlan[0]!.inputs[0]!.candidates[0]!.unavailable).toBeTruthy();
    expect(explicitPlan[0]!.issues).toContainEqual(expect.objectContaining({ code: "MARKET_INPUT_UNAVAILABLE" }));

    // 3. Direct bind-time check: if the dependency installation record lacks the member (or has wrong kind), binding fails immediately.
    const { inspectApplicationPayload } = await import("../application-package");
    const inspected = inspectApplicationPayload(missingMemberSample.files, sdk);
    expect(() => bindApplicationInputs(
      inspected,
      missingMemberSample.manifest.inputs,
      { "base-app": { id: base.manifest.id, scope: actor.scope, installationId: installedBase.instanceId } },
      new Map([["base-app", { ...installedBase.facts, instanceId: installedBase.instanceId, scope: actor.scope }]]),
    )).toThrowError(/does not provide panel member missing-panel/u);

    // Wrong kind: base provides "base-banner" as PROJECTION, sample tries to use it as PANEL.
    const wrongKindSample = makeSamplePackage({ usedPanelMember: "base-banner" });
    const wrongKindInspected = inspectApplicationPayload(wrongKindSample.files, sdk);
    expect(() => bindApplicationInputs(
      wrongKindInspected,
      wrongKindSample.manifest.inputs,
      { "base-app": { id: base.manifest.id, scope: actor.scope, installationId: installedBase.instanceId } },
      new Map([["base-app", { ...installedBase.facts, instanceId: installedBase.instanceId, scope: actor.scope }]]),
    )).toThrowError(/does not provide panel member base-banner/u);
  });

  it("round-trips export from an author domain into a fresh target domain with new relocated IDs", async () => {
    const base = makeBasePackage();
    const initialSample = makeSamplePackage({ includeOwnPanel: true, usedProjectionMember: "base-banner" });
    const installer = makeInstaller();

    // Install base + sample in the author domain.
    const authorInstall = await installer.apply(
      actor,
      { operation: "install", artifact: { id: initialSample.manifest.id, version: initialSample.manifest.version } },
      [initialSample, base],
      "file",
    );
    const authorBasePanelId = authorInstall.completed[0]!.installation.products.find(p => p.sourceId === "base-panel")!.id;
    const authorSampleAppId = installedApplicationId(authorInstall.completed[1]!.installation.products)!;

    // Export sample from the author domain: relocated author IDs are mapped back to source member IDs.
    const exportedBytes = await exportMarketApplication(
      { userId, domainId },
      credentials,
      authorSampleAppId,
      {
        id: "example:application:exported-sample",
        version: "2.0.0",
        platformRange: "^5.0.0",
        title: "Exported Sample",
        description: "Re-exported dependent application",
        sourceLevel: "public",
        maintainer,
      },
    );
    const exportedSample = readMarketPackage(exportedBytes);
    expect(exportedSample.manifest.inputs).toEqual([expect.objectContaining({
      type: "package",
      id: "example:application:market-acceptance-base",
      uses: ["base-banner", "base-panel"],
    })]);
    expect(Buffer.from(exportedSample.files.get("application.json")!).toString("utf8")).not.toContain(authorBasePanelId);

    // Wipe state to simulate a fresh target domain and install base + exportedSample together.
    state.products.clear();
    state.applications.clear();
    state.installations.clear();
    state.domainPackages.length = 0;
    state.domainSkills.clear();
    state.validatedPanels.length = 0;

    const targetInstall = await installer.apply(
      actor,
      { operation: "install", artifact: { id: exportedSample.manifest.id, version: exportedSample.manifest.version } },
      [exportedSample, base],
      "file",
    );
    const targetBasePanelId = targetInstall.completed[0]!.installation.products.find(p => p.sourceId === "base-panel")!.id;
    const targetSampleAppId = installedApplicationId(targetInstall.completed[1]!.installation.products)!;
    expect(targetBasePanelId).not.toBe(authorBasePanelId);
    expect(state.applications.get(targetSampleAppId)!.panelUses[0]).toMatchObject({
      id: "shared-entry",
      panelId: targetBasePanelId,
    });
  });

  it("co-installs an application with a component-package and skill and automatically reuses both bindings on upgrade (P1-3)", async () => {
    const compOwner: MarketOwner = {
      recording: "transactional",
      dependencyTarget: componentPackageDependencyTarget,
      preflight: async () => ({ candidates: new Map(), issues: [], impacts: [] }),
      installOrReplace: async command => {
        const products: MarketInstallation["products"] = [
          { kind: "DOMAIN_COMPONENT_PACKAGE", id: "domain-package:@example/charts", version: command.installation.version, ownership: "installed", sourceId: "@example/charts" },
          { kind: "COMPONENT", id: "domain-package:@example/charts:Chart", version: command.installation.version, ownership: "installed", sourceId: "@example/charts:Chart" },
        ];
        const now = new Date().toISOString();
        state.products.set(productKey(domainId, "COMPONENT", "domain-package:@example/charts:Chart"), {
          domainId,
          kind: "COMPONENT",
          id: "domain-package:@example/charts:Chart",
          ownerId: userId,
          name: "Chart",
          status: "ACTIVE",
          revision: 1,
          definition: {},
          references: [],
          storageVersion: "v1",
          createdAt: now,
          updatedAt: now,
        });
        state.domainPackages.splice(0, state.domainPackages.length, {
          name: "@example/charts",
          version: command.installation.version,
          digest: "d".repeat(64),
          author: "Example",
          entries: { "@example/charts": "entry.js" },
          components: [{
            componentId: "@example/charts:Chart",
            module: "@example/charts",
            exportName: "Chart",
            role: "presentation",
            meaning: "Chart",
            data: {},
            inputs: {},
            ports: { props: [], events: [], slots: [] },
          }],
        });
        const record: JavaInstallation = {
          instanceId: command.installation.instanceId,
          domainId,
          facts: {
            id: command.installation.id,
            title: command.installation.title,
            version: command.installation.version,
            platformRange: command.installation.platformRange,
            checksum: command.installation.checksum,
            sourceLevel: command.installation.sourceLevel,
            acquisition: command.installation.acquisition,
            inputs: command.installation.inputs,
            products,
            grants: [],
          },
        };
        state.installations.set(record.instanceId, record);
        return { products, grants: [], restartRequired: false };
      },
      preflightUninstall: async () => ({ issues: [], impacts: [] }),
      uninstall: async () => ({ restartRequired: false }),
    };

    const skillOwner: MarketOwner = {
      recording: "transactional",
      dependencyTarget: skillDependencyTarget,
      preflight: async () => ({ candidates: new Map(), issues: [], impacts: [] }),
      installOrReplace: async command => {
        const products: MarketInstallation["products"] = [
          { kind: "SKILL", id: "audit-skill", version: "1", ownership: "installed", sourceId: "audit-skill" },
        ];
        state.domainSkills.add("audit-skill");
        const record: JavaInstallation = {
          instanceId: command.installation.instanceId,
          domainId,
          facts: {
            id: command.installation.id,
            title: command.installation.title,
            version: command.installation.version,
            platformRange: command.installation.platformRange,
            checksum: command.installation.checksum,
            sourceLevel: command.installation.sourceLevel,
            acquisition: command.installation.acquisition,
            inputs: command.installation.inputs,
            products,
            grants: [],
          },
        };
        state.installations.set(record.instanceId, record);
        return { products, grants: [], restartRequired: false };
      },
      preflightUninstall: async () => ({ issues: [], impacts: [] }),
      uninstall: async () => ({ restartRequired: false }),
    };

    const compPack = readMarketPackage(createMarketPackage(
      new Map([["package.json", Buffer.from('{"name":"@example/charts"}')]]),
      {
        id: "example:component-package:charts",
        kind: "component-package",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "Charts",
        description: "Charts package",
        provides: ["@example/charts:Chart"],
        inputs: [],
        maintainer,
      },
      "public",
    ));
    const skillPack = readMarketPackage(createMarketPackage(
      new Map([["SKILL.md", Buffer.from("---\nname: audit-skill\ndescription: Audit\n---\nBody\n")]]),
      {
        id: "example:skill:audit-skill",
        kind: "skill",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "Audit Skill",
        description: "Audit skill",
        provides: ["audit-skill"],
        inputs: [],
        maintainer,
      },
      "public",
    ));

    function makeConsumerApp(version: string, titleText: string): MarketPackage {
      const files = serializeApplicationSource({
        kind: "panel",
        appId: "app-charts-skill",
        assets: [],
        application: {
          declaration: { names: { en: titleText }, descriptions: {}, icon: "app-window", groups: [] },
          entry: { path: "/charts-skill", renderer: "panels" },
          initialOpenEntryIds: [],
          delivery: {
            panels: [],
            projections: [],
            packages: ["@example/charts"],
            agents: [],
            skills: [{ namespace: { kind: "domain", domainId }, name: "audit-skill" }],
          },
          panelUses: [{ id: "main", pageKey: "main", path: "/charts-skill/main", panelId: "home", names: { en: "Main" } }],
        },
        panels: [{
          id: "home",
          revision: 1,
          input: {
            name: titleText,
            description: "",
            visibility: "domain",
            manifest: { components: {}, state: {}, members: { chart: { target: { projectionId: "chart-view" } } } },
            content: { html: '<Projection slot="chart" />' },
          },
        }],
        projections: [{
          id: "chart-view",
          revision: 1,
          input: {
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
      });
      const zip = new AdmZip(createApplicationPackage(titleText, files, sdk));
      const payload = new Map<string, Uint8Array>(zip.getEntries().map(entry => [entry.entryName, entry.getData()]));
      return readMarketPackage(createMarketPackage(payload, {
        id: "example:application:charts-skill-consumer",
        kind: "application",
        version,
        platformRange: "^5.0.0",
        title: titleText,
        description: "Uses charts and audit skill",
        provides: ["home", "chart-view"],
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
            usePoints: ["application.json#/delivery/packages/0", "projections/chart-view.json#/componentId"],
          },
          {
            key: "audit-skill",
            title: "Audit Skill",
            type: "package",
            id: "example:skill:audit-skill",
            versionRange: "^1.0.0",
            scopes: ["domain"],
            uses: ["audit-skill"],
            required: true,
            usePoints: ["application.json#/delivery/skills/0/name"],
          },
        ],
        maintainer,
      }, "public"));
    }

    const installer = new MarketInstaller(
      new Map<MarketPackage["manifest"]["kind"], MarketOwner>([
        ["application", applicationMarketOwner],
        ["component-package", compOwner],
        ["skill", skillOwner],
      ]),
      javaMarketInstallations,
      () => "5.1.0",
    );

    // 1. Fresh co-install of application v1.0.0 together with planned component-package and skill.
    const appV1 = makeConsumerApp("1.0.0", "Consumer v1");
    const installed = await installer.apply(
      actor,
      { operation: "install", artifact: { id: appV1.manifest.id, version: "1.0.0" } },
      [appV1, compPack, skillPack],
      "file",
    );
    expect(installed.completed).toHaveLength(3);
    const compInstall = installed.completed.find(r => r.installation.id === compPack.manifest.id)!.installation;
    const skillInstall = installed.completed.find(r => r.installation.id === skillPack.manifest.id)!.installation;
    const appInstall = installed.completed.find(r => r.installation.id === appV1.manifest.id)!.installation;

    // Persisted bindings use the exact native target shape generated by each dependency owner.
    expect(appInstall.inputs["charts-pkg"]).toMatchObject({
      id: "domain-package:@example/charts",
      scope: actor.scope,
      installationId: compInstall.instanceId,
    });
    expect(appInstall.inputs["audit-skill"]).toMatchObject({
      id: "audit-skill",
      scope: actor.scope,
      installationId: skillInstall.instanceId,
    });

    // 2. Upgrade to v1.1.0 with NO explicit choices: both bindings are reused automatically with zero issues.
    const appV2 = makeConsumerApp("1.1.0", "Consumer v2");
    const upgradePlan = await installer.preflight(
      actor,
      { operation: "upgrade", instanceId: appInstall.instanceId, artifact: { id: appV2.manifest.id, version: "1.1.0" } },
      [appV2],
    );
    expect(upgradePlan[0]!.issues).toEqual([]);
    expect(upgradePlan[0]!.inputs.find(i => i.key === "charts-pkg")?.selected).toEqual({
      id: "domain-package:@example/charts",
      scope: actor.scope,
      installationId: compInstall.instanceId,
    });
    expect(upgradePlan[0]!.inputs.find(i => i.key === "audit-skill")?.selected).toEqual({
      id: "audit-skill",
      scope: actor.scope,
      installationId: skillInstall.instanceId,
    });
    const upgraded = await installer.apply(
      actor,
      { operation: "upgrade", instanceId: appInstall.instanceId, artifact: { id: appV2.manifest.id, version: "1.1.0" } },
      [appV2],
      "file",
    );
    expect(upgraded.completed[0]!.installation.version).toBe("1.1.0");

    // 3. Legacy persisted records that saved market package IDs still match by (installationId, scope) on upgrade.
    const storedAppRecord = state.installations.get(appInstall.instanceId)!;
    storedAppRecord.facts = {
      ...storedAppRecord.facts,
      inputs: {
        ...storedAppRecord.facts.inputs,
        "charts-pkg": { ...storedAppRecord.facts.inputs["charts-pkg"]!, id: compPack.manifest.id },
        "audit-skill": { ...storedAppRecord.facts.inputs["audit-skill"]!, id: skillPack.manifest.id },
      },
    };
    const appV3 = makeConsumerApp("1.2.0", "Consumer v3");
    const legacyUpgradePlan = await installer.preflight(
      actor,
      { operation: "upgrade", instanceId: appInstall.instanceId, artifact: { id: appV3.manifest.id, version: "1.2.0" } },
      [appV3],
    );
    expect(legacyUpgradePlan[0]!.issues).toEqual([]);
  });
});
