import { mkdtemp, rm, stat } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MarketInstallation } from "@ontomato/contracts/market";
import { COMPONENT_PACKAGE_INCOMPATIBLE } from "@ontomato/contracts/component-packages";
import { PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { overrideContentPaths } from "../../../content/layout";
import { createMarketPackage, readMarketPackage } from "../../market/manifest";
import { MarketInstaller } from "../../market/installer";
import { javaMarketInstallations } from "../../market/installation-store";
import {
  createComponentPackageMarketOwner,
  validateComponentPackageManifest,
} from "../market-owner";
import { componentPackageArtifactDirectory } from "../store";

const mocks = vi.hoisted(() => ({
  postStorage: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  checkUpgrade: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  postStorage: mocks.postStorage,
  readStoredProductUsedBy: mocks.readStoredProductUsedBy,
  parseProductStorageConflict: (error: unknown) => {
    const e = error as { status?: number; code?: string; message?: string; details?: { usedBy?: unknown } };
    if (e?.code === "OBJECT_IN_USE") return { kind: "OBJECT_IN_USE", error: { message: e.message ?? "", usedBy: e.details?.usedBy } };
    if (e?.code === "REVISION_CONFLICT") return { kind: "REVISION_CONFLICT", message: e.message ?? "" };
    if (e?.code === "OBJECT_NOT_FOUND") return { kind: "OBJECT_NOT_FOUND", message: e.message ?? "" };
    return undefined;
  },
}));

vi.mock("../../app-builder/sdk", () => ({
  readCurrentAppSdkRelease: async () => ({
    manifest: { version: "1.1", entries: { "@ontomato/sdk": "sdk.js" } },
  }),
}));

const maintainer = { name: "Example", contact: "https://example.com" };
const emptyUsedBy = {
  applications: [], frames: [], panels: [], projections: [], objectDetails: [], components: [], agents: [],
  hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
};

function makeComponentPackage(version = "1.0.0", name = "@example/charts", componentName = "Chart") {
  const files = new Map<string, Uint8Array>([
    ["package.json", Buffer.from(JSON.stringify({
      name,
      version,
      author: "Example",
      ontomato: { components: "components.json", entries: { [name]: "entry.js" } },
    }, null, 2))],
    ["components.json", Buffer.from(JSON.stringify([{
      componentId: `${name}:${componentName}`,
      module: name,
      exportName: componentName,
      role: "presentation",
      meaning: "Chart widget",
      data: {},
      inputs: {},
      ports: { props: [], events: [], slots: [] },
    }], null, 2))],
    ["entry.js", Buffer.from(`export const ${componentName} = () => "${version}";\n`)],
  ]);
  const bytes = createMarketPackage(files, {
    id: "example:component-package:charts",
    kind: "component-package",
    version,
    platformRange: "^5.0.0",
    title: "Charts",
    description: "Reusable charts",
    provides: [`${name}:${componentName}`],
    inputs: [],
    maintainer,
  }, "public");
  return readMarketPackage(bytes);
}

describe("componentPackageMarketOwner", () => {
  let tempDir: string;
  let deploymentInstallations: Array<{ instanceId: string; domainId: null; facts: Omit<MarketInstallation, "instanceId" | "scope"> }>;
  let domainInstallations: Array<{ instanceId: string; domainId: string; facts: Omit<MarketInstallation, "instanceId" | "scope"> }>;
  let platformRelease: Record<string, unknown> | null;
  let domainRelease: Record<string, unknown> | null;

  beforeEach(async () => {
    vi.clearAllMocks();
    tempDir = await mkdtemp(path.join(os.tmpdir(), "market-comp-owner-"));
    overrideContentPaths({ runtimeRoot: tempDir });
    deploymentInstallations = [];
    domainInstallations = [];
    platformRelease = null;
    domainRelease = null;
    mocks.checkUpgrade.mockResolvedValue([]);
    mocks.readStoredProductUsedBy.mockResolvedValue(emptyUsedBy);

    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string, body: unknown, creds?: { token?: string }) => {
      const isDomain = creds?.token === "domain-token";
      if (endpoint === "/internal/product-storage/market-installations/list") {
        return isDomain
          ? { domainId: "domain-a", installations: domainInstallations }
          : { domainId: null, installations: deploymentInstallations };
      }
      const getMatch = /^\/internal\/product-storage\/market-installations\/([^/]+)\/get$/u.exec(endpoint);
      if (getMatch) {
        const pool = isDomain ? domainInstallations : deploymentInstallations;
        return pool.find(item => item.instanceId === getMatch[1]);
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/get") {
        return { release: platformRelease };
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/market/save") {
        const req = body as { release: Record<string, unknown>; artifact: Record<string, unknown> };
        platformRelease = req.release;
        const name = String(req.release.name);
        const version = String(req.release.version);
        const components = req.release.components as Array<{ componentId: string }>;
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
              ...components.map(c => ({
                kind: "COMPONENT", id: c.componentId, version, ownership: "installed" as const, sourceId: c.componentId,
              })),
            ],
            grants: [],
          },
        };
        deploymentInstallations = [
          ...deploymentInstallations.filter(item => item.instanceId !== record.instanceId),
          record,
        ];
        return { release: req.release, installation: record };
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/market/delete") {
        const req = body as { instanceId: string };
        platformRelease = null;
        deploymentInstallations = deploymentInstallations.filter(item => item.instanceId !== req.instanceId);
        return undefined;
      }
      if (endpoint === "/internal/product-storage/component-packages/prepare") {
        return { current: domainRelease };
      }
      if (endpoint === "/internal/product-storage/component-packages/market/save") {
        const form = body as FormData;
        const metaText = await (form.get("metadata") as Blob).text();
        const meta = JSON.parse(metaText) as {
          domainId: string;
          release: Record<string, unknown>;
          publicationAccess?: { kind: string; policyId?: string };
          artifact: Record<string, unknown>;
        };
        domainRelease = meta.release;
        const name = String(meta.release.name);
        const version = String(meta.release.version);
        const components = meta.release.components as Array<{ componentId: string }>;
        const grants = meta.publicationAccess && meta.publicationAccess.kind !== "self"
          ? components.map(c => ({
              policyId: meta.publicationAccess!.policyId ?? "domain-policy",
              targetKind: "COMPONENT",
              targetId: `domain-package:${c.componentId}`,
              verb: "USE",
            }))
          : [];
        const record = {
          instanceId: String(meta.artifact.instanceId),
          domainId: meta.domainId,
          facts: {
            id: String(meta.artifact.id),
            title: String(meta.artifact.title),
            version: String(meta.artifact.version),
            platformRange: String(meta.artifact.platformRange),
            checksum: String(meta.artifact.checksum),
            sourceLevel: meta.artifact.sourceLevel as "public" | "private",
            acquisition: meta.artifact.acquisition as "file" | "source",
            inputs: {},
            products: [
              { kind: "DOMAIN_COMPONENT_PACKAGE", id: `domain-package:${name}`, version, ownership: "installed" as const, sourceId: name },
              ...components.map(c => ({
                kind: "COMPONENT", id: `domain-package:${c.componentId}`, version, ownership: "installed" as const, sourceId: c.componentId,
              })),
            ],
            grants,
          },
        };
        domainInstallations = [
          ...domainInstallations.filter(item => item.instanceId !== record.instanceId),
          record,
        ];
        return {
          summary: {
            name, version, digest: String(meta.release.digest),
            componentIds: components.map(c => `domain-package:${c.componentId}`),
          },
          installation: record,
        };
      }
      if (endpoint === "/internal/product-storage/component-packages/market/delete") {
        const req = body as { instanceId: string };
        domainRelease = null;
        domainInstallations = domainInstallations.filter(item => item.instanceId !== req.instanceId);
        return undefined;
      }
      throw new Error(`Unexpected postStorage call: ${endpoint}`);
    });
  });

  afterEach(async () => {
    overrideContentPaths({});
    await rm(tempDir, { recursive: true, force: true });
  });

  it("validates component-package manifest version, empty inputs, and declared provides", () => {
    const release = { name: "@example/charts", version: "1.0.0", components: [{ componentId: "@example/charts:Chart" }] };
    expect(() => validateComponentPackageManifest(release, { version: "1.0.0", provides: ["@example/charts:Chart"], inputs: [] })).not.toThrow();
    expect(() => validateComponentPackageManifest(release, { version: "2.0.0", provides: [], inputs: [] })).toThrow(/does not match market version/u);
    expect(() => validateComponentPackageManifest(release, { version: "1.0.0", provides: ["@example/charts:Missing"], inputs: [] })).toThrow(/does not exist in package/u);
    expect(() => validateComponentPackageManifest(release, { version: "1.0.0", provides: ["@example/charts:Chart", "@example/charts:Chart"], inputs: [] })).toThrow(/Duplicate provided component member/u);
  });

  it("installs, upgrades (single instance), blocks in-use uninstall, and cleanly uninstalls in deployment scope", async () => {
    const owner = createComponentPackageMarketOwner(mocks.checkUpgrade);
    const installer = new MarketInstaller(new Map([["component-package", owner]]), javaMarketInstallations, () => "5.1.0");
    const actor = { userId: "superAdmin", credentials: { token: "super-token", locale: "en" }, scope: { kind: "deployment" as const } };

    const pack1 = makeComponentPackage("1.0.0");
    const installed1 = await installer.apply(
      actor,
      { operation: "install", artifact: { id: pack1.manifest.id, version: "1.0.0" } },
      [pack1],
      "file",
    );
    const inst1 = installed1.completed[0]!.installation;
    expect(inst1.scope).toEqual({ kind: "deployment" });
    expect(inst1.products.map(p => `${p.kind}:${p.id}`)).toEqual([
      "PLATFORM_COMPONENT_PACKAGE:@example/charts",
      "COMPONENT:@example/charts:Chart",
    ]);
    const digest1 = String(platformRelease!.digest);
    await expect(stat(componentPackageArtifactDirectory("@example/charts", digest1))).resolves.toBeDefined();

    // Repeat install of v1.1.0 reuses the single scope instanceId.
    const pack2 = makeComponentPackage("1.1.0");
    const installed2 = await installer.apply(
      actor,
      { operation: "install", artifact: { id: pack2.manifest.id, version: "1.1.0" } },
      [pack2],
      "file",
    );
    expect(installed2.completed[0]!.installation.instanceId).toBe(inst1.instanceId);
    expect(installed2.completed[0]!.installation.version).toBe("1.1.0");

    // In-use component blocks uninstall with clickable projection & panel entries.
    mocks.checkUpgrade.mockResolvedValue([{
      component: "@example/charts:Chart",
      field: "removed",
      projections: [{ id: "proj-1", domainId: "domain-a" }],
      panels: [{ id: "panel-1", domainId: "domain-a" }],
      projectionIds: ["proj-1"],
      panelIds: ["panel-1"],
    }]);
    const blocked = await installer.preflightUninstall(actor, inst1.instanceId);
    expect(blocked.issues).toEqual(expect.arrayContaining([
      expect.objectContaining({ code: "OBJECT_IN_USE", entry: { className: PRODUCT_PROJECTION, primaryKey: "proj-1" } }),
      expect.objectContaining({ code: "OBJECT_IN_USE", entry: { className: PRODUCT_PANEL, primaryKey: "panel-1" } }),
    ]));
    await expect(installer.uninstall(actor, inst1.instanceId)).rejects.toMatchObject({
      status: 409,
      code: "MARKET_PREFLIGHT_BLOCKED",
    });

    // Clean uninstall removes DB record and staged static files.
    mocks.checkUpgrade.mockResolvedValue([]);
    const removed = await installer.uninstall(actor, inst1.instanceId);
    expect(removed).toEqual({ instanceId: inst1.instanceId, restartRequired: false });
    expect(deploymentInstallations).toEqual([]);
  });

  it("installs with publication grants, blocks slot conflict and incompatible upgrades, and uninstalls in domain scope", async () => {
    const owner = createComponentPackageMarketOwner(mocks.checkUpgrade);
    const installer = new MarketInstaller(new Map([["component-package", owner]]), javaMarketInstallations, () => "5.1.0");
    const actor = {
      userId: "domain-admin",
      credentials: { token: "domain-token", locale: "en" },
      scope: { kind: "domain" as const, domainId: "domain-a" },
    };

    const pack1 = makeComponentPackage("1.0.0");
    const applied = await installer.apply(
      actor,
      {
        operation: "install",
        artifact: { id: pack1.manifest.id, version: "1.0.0" },
        choices: { [pack1.manifest.id]: { publicationAccess: { kind: "domain" } } },
      },
      [pack1],
      "file",
    );
    const inst = applied.completed[0]!.installation;
    expect(inst.products).toEqual([
      { kind: "DOMAIN_COMPONENT_PACKAGE", id: "domain-package:@example/charts", version: "1.0.0", ownership: "installed", sourceId: "@example/charts" },
      { kind: "COMPONENT", id: "domain-package:@example/charts:Chart", version: "1.0.0", ownership: "installed", sourceId: "@example/charts:Chart" },
    ]);
    expect(inst.grants).toHaveLength(1);

    // Another market ID claiming the same native package name is blocked with MARKET_SLOT_CONFLICT.
    const competing = readMarketPackage(createMarketPackage(pack1.files, {
      ...pack1.manifest,
      id: "other:component-package:charts",
    }, "public"));
    const conflictSteps = await installer.preflight(
      actor,
      { operation: "install", artifact: { id: competing.manifest.id, version: "1.0.0" } },
      [competing],
    );
    expect(conflictSteps[0]!.issues).toContainEqual(expect.objectContaining({ code: "MARKET_SLOT_CONFLICT" }));

    // Incompatible upgrade reports COMPONENT_PACKAGE_INCOMPATIBLE.
    const pack2 = makeComponentPackage("2.0.0", "@example/charts", "Pie");
    mocks.checkUpgrade.mockResolvedValueOnce([{
      component: "domain-package:@example/charts:Chart",
      field: "removed",
      projections: [{ id: "proj-domain", domainId: "domain-a" }],
      panels: [],
      projectionIds: ["proj-domain"],
      panelIds: [],
    }]);
    const incompatibleSteps = await installer.preflight(
      actor,
      { operation: "upgrade", instanceId: inst.instanceId, artifact: { id: pack2.manifest.id, version: "2.0.0" } },
      [pack2],
    );
    expect(incompatibleSteps[0]!.issues).toContainEqual(expect.objectContaining({
      code: COMPONENT_PACKAGE_INCOMPATIBLE,
      entry: { className: PRODUCT_PROJECTION, primaryKey: "proj-domain" },
    }));

    // Clean uninstall removes the domain package and installation record.
    mocks.checkUpgrade.mockResolvedValueOnce([]);
    await installer.uninstall(actor, inst.instanceId);
    expect(domainInstallations).toEqual([]);
  });
});
