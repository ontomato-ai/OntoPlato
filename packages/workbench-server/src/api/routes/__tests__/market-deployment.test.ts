import AdmZip from "adm-zip";
import express from "express";
import { mkdtemp, rm } from "node:fs/promises";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MarketInstallation } from "@ontomato/contracts/market";
import { createComponentPackagesRouter } from "../component-packages";
import { createDeploymentMarketRouter } from "../market-deployment";
import { overrideContentPaths } from "../../../content/layout";
import { HttpError } from "../../../utils/errors";
import { createApplicationPackage } from "../../../services/app-builder/application-package";
import { serializeApplicationSource } from "../../../services/app-builder/source-codec";
import { inspectComponentPackage } from "../../../services/component-packages/release";
import { createMarketPackage, projectMarketIndexEntry, readMarketPackage, type MarketIndex } from "../../../services/market/manifest";
import { adoptMarketAsset, listAdoptableAssets, preflightMarketAdopt } from "../../../services/market/adopt";
import type { MarketSourceFetchDeps } from "../../../services/market/sources";

const mocks = vi.hoisted(() => ({
  postStorage: vi.fn(),
  getStoredProducts: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  assertManagement: vi.fn(),
  readSkillView: vi.fn(),
  appQuery: vi.fn(),
  appRecord: vi.fn(),
  checkUpgrade: vi.fn(),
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
vi.mock("../../../services/application-assets/store", () => ({
  applicationAssetsStore: { listAll: async () => [] },
}));
vi.mock("../../../services/app-builder/project-store", () => ({
  appBuilderProjectStore: {
    findResourceOwners: async () => new Map(),
    claimUnclaimedResources: async () => ({ panels: new Map(), projections: new Map() }),
  },
}));
vi.mock("../../../services/app-builder/project-service", () => ({
  assertNoForeignResourceOwnership: () => {},
}));
vi.mock("../../../identity/management", () => ({
  assertManagement: mocks.assertManagement,
}));
vi.mock("../../../content/build-info", () => ({
  readBuildInfo: () => ({ version: "5.1.0-dev.1", sources: [] }),
}));
vi.mock("../../../services/app-builder/sdk", () => ({
  readCurrentAppSdkRelease: async () => ({
    manifest: { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1, entries: { "@ontomato/sdk": "sdk.js" } },
  }),
}));
vi.mock("../../../services/component-packages/upgrade", () => ({
  checkComponentPackageUpgrade: (...args: unknown[]) => mocks.checkUpgrade(...args),
}));
vi.mock("../../../services/skills/view", () => ({
  readSkillView: mocks.readSkillView,
}));
vi.mock("../../../services/product-panels/application-catalogue", () => ({
  applicationCatalogueClient: () => ({
    query: mocks.appQuery,
    record: mocks.appRecord,
  }),
}));

const maintainer = { name: "Example", contact: "https://example.com" };
const emptyUsedBy = {
  applications: [], frames: [], panels: [], projections: [], objectDetails: [], components: [], agents: [],
  hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
};

async function buildComponentMarketZip(version = "1.0.0", name = "@example/charts", componentName = "Chart") {
  const rawFiles = [
    {
      path: "package.json",
      bytes: Buffer.from(JSON.stringify({
        name,
        version,
        author: "Example",
        ontomato: { components: "components.json", entries: { [name]: "entry.js" } },
      }, null, 2)),
    },
    {
      path: "components.json",
      bytes: Buffer.from(JSON.stringify([{
        componentId: `${name}:${componentName}`,
        module: name,
        exportName: componentName,
        role: "presentation",
        meaning: "Chart",
        data: {},
        inputs: {},
        ports: { props: [], events: [], slots: [] },
      }], null, 2)),
    },
    { path: "entry.js", bytes: Buffer.from(`export const ${componentName} = () => "${version}";\n`) },
  ] as const;
  const inspected = await inspectComponentPackage({
    mode: "inspect",
    files: [rawFiles[0], rawFiles[1], rawFiles[2]],
  });
  const fileMap = new Map<string, Uint8Array>(rawFiles.map(file => [file.path, file.bytes]));
  const bytes = createMarketPackage(fileMap, {
    id: "example:component-package:charts",
    kind: "component-package",
    version,
    platformRange: "^5.0.0",
    title: "Charts Package",
    description: "Reusable charts",
    provides: [`${name}:${componentName}`],
    inputs: [],
    maintainer,
  }, "public");
  return { bytes, release: inspected.release, pack: readMarketPackage(bytes) };
}

function buildPlainComponentZip(version = "1.0.0", name = "@example/plain") {
  const zip = new AdmZip();
  zip.addFile("package.json", Buffer.from(JSON.stringify({
    name,
    version,
    author: "Example",
    ontomato: { components: "components.json", entries: { [name]: "entry.js" } },
  }, null, 2)));
  zip.addFile("components.json", Buffer.from(JSON.stringify([{
    componentId: `${name}:Box`,
    module: name,
    exportName: "Box",
    role: "presentation",
    meaning: "Box",
    data: {},
    inputs: {},
    ports: { props: [], events: [], slots: [] },
  }], null, 2)));
  zip.addFile("entry.js", Buffer.from("export const Box = {};\n"));
  return zip.toBuffer();
}

function buildSkillMarketZip(skillName = "audit-check", body = "Verify audit log.") {
  const md = `---\nname: ${skillName}\ndescription: Audits logs\n---\n\n# Audit Check\n\n${body}\n`;
  const files = new Map<string, Uint8Array>([["SKILL.md", Buffer.from(md)]]);
  const bytes = createMarketPackage(files, {
    id: `example:skill:${skillName}`,
    kind: "skill",
    version: "1.0.0",
    platformRange: "^5.0.0",
    title: "Audit Check",
    description: "Audits logs",
    provides: [skillName],
    inputs: [],
    maintainer,
  }, "public");
  return { bytes, md, base64: Buffer.from(md).toString("base64") };
}

function buildIdentityPluginMarketZip() {
  const bytes = createMarketPackage(
    new Map([["plugin.txt", Buffer.from("plugin")]]),
    {
      id: "example:identity-plugin:sso",
      kind: "identity-plugin",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Enterprise SSO",
      description: "Deployment identity plugin",
      provides: ["sso"],
      inputs: [],
      maintainer,
    },
    "public",
  );
  return { bytes, pack: readMarketPackage(bytes) };
}

function buildApplicationMarketZip() {
  const sdk = { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 };
  const appFiles = serializeApplicationSource({
    kind: "panel",
    appId: "app-live",
    assets: [],
    application: {
      declaration: { names: { en: "Live App" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/live", renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses: [{ id: "main", pageKey: "main", path: "/live/main", panelId: "home", names: { en: "Main" } }],
    },
    panels: [{
      id: "home",
      revision: 1,
      input: {
        name: "Home",
        description: "",
        visibility: "domain",
        manifest: { components: {}, state: {}, members: { banner: { target: { projectionId: "intro" } } } },
        content: { html: '<Projection slot="banner" />' },
      },
    }],
    projections: [{
      id: "intro",
      revision: 1,
      input: {
        name: "Intro",
        description: "",
        visibility: "domain",
        componentId: "@ontomato/sdk:InfoBanner",
        data: {},
        inputs: {},
        outputs: {},
        config: { tone: "info", text: "Hello" },
      },
    }],
  });
  const zip = new AdmZip(createApplicationPackage("Live App", appFiles, sdk));
  const payload = new Map(zip.getEntries().filter(e => !e.isDirectory).map(e => [e.entryName, e.getData()]));
  const bytes = createMarketPackage(payload, {
    id: "example:application:live-app",
    kind: "application",
    version: "1.0.0",
    platformRange: "^5.0.0",
    title: "Live App",
    description: "Existing live app",
    provides: ["home", "intro"],
    inputs: [],
    maintainer,
  }, "public");
  return bytes;
}

describe("in-place adoption and deployment market HTTP API", () => {
  let tempDir: string;
  let server: Server | undefined;
  let deploymentInstallations: Array<{ instanceId: string; domainId: null; facts: Omit<MarketInstallation, "instanceId" | "scope"> }>;
  let domainInstallations: Array<{ instanceId: string; domainId: string; facts: Omit<MarketInstallation, "instanceId" | "scope"> }>;
  let platformReleases: Map<string, Record<string, unknown>>;
  let domainReleases: Map<string, Record<string, unknown>>;
  let liveSkillContent: string;

  beforeEach(async () => {
    vi.clearAllMocks();
    tempDir = await mkdtemp(path.join(os.tmpdir(), "market-deploy-test-"));
    overrideContentPaths({ runtimeRoot: tempDir });
    deploymentInstallations = [];
    domainInstallations = [];
    platformReleases = new Map();
    domainReleases = new Map();
    liveSkillContent = "";
    mocks.assertManagement.mockResolvedValue(undefined);
    mocks.checkUpgrade.mockResolvedValue([]);
    mocks.readStoredProductUsedBy.mockResolvedValue(emptyUsedBy);
    mocks.appQuery.mockResolvedValue({ rows: [], total: 0 });
    mocks.getStoredProducts.mockResolvedValue(new Map());
    mocks.readSkillView.mockImplementation(async () => ({
      registry: {
        getSkills: () => liveSkillContent
          ? [{
              skill: { namespace: { kind: "domain", domainId: "domain-a" }, name: "audit-check" },
              displayTitle: "Audit Check",
              source: { kind: "domain", revision: 3 },
              provide: async () => ({ files: [{ path: "SKILL.md", content: liveSkillContent }] }),
            }]
          : [],
        getSkillById: (id: string) => id === "audit-check" && liveSkillContent
          ? {
              skill: { namespace: { kind: "domain", domainId: "domain-a" }, name: "audit-check" },
              displayTitle: "Audit Check",
              source: { kind: "domain", revision: 3 },
              provide: async () => ({ files: [{ path: "SKILL.md", content: liveSkillContent }] }),
            }
          : undefined,
      },
    }));

    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string, body: unknown, creds?: { token?: string }) => {
      const isDomain = creds?.token === "domain-token";
      if (endpoint === "/internal/product-storage/market-installations/access") {
        return isDomain
          ? { domainId: "domain-a", canRead: true, canChange: true, installations: domainInstallations }
          : { domainId: null, canRead: true, canChange: true, installations: deploymentInstallations };
      }
      if (endpoint === "/internal/product-storage/market-installations/list") {
        return isDomain
          ? { domainId: "domain-a", installations: domainInstallations }
          : { domainId: null, installations: deploymentInstallations };
      }
      const getMatch = /^\/internal\/product-storage\/market-installations\/([^/]+)\/get$/u.exec(endpoint);
      if (getMatch) {
        const pool = isDomain ? domainInstallations : deploymentInstallations;
        const found = pool.find(item => item.instanceId === getMatch[1]);
        if (!found) throw new HttpError(404, "Not found", "MARKET_INSTANCE_NOT_FOUND");
        return found;
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/list") {
        return { releases: [...platformReleases.values()] };
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/get") {
        const req = body as { name: string };
        return { release: platformReleases.get(req.name) ?? null };
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/save") {
        const req = body as { release: Record<string, unknown> };
        platformReleases.set(String(req.release.name), req.release);
        return { release: req.release };
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/market/save") {
        const req = body as { release: Record<string, unknown>; artifact: Record<string, unknown> };
        const name = String(req.release.name);
        const version = String(req.release.version);
        const components = req.release.components as Array<{ componentId: string }>;
        platformReleases.set(name, req.release);
        const record = {
          instanceId: String(req.artifact.instanceId),
          domainId: null,
          facts: {
            id: String(req.artifact.id),
            title: String(req.artifact.title),
            version: String(req.artifact.version),
            platformRange: String(req.artifact.platformRange),
            checksum: String(req.artifact.checksum),
            sourceLevel: req.artifact.sourceLevel as "public" | "private",
            acquisition: req.artifact.acquisition as "file" | "source",
            inputs: {},
            products: [
              { kind: "PLATFORM_COMPONENT_PACKAGE", id: name, version, ownership: "installed" as const, sourceId: name },
              ...components.map(c => ({ kind: "COMPONENT", id: c.componentId, version, ownership: "installed" as const, sourceId: c.componentId })),
            ],
            grants: [],
          },
        };
        deploymentInstallations = [...deploymentInstallations.filter(i => i.instanceId !== record.instanceId), record];
        return { release: req.release, installation: record };
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/market/delete") {
        const req = body as { instanceId: string; name: string };
        platformReleases.delete(req.name);
        deploymentInstallations = deploymentInstallations.filter(i => i.instanceId !== req.instanceId);
        return undefined;
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/market/adopt") {
        const req = body as { name: string; expectedDigest: string; artifact: Record<string, unknown> };
        const live = platformReleases.get(req.name)!;
        const components = live.components as Array<{ componentId: string }>;
        const record = {
          instanceId: String(req.artifact.instanceId),
          domainId: null,
          facts: {
            id: String(req.artifact.id),
            title: String(req.artifact.title),
            version: String(req.artifact.version),
            platformRange: String(req.artifact.platformRange),
            checksum: String(req.artifact.checksum),
            sourceLevel: req.artifact.sourceLevel as "public" | "private",
            acquisition: req.artifact.acquisition as "file" | "source",
            inputs: {},
            products: [
              { kind: "PLATFORM_COMPONENT_PACKAGE", id: req.name, version: String(live.version), ownership: "installed" as const, sourceId: req.name },
              ...components.map(c => ({ kind: "COMPONENT", id: c.componentId, version: String(live.version), ownership: "installed" as const, sourceId: c.componentId })),
            ],
            grants: [],
          },
        };
        deploymentInstallations = [...deploymentInstallations, record];
        return record;
      }
      if (endpoint === "/internal/product-storage/component-packages/list") {
        return { releases: [...domainReleases.values()] };
      }
      if (endpoint === "/internal/product-storage/component-packages/market/adopt") {
        const req = body as { domainId: string; name: string; artifact: Record<string, unknown> };
        const live = domainReleases.get(req.name)!;
        const components = live.components as Array<{ componentId: string }>;
        const record = {
          instanceId: String(req.artifact.instanceId),
          domainId: req.domainId,
          facts: {
            id: String(req.artifact.id),
            title: String(req.artifact.title),
            version: String(req.artifact.version),
            platformRange: String(req.artifact.platformRange),
            checksum: String(req.artifact.checksum),
            sourceLevel: req.artifact.sourceLevel as "public" | "private",
            acquisition: req.artifact.acquisition as "file" | "source",
            inputs: {},
            products: [
              { kind: "DOMAIN_COMPONENT_PACKAGE", id: `domain-package:${req.name}`, version: String(live.version), ownership: "installed" as const, sourceId: req.name },
              ...components.map(c => ({ kind: "COMPONENT", id: `domain-package:${c.componentId}`, version: String(live.version), ownership: "installed" as const, sourceId: c.componentId })),
            ],
            grants: [],
          },
        };
        domainInstallations = [...domainInstallations, record];
        return record;
      }
      if (endpoint === "/internal/product-storage/skills/market/adopt") {
        const req = body as { domainId: string; id: string; expectedRevision: number; artifact: Record<string, unknown> };
        const record = {
          instanceId: String(req.artifact.instanceId),
          domainId: req.domainId,
          facts: {
            id: String(req.artifact.id),
            title: String(req.artifact.title),
            version: String(req.artifact.version),
            platformRange: String(req.artifact.platformRange),
            checksum: String(req.artifact.checksum),
            sourceLevel: req.artifact.sourceLevel as "public" | "private",
            acquisition: req.artifact.acquisition as "file" | "source",
            inputs: {},
            products: [{ kind: "SKILL", id: req.id, version: String(req.expectedRevision), ownership: "installed" as const, sourceId: req.id }],
            grants: [],
          },
        };
        domainInstallations = [...domainInstallations, record];
        return record;
      }
      if (endpoint === "/internal/platform/applications/app-live/market/adopt") {
        const req = body as { artifact: Record<string, unknown>; definitions: Array<{ kind: string; id: string; sourceId: string }> };
        const record = {
          instanceId: String(req.artifact.instanceId),
          domainId: "domain-a",
          facts: {
            id: String(req.artifact.id),
            title: String(req.artifact.title),
            version: String(req.artifact.version),
            platformRange: String(req.artifact.platformRange),
            checksum: String(req.artifact.checksum),
            sourceLevel: req.artifact.sourceLevel as "public" | "private",
            acquisition: req.artifact.acquisition as "file" | "source",
            inputs: {},
            products: [
              { kind: "APPLICATION", id: "app-live", version: String(req.artifact.version), ownership: "installed" as const },
              ...req.definitions.map(d => ({ kind: d.kind, id: d.id, version: "1", ownership: "installed" as const, sourceId: d.sourceId })),
            ],
            grants: [],
          },
        };
        domainInstallations = [...domainInstallations, record];
        return record;
      }
      if (endpoint === "/internal/platform/identity-plugins/market/runtime") {
        return { expectedApiVersion: 1, plugins: [] };
      }
      if (endpoint === "/internal/platform/data-adapters/market/runtime") {
        return { expectedApiVersion: 1, builtInTypes: ["multi", "postgresql"], plugins: [] };
      }
      if (endpoint === "/internal/platform/identity-plugins/market/adoptable") {
        return { assets: [] };
      }
      if (endpoint === "/internal/platform/data-adapters/market/adoptable") {
        return { assets: [] };
      }
      throw new Error(`Unexpected postStorage call: ${endpoint}`);
    });
  });

  afterEach(async () => {
    if (server) {
      await new Promise<void>(resolve => server!.close(() => resolve()));
      server = undefined;
    }
    overrideContentPaths({});
    await rm(tempDir, { recursive: true, force: true });
  });

  it("adopts unmanaged live platform/domain component packages, domain skills, and domain applications and blocks mismatches", async () => {
    const comp = await buildComponentMarketZip("1.0.0");
    const { artifactRoot: _root, ...storedComp } = comp.release;
    platformReleases.set("@example/charts", storedComp);
    domainReleases.set("@example/charts", storedComp);

    const skill = buildSkillMarketZip("audit-check");
    liveSkillContent = skill.base64;

    const appBytes = buildApplicationMarketZip();
    mocks.appQuery.mockResolvedValue({
      rows: [{ id: "app-live", source: "domain", canMaintain: true, names: { en: "Live App" } }],
      total: 1,
    });
    mocks.appRecord.mockResolvedValue({
      id: "app-live",
      source: "domain",
      canMaintain: true,
      names: { en: "Live App" },
      descriptions: {},
      icon: "app-window",
      groups: [],
      entry: { path: "/live", renderer: "panels" },
      panelUses: [{ id: "main", pageKey: "main", path: "/live/main", panelId: "live-panel-1", names: { en: "Main" } }],
    });
    mocks.getStoredProducts.mockImplementation(async (_domain: string, kind: string, ids: readonly string[]) => {
      if (kind === "PANEL" && ids.includes("live-panel-1")) {
        return new Map([["live-panel-1", {
          id: "live-panel-1",
          kind: "PANEL",
          revision: 3,
          definition: {
            name: "Home",
            description: "",
            visibility: "domain",
            manifest: { components: {}, state: {}, members: { banner: { target: { projectionId: "live-proj-1" } } } },
            content: { html: '<Projection slot="banner" />' },
          },
        }]]);
      }
      if (kind === "PROJECTION" && ids.includes("live-proj-1")) {
        return new Map([["live-proj-1", {
          id: "live-proj-1",
          kind: "PROJECTION",
          revision: 4,
          definition: {
            name: "Intro",
            description: "",
            visibility: "domain",
            componentId: "@ontomato/sdk:InfoBanner",
            data: {},
            inputs: {},
            outputs: {},
            config: { tone: "info", text: "Hello" },
          },
        }]]);
      }
      return new Map();
    });

    const superCaller = { userId: "superAdmin", credentials: { token: "super-token", locale: "en" } };
    const domainCaller = { userId: "admin", credentials: { token: "domain-token", locale: "en" } };

    // 1. Deployment platform component package adoption + mismatch block.
    expect(await listAdoptableAssets(superCaller)).toHaveLength(1);
    const mismatchComp = await buildComponentMarketZip("2.0.0");
    const mismatch = await preflightMarketAdopt(superCaller, { kind: "component-package", assetId: "@example/charts" }, [mismatchComp.bytes]);
    expect(mismatch.ok).toBe(false);
    expect(mismatch.issues[0]?.code).toBe("MARKET_ADOPT_MISMATCH");

    const adoptedPlatform = await adoptMarketAsset(superCaller, { kind: "component-package", assetId: "@example/charts" }, [comp.bytes]);
    expect(adoptedPlatform.installation.scope).toEqual({ kind: "deployment" });
    expect(await listAdoptableAssets(superCaller)).toEqual([]);

    // 2. Domain adoptable list includes component package, skill, and application.
    const domainAdoptable = await listAdoptableAssets(domainCaller);
    expect(domainAdoptable.map(a => `${a.kind}:${a.assetId}`).sort()).toEqual([
      "application:app-live",
      "component-package:@example/charts",
      "skill:audit-check",
    ]);

    // 3. Domain component package adoption.
    const adoptedDomainComp = await adoptMarketAsset(domainCaller, { kind: "component-package", assetId: "@example/charts" }, [comp.bytes]);
    expect(adoptedDomainComp.installation.products[0]?.id).toBe("domain-package:@example/charts");

    // 4. Domain skill adoption (reject modified payload, accept exact match).
    const modifiedSkill = buildSkillMarketZip("audit-check", "Modified body.");
    const badSkillPreflight = await preflightMarketAdopt(domainCaller, { kind: "skill", assetId: "audit-check" }, [modifiedSkill.bytes]);
    expect(badSkillPreflight.ok).toBe(false);
    const adoptedSkill = await adoptMarketAsset(domainCaller, { kind: "skill", assetId: "audit-check" }, [skill.bytes]);
    expect(adoptedSkill.installation.products[0]).toMatchObject({ kind: "SKILL", id: "audit-check" });

    // 5. Domain application adoption preserves live panel & projection IDs.
    const adoptedApp = await adoptMarketAsset(domainCaller, { kind: "application", assetId: "app-live" }, [appBytes]);
    expect(adoptedApp.installation.products).toEqual([
      { kind: "APPLICATION", id: "app-live", version: "1.0.0", ownership: "installed" },
      { kind: "PANEL", id: "live-panel-1", version: "1", ownership: "installed", sourceId: "home" },
      { kind: "PROJECTION", id: "live-proj-1", version: "1", ownership: "installed", sourceId: "intro" },
    ]);
    expect(await listAdoptableAssets(domainCaller)).toEqual([]);
  });

  it("serves /api/market/deployment/* for superAdmin only and converges /api/component-packages/install market ZIPs", async () => {
    const comp1 = await buildComponentMarketZip("1.0.0");
    const comp2 = await buildComponentMarketZip("1.1.0");
    const plugin = buildIdentityPluginMarketZip();
    const index: MarketIndex = {
      source: "public",
      entries: [
        {
          ...projectMarketIndexEntry(comp2.pack.manifest, "public", comp2.bytes),
          versions: [
            ...projectMarketIndexEntry(comp2.pack.manifest, "public", comp2.bytes).versions,
            ...projectMarketIndexEntry(comp1.pack.manifest, "public", comp1.bytes).versions,
          ],
        },
        projectMarketIndexEntry(plugin.pack.manifest, "public", plugin.bytes),
      ],
    };
    const artifactMap = new Map<string, Buffer>([
      [index.entries[0]!.versions[0]!.artifact.path, comp2.bytes],
      [index.entries[0]!.versions[1]!.artifact.path, comp1.bytes],
      [index.entries[1]!.versions[0]!.artifact.path, plugin.bytes],
    ]);
    const deps: MarketSourceFetchDeps = {
      env: { ONTOMATO_MARKET_PUBLIC_URL: "https://market.example.com" },
      fetch: async input => {
        const url = String(input);
        if (url.endsWith("/index.json")) {
          return new Response(JSON.stringify(index), { status: 200, headers: { "Content-Type": "application/json" } });
        }
        const matched = [...artifactMap.entries()].find(([suffix]) => url.endsWith(`/${suffix}`));
        if (matched) return new Response(new Uint8Array(matched[1]), { status: 200 });
        return new Response("Not found", { status: 404 });
      },
    };

    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      const role = req.header("x-test-role");
      Object.assign(req, {
        userId: role === "domain" ? "domain-admin" : "superAdmin",
        userName: role === "domain" ? "Domain Admin" : "Super Admin",
        domainId: role === "domain" ? "domain-a" : undefined,
        roles: role === "domain" ? ["admin"] : ["superAdmin"],
        token: role === "domain" ? "domain-token" : "super-token",
        locale: "en",
      });
      next();
    });
    app.use("/api/market/deployment", createDeploymentMarketRouter(deps));
    app.use("/api/component-packages", createComponentPackagesRouter(undefined, mocks.checkUpgrade));
    app.use((err: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
      const status = err instanceof HttpError ? err.status : 500;
      const code = err instanceof HttpError ? err.code : "INTERNAL_ERROR";
      const message = err instanceof Error ? err.message : String(err);
      res.status(status).json({ success: false, error: { code, message } });
    });

    server = await new Promise<Server>(resolve => {
      const s = app.listen(0, "127.0.0.1", () => resolve(s));
    });
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    // Domain admin is refused on deployment market endpoints.
    const forbidden = await fetch(`${base}/api/market/deployment/sources`, { headers: { "x-test-role": "domain" } });
    expect(forbidden.status).toBe(403);

    // SuperAdmin checks sources & deployment catalog.
    const sourcesRes = await fetch(`${base}/api/market/deployment/sources`);
    expect(sourcesRes.status).toBe(200);
    expect(await sourcesRes.json()).toMatchObject({ publicConfigured: true, privateConfigured: false, platformCoreVersion: "5.1.0" });

    const catalogRes = await fetch(`${base}/api/market/deployment/catalog`);
    expect(catalogRes.status).toBe(200);
    const catalog = await catalogRes.json() as { items: Array<{ id: string; installSupported: boolean }> };
    expect(catalog.items).toEqual([
      expect.objectContaining({ id: "example:component-package:charts", installSupported: true }),
      expect.objectContaining({ id: "example:identity-plugin:sso", installSupported: true }),
    ]);

    // Download offline bundle for deployment identity plugin (install not yet supported, bundle download works!).
    const bundleRes = await fetch(`${base}/api/market/deployment/catalog/bundle`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source: "public",
        id: "example:identity-plugin:sso",
        version: "1.0.0",
        platformVersion: "5.1.0",
      }),
    });
    expect(bundleRes.status).toBe(200);
    expect(bundleRes.headers.get("content-type")).toContain("application/zip");
    const bundleZip = new AdmZip(Buffer.from(await bundleRes.arrayBuffer()));
    expect(bundleZip.getEntries()).toHaveLength(1);

    // Online source preflight + install of component-package v1.0.0.
    const sourcePreflight = await fetch(`${base}/api/market/deployment/source/preflight`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        operation: "install",
        source: "public",
        id: "example:component-package:charts",
        version: "1.0.0",
      }),
    });
    expect(sourcePreflight.status).toBe(200);
    const preflightBody = await sourcePreflight.json() as { coordinates: Array<{ source: string; id: string; version: string }> };
    expect(preflightBody.coordinates).toEqual([{ source: "public", id: "example:component-package:charts", version: "1.0.0" }]);

    const sourceApply = await fetch(`${base}/api/market/deployment/source/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        operation: "install",
        source: "public",
        artifact: { id: "example:component-package:charts", version: "1.0.0" },
        coordinates: preflightBody.coordinates,
      }),
    });
    expect(sourceApply.status).toBe(200);
    const appliedBody = await sourceApply.json() as { completed: Array<{ installation: MarketInstallation }> };
    const instanceId = appliedBody.completed[0]!.installation.instanceId;

    // Upgrade candidates discovers v1.1.0.
    const candidatesRes = await fetch(`${base}/api/market/deployment/installations/${instanceId}/upgrade-candidates`);
    expect(candidatesRes.status).toBe(200);
    expect(await candidatesRes.json()).toMatchObject({
      recommendedVersion: "1.1.0",
      candidates: [expect.objectContaining({ version: "1.1.0", compatible: true })],
    });

    // Uninstall preflight + delete.
    const unPre = await fetch(`${base}/api/market/deployment/installations/${instanceId}/uninstall-preflight`, { method: "POST" });
    expect(unPre.status).toBe(200);
    expect((await unPre.json() as { issues: unknown[] }).issues).toEqual([]);
    const delRes = await fetch(`${base}/api/market/deployment/installations/${instanceId}`, { method: "DELETE" });
    expect(delRes.status).toBe(200);
    expect(deploymentInstallations).toEqual([]);

    // Legacy /api/component-packages/install converges market ZIP through MarketInstaller (records market installation!).
    const marketForm = new FormData();
    marketForm.set("mode", "install");
    marketForm.set("archive", new Blob([new Uint8Array(comp1.bytes)], { type: "application/zip" }), "charts.zip");
    const converged = await fetch(`${base}/api/component-packages/install`, { method: "POST", body: marketForm });
    expect(converged.status).toBe(200);
    expect(await converged.json()).toMatchObject({ name: "@example/charts", version: "1.0.0" });
    expect(deploymentInstallations).toHaveLength(1);
    expect(deploymentInstallations[0]!.facts.id).toBe("example:component-package:charts");

    // Plain non-market ZIP on /api/component-packages/install keeps legacy direct behavior (no market record).
    const plainForm = new FormData();
    plainForm.set("mode", "install");
    plainForm.set("archive", new Blob([new Uint8Array(buildPlainComponentZip())], { type: "application/zip" }), "plain.zip");
    const plain = await fetch(`${base}/api/component-packages/install`, { method: "POST", body: plainForm });
    expect(plain.status).toBe(200);
    expect(await plain.json()).toMatchObject({ name: "@example/plain", version: "1.0.0" });
    expect(deploymentInstallations).toHaveLength(1);

    // P2: plain ZIP with nested assets/ontoplato-market.json must NOT be treated as a market archive.
    const nestedPlainZip = new AdmZip(buildPlainComponentZip("1.0.1", "@example/nested-asset"));
    nestedPlainZip.addFile("assets/ontoplato-market.json", Buffer.from(JSON.stringify({ not: "a-market-manifest" })));
    const nestedPlainForm = new FormData();
    nestedPlainForm.set("mode", "install");
    nestedPlainForm.set("archive", new Blob([new Uint8Array(nestedPlainZip.toBuffer())], { type: "application/zip" }), "nested.zip");
    const nestedPlain = await fetch(`${base}/api/component-packages/install`, { method: "POST", body: nestedPlainForm });
    expect(nestedPlain.status).toBe(200);
    expect(await nestedPlain.json()).toMatchObject({ name: "@example/nested-asset", version: "1.0.1" });
    expect(deploymentInstallations).toHaveLength(1);

    // P2: file-set upload with top-level ontoplato-market.json converges onto MarketInstaller,
    // while file-set upload with assets/ontoplato-market.json stays on the legacy non-market path.
    const fileSetComp = await buildComponentMarketZip("1.1.0", "@example/charts", "Chart");
    const marketFilesForm = new FormData();
    marketFilesForm.set("mode", "install");
    for (const entry of new AdmZip(fileSetComp.bytes).getEntries()) {
      if (entry.isDirectory) continue;
      marketFilesForm.append("files", new Blob([new Uint8Array(entry.getData())]), entry.entryName);
    }
    const convergedFiles = await fetch(`${base}/api/component-packages/install`, { method: "POST", body: marketFilesForm });
    expect(convergedFiles.status).toBe(200);
    expect(await convergedFiles.json()).toMatchObject({ name: "@example/charts", version: "1.1.0" });
    expect(deploymentInstallations).toHaveLength(1);
    expect(deploymentInstallations[0]!.facts.version).toBe("1.1.0");

    const plainFilesForm = new FormData();
    plainFilesForm.set("mode", "install");
    for (const entry of new AdmZip(nestedPlainZip.toBuffer()).getEntries()) {
      if (entry.isDirectory) continue;
      plainFilesForm.append("files", new Blob([new Uint8Array(entry.getData())]), entry.entryName);
    }
    const plainFilesRes = await fetch(`${base}/api/component-packages/install`, { method: "POST", body: plainFilesForm });
    expect(plainFilesRes.status).toBe(200);
    expect(deploymentInstallations).toHaveLength(1);
  });
});
