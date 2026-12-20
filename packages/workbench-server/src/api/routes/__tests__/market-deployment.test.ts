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
import { inspectComponentPackage } from "../../../services/component-packages/release";
import { createMarketPackage, projectMarketIndexEntry, readMarketPackage, type MarketIndex } from "../../../services/market/manifest";
import type { MarketSourceFetchDeps } from "../../../services/market/sources";

const mocks = vi.hoisted(() => ({
  postStorage: vi.fn(),
  getStoredProducts: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  assertManagement: vi.fn(),
  checkUpgrade: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  postStorage: mocks.postStorage,
  getStoredProducts: mocks.getStoredProducts,
  readStoredProductUsedBy: mocks.readStoredProductUsedBy,
  evictProductStorageCacheEntry: vi.fn(),
  parseProductStorageConflict: () => undefined,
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

describe("deployment market HTTP API", () => {
  let tempDir: string;
  let server: Server | undefined;
  let deploymentInstallations: Array<{ instanceId: string; domainId: null; facts: Omit<MarketInstallation, "instanceId" | "scope"> }>;
  let platformReleases: Map<string, Record<string, unknown>>;

  beforeEach(async () => {
    vi.clearAllMocks();
    tempDir = await mkdtemp(path.join(os.tmpdir(), "market-deploy-test-"));
    overrideContentPaths({ runtimeRoot: tempDir });
    deploymentInstallations = [];
    platformReleases = new Map();
    mocks.assertManagement.mockResolvedValue(undefined);
    mocks.checkUpgrade.mockResolvedValue([]);
    mocks.readStoredProductUsedBy.mockResolvedValue(emptyUsedBy);
    mocks.getStoredProducts.mockResolvedValue(new Map());

    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string, body: unknown) => {
      if (endpoint === "/internal/product-storage/market-installations/access") {
        return { domainId: null, canRead: true, canChange: true, installations: deploymentInstallations };
      }
      if (endpoint === "/internal/product-storage/market-installations/list") {
        return { domainId: null, installations: deploymentInstallations };
      }
      const getMatch = /^\/internal\/product-storage\/market-installations\/([^/]+)\/get$/u.exec(endpoint);
      if (getMatch) {
        const found = deploymentInstallations.find(item => item.instanceId === getMatch[1]);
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
      if (endpoint === "/internal/platform/identity-plugins/market/runtime") {
        return { expectedApiVersion: 1, plugins: [] };
      }
      if (endpoint === "/internal/platform/data-adapters/market/runtime") {
        return { expectedApiVersion: 1, builtInTypes: ["multi", "postgresql"], plugins: [] };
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
    expect(await sourcesRes.json()).toMatchObject({
      publicConfigured: true,
      privateConfigured: false,
      platformCoreVersion: "5.1.0",
      canChange: true,
    });

    const catalogRes = await fetch(`${base}/api/market/deployment/catalog`);
    expect(catalogRes.status).toBe(200);
    const catalog = await catalogRes.json() as { items: Array<{ id: string; installSupported: boolean }> };
    expect(catalog.items).toEqual([
      expect.objectContaining({ id: "example:component-package:charts", installSupported: true }),
      expect.objectContaining({ id: "example:identity-plugin:sso", installSupported: true }),
    ]);

    // Download offline bundle for deployment identity plugin.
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
