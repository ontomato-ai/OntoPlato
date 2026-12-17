import { mkdtemp, rm } from "node:fs/promises";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import AdmZip from "adm-zip";
import express from "express";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  JAVA_DATA_ADAPTER_MARKET_PATHS,
  JAVA_IDENTITY_PLUGIN_MARKET_PATHS,
} from "@ontomato/contracts/java-plugins";
import {
  marketInventorySchema,
  type MarketInstallation,
} from "@ontomato/contracts/market";
import { createDeploymentMarketRouter } from "../market-deployment";
import { overrideContentPaths } from "../../../content/layout";
import { HttpError } from "../../../utils/errors";
import { createMarketPackage, readMarketPackage } from "../../../services/market/manifest";
import {
  JAVA_ADAPTER_MANIFEST_HEADER,
  JAVA_ADAPTER_SPI_RESOURCE,
  JAVA_IDENTITY_MANIFEST_HEADER,
  JAVA_IDENTITY_SPI_RESOURCE,
} from "../../../services/market/java-plugin-package";

const mocks = vi.hoisted(() => ({
  postStorage: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  postStorage: mocks.postStorage,
  getStoredProducts: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  evictProductStorageCacheEntry: vi.fn(),
  parseProductStorageConflict: () => undefined,
}));

vi.mock("../../../content/build-info", () => ({
  readBuildInfo: () => ({ version: "5.1.0-dev.1", sources: [] }),
}));

const maintainer = { name: "Platform Team", contact: "https://example.com" };

function buildJar(options: {
  manifestLines: string[];
  spiResource?: string;
  providers?: string[];
  extraEntries?: Record<string, string>;
}): Buffer {
  const zip = new AdmZip();
  zip.addFile("META-INF/MANIFEST.MF", Buffer.from(["Manifest-Version: 1.0", ...options.manifestLines, ""].join("\r\n")));
  if (options.spiResource && options.providers) {
    zip.addFile(options.spiResource, Buffer.from(options.providers.join("\n") + "\n"));
  }
  for (const fqcn of options.providers ?? []) {
    zip.addFile(`${fqcn.replaceAll(".", "/")}.class`, Buffer.from("CAFEBABE"));
  }
  for (const [entry, content] of Object.entries(options.extraEntries ?? {})) {
    zip.addFile(entry, Buffer.from(content));
  }
  return zip.toBuffer();
}

function buildIdentityPluginMarketZip(options: {
  pluginId?: string;
  version?: string;
  provides?: string[];
  exampleYaml?: string;
} = {}) {
  const pluginId = options.pluginId ?? "standard-ldap";
  const version = options.version ?? "1.0.0";
  const jar = buildJar({
    manifestLines: [
      `${JAVA_IDENTITY_MANIFEST_HEADER}: 1`,
      `Implementation-Version: ${version}`,
    ],
    spiResource: JAVA_IDENTITY_SPI_RESOURCE,
    providers: ["com.example.ldap.StandardLdapPlugin"],
  });
  const files = new Map<string, Uint8Array>([
    [`${pluginId}.jar`, jar],
    ...(options.exampleYaml ? [["identity-plugins.example.yaml", Buffer.from(options.exampleYaml)] as const] : []),
  ]);
  const bytes = createMarketPackage(files, {
    id: `example:identity-plugin:${pluginId}`,
    kind: "identity-plugin",
    version,
    platformRange: "^5.0.0",
    title: "Standard LDAP",
    description: "Enterprise LDAP authentication plugin",
    provides: options.provides ?? ["password"],
    inputs: [],
    maintainer,
  }, "public");
  return { bytes, pack: readMarketPackage(bytes) };
}

function buildDataAdapterMarketZip(options: {
  pluginDir?: string;
  version?: string;
  provides?: string[];
} = {}) {
  const pluginDir = options.pluginDir ?? "dm";
  const version = options.version ?? "1.0.0";
  const jar = buildJar({
    manifestLines: [
      `${JAVA_ADAPTER_MANIFEST_HEADER}: 1`,
      `Implementation-Version: ${version}`,
    ],
    spiResource: JAVA_ADAPTER_SPI_RESOURCE,
    providers: ["com.example.dm.DmAdapterProvider"],
  });
  const driverJar = buildJar({
    manifestLines: ["Implementation-Version: 8.1.0"],
    extraEntries: { "META-INF/services/java.sql.Driver": "dm.jdbc.driver.DmDriver\n" },
  });
  const files = new Map<string, Uint8Array>([
    [`${pluginDir}-adapter.jar`, jar],
    ["dm-jdbc-driver.jar", driverJar],
  ]);
  const bytes = createMarketPackage(files, {
    id: `example:data-adapter:${pluginDir}`,
    kind: "data-adapter",
    version,
    platformRange: "^5.0.0",
    title: "Dameng Data Adapter",
    description: "External Dameng JDBC adapter",
    provides: options.provides ?? [pluginDir],
    inputs: [],
    maintainer,
  }, "public");
  return { bytes, pack: readMarketPackage(bytes) };
}

describe("Deployment market HTTP routes for Java plugins", () => {
  const tempDirs: string[] = [];
  let server: Server | undefined;

  beforeEach(() => {
    mocks.postStorage.mockReset();
  });

  afterEach(async () => {
    if (server) {
      await new Promise<void>(resolve => server!.close(() => resolve()));
      server = undefined;
    }
    overrideContentPaths(null);
    while (tempDirs.length) {
      await rm(tempDirs.pop()!, { recursive: true, force: true });
    }
  });

  it("installs, uninstalls, adopts, and serves two-column pluginRuntime via /api/market/deployment/*", async () => {
    const ldap = buildIdentityPluginMarketZip({
      exampleYaml: 'plugins:\n  - id: standard-ldap\n    enabled: true\n    allowedCapabilities: [password]\n    settings:\n      bindPassword: "${LDAP_BIND_PASSWORD}"\n',
    });
    const dm = buildDataAdapterMarketZip();
    const installations: Array<{ instanceId: string; domainId: null; facts: Record<string, unknown> }> = [];
    let runtimeReadable = true;
    const identityRuntimePlugins: Array<Record<string, unknown>> = [];
    const adapterRuntimePlugins: Array<Record<string, unknown>> = [];

    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string, body: unknown) => {
      if (endpoint === "/internal/product-storage/market-installations/access") {
        return { domainId: null, canRead: true, canChange: true, installations };
      }
      if (endpoint === "/internal/product-storage/market-installations/list") {
        return { domainId: null, installations };
      }
      if (endpoint.startsWith("/internal/product-storage/market-installations/") && endpoint.endsWith("/get")) {
        const id = endpoint.split("/")[4];
        const found = installations.find(item => item.instanceId === id);
        if (!found) throw new HttpError(404, "Not found", "MARKET_INSTANCE_NOT_FOUND");
        return found;
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime) {
        if (!runtimeReadable) throw new HttpError(503, "data-engine unavailable", "BACKEND_UNAVAILABLE");
        return { expectedApiVersion: 1, plugins: identityRuntimePlugins };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.runtime) {
        if (!runtimeReadable) throw new HttpError(503, "data-engine unavailable", "BACKEND_UNAVAILABLE");
        return { expectedApiVersion: 1, builtInTypes: ["multi", "postgresql"], plugins: adapterRuntimePlugins };
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.preflight) {
        return {
          pluginId: "standard-ldap",
          jarName: "standard-ldap.jar",
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          providerClasses: ["com.example.ldap.StandardLdapPlugin"],
          configuredInYaml: false,
          configuredCapabilities: [],
          issues: [],
          impacts: [],
        };
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.save) {
        const form = body as FormData;
        const meta = JSON.parse(await (form.get("metadata") as Blob).text()) as {
          pluginId: string; artifact: Record<string, unknown>;
        };
        const { instanceId, ...artifactFacts } = meta.artifact;
        const record = {
          instanceId: String(instanceId),
          domainId: null,
          facts: {
            ...artifactFacts,
            products: [{ kind: "IDENTITY_PLUGIN", id: meta.pluginId, version: artifactFacts.version, ownership: "installed", sourceId: meta.pluginId }],
            grants: [],
          },
        };
        installations.push(record);
        identityRuntimePlugins.push({
          kind: "identity-plugin",
          pluginId: meta.pluginId,
          runtimeStatus: "not_found",
          nativeStatus: "NOT_FOUND",
          expectedApiVersion: 1,
          capabilities: [],
          pendingStatus: "pending_enable",
          diskPresent: true,
          diskMarketId: artifactFacts.id,
          diskVersion: artifactFacts.version,
          diskChecksum: artifactFacts.checksum,
          restartRequired: true,
        });
        return { installation: record, restartRequired: true };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.preflight) {
        return {
          pluginDir: "dm",
          jarName: "dm-adapter.jar",
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          providerTypes: ["dm"],
          issues: [],
          impacts: [],
        };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.save) {
        const form = body as FormData;
        const meta = JSON.parse(await (form.get("metadata") as Blob).text()) as {
          pluginDir: string; artifact: Record<string, unknown>;
        };
        const { instanceId, ...artifactFacts } = meta.artifact;
        const record = {
          instanceId: String(instanceId),
          domainId: null,
          facts: {
            ...artifactFacts,
            products: [
              { kind: "DATA_ADAPTER", id: meta.pluginDir, version: artifactFacts.version, ownership: "installed", sourceId: meta.pluginDir },
              { kind: "DATA_ADAPTER_TYPE", id: "dm", version: artifactFacts.version, ownership: "installed", sourceId: meta.pluginDir },
            ],
            grants: [],
          },
        };
        installations.push(record);
        adapterRuntimePlugins.push({
          kind: "data-adapter",
          pluginId: meta.pluginDir,
          runtimeStatus: "loaded",
          nativeStatus: "LOADED",
          loadedMarketId: artifactFacts.id,
          loadedVersion: artifactFacts.version,
          loadedChecksum: artifactFacts.checksum,
          jarName: "dm-adapter.jar",
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          adapterTypes: ["dm"],
          pendingStatus: "active",
          diskPresent: true,
          diskMarketId: artifactFacts.id,
          diskVersion: artifactFacts.version,
          diskChecksum: artifactFacts.checksum,
          restartRequired: false,
        });
        return { installation: record, providerTypes: ["dm"], restartRequired: true };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.uninstallPreflight) {
        return { pluginDir: "dm", providerTypes: ["dm"], issues: [], impacts: [] };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.delete) {
        const { instanceId } = body as { instanceId: string };
        const idx = installations.findIndex(item => item.instanceId === instanceId);
        if (idx >= 0) installations.splice(idx, 1);
        adapterRuntimePlugins[0] = {
          ...adapterRuntimePlugins[0],
          pendingStatus: "pending_remove",
          diskPresent: false,
          restartRequired: true,
        };
        return undefined;
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.adoptable) {
        return {
          assets: [{
            assetId: "wecom",
            label: "WeCom",
            version: "1.0.0",
            digest: ldap.pack.manifest.checksum,
            members: ["redirect"],
            jarName: "wecom.jar",
            declaredApiVersion: "1",
            expectedApiVersion: 1,
            spiCompatible: true,
          }],
        };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.adoptable) {
        return { assets: [] };
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.adoptPreflight) {
        const req = body as { assetId: string; marketId: string; version: string; checksum: string };
        return {
          asset: {
            assetId: req.assetId,
            label: "WeCom",
            version: req.version,
            digest: req.checksum,
            members: ["redirect"],
            jarName: "wecom.jar",
            declaredApiVersion: "1",
            expectedApiVersion: 1,
            spiCompatible: true,
          },
          issues: [],
          impacts: [{ code: "MARKET_ADOPT_READY", message: "Matched live identity plugin", reference: req.assetId }],
        };
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.adopt) {
        const req = body as { assetId: string; artifact: Record<string, unknown> };
        const { instanceId, ...artifactFacts } = req.artifact;
        const record = {
          instanceId: String(instanceId),
          domainId: null,
          facts: {
            ...artifactFacts,
            products: [{ kind: "IDENTITY_PLUGIN", id: req.assetId, version: artifactFacts.version, ownership: "installed", sourceId: req.assetId }],
            grants: [],
          },
        };
        installations.push(record);
        return record;
      }
      if (endpoint === "/internal/product-storage/platform-component-packages/list") {
        return { releases: [] };
      }
      throw new Error(`Unexpected postStorage call: ${endpoint}`);
    });

    const tempRoot = await mkdtemp(join(tmpdir(), "ontoplato-market-java-routes-"));
    tempDirs.push(tempRoot);
    overrideContentPaths({ runtimeRoot: tempRoot });
    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      Object.assign(req, {
        userId: "superAdmin",
        userName: "Super Admin",
        roles: ["superAdmin"],
        token: "super-token",
        locale: "en",
      });
      next();
    });
    app.use("/api/market/deployment", createDeploymentMarketRouter());
    app.use((err: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
      const status = err instanceof HttpError ? err.status : 500;
      const message = err instanceof Error ? err.message : String(err);
      res.status(status).json({ success: false, error: { message } });
    });
    server = await new Promise<Server>(resolve => {
      const s = app.listen(0, "127.0.0.1", () => resolve(s));
    });
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    // Install identity plugin from file -> returns restartRequired: true + structured guidance with envVars and YAML snippet
    const ldapForm = new FormData();
    ldapForm.set("request", JSON.stringify({
      operation: "install",
      artifact: { id: ldap.pack.manifest.id, version: ldap.pack.manifest.version },
    }));
    ldapForm.append("packages", new Blob([new Uint8Array(ldap.bytes)]), "standard-ldap.zip");
    const ldapApply = await fetch(`${base}/api/market/deployment/apply`, { method: "POST", body: ldapForm });
    expect(ldapApply.status).toBe(200);
    const ldapReceipt = (await ldapApply.json() as { completed: Array<{ restartRequired: boolean; guidance: Record<string, unknown> }> }).completed[0]!;
    expect(ldapReceipt.restartRequired).toBe(true);
    expect(ldapReceipt.guidance).toMatchObject({
      restartService: "data-engine",
      configFile: "backend_data/identity-plugins.yaml",
      envVars: ["ONTOMATO_IDENTITY_PLUGINS_CONFIG", "LDAP_BIND_PASSWORD"],
      verifyPath: "/super-admin?section=identity-plugins",
    });
    expect(String(ldapReceipt.guidance.configSnippet)).toContain("LDAP_BIND_PASSWORD");

    // Install data adapter from file -> returns restartRequired: true + Data Sources guidance
    const dmForm = new FormData();
    dmForm.set("request", JSON.stringify({
      operation: "install",
      artifact: { id: dm.pack.manifest.id, version: dm.pack.manifest.version },
    }));
    dmForm.append("packages", new Blob([new Uint8Array(dm.bytes)]), "dm.zip");
    const dmApply = await fetch(`${base}/api/market/deployment/apply`, { method: "POST", body: dmForm });
    expect(dmApply.status).toBe(200);
    const dmApplied = await dmApply.json() as {
      completed: Array<{ installation: MarketInstallation; restartRequired: boolean; guidance: Record<string, unknown> }>;
    };
    const dmInstanceId = dmApplied.completed[0]!.installation.instanceId;
    expect(dmApplied.completed[0]!.restartRequired).toBe(true);
    expect(dmApplied.completed[0]!.guidance).toMatchObject({
      restartService: "data-engine",
      verifyPath: "/settings/system-config/data-adapters",
    });

    // GET /api/market/deployment/installations returns two-column pluginRuntime
    const invRes = await fetch(`${base}/api/market/deployment/installations`);
    expect(invRes.status).toBe(200);
    const inv = marketInventorySchema.parse(await invRes.json());
    expect(inv.pluginRuntime?.readable).toBe(true);
    expect(inv.pluginRuntime?.plugins).toEqual(expect.arrayContaining([
      expect.objectContaining({
        kind: "identity-plugin",
        pluginId: "standard-ldap",
        runtimeStatus: "not_found",
        pendingStatus: "pending_enable",
        restartRequired: true,
      }),
      expect.objectContaining({
        kind: "data-adapter",
        pluginId: "dm",
        instanceId: dmInstanceId,
        runtimeStatus: "loaded",
        loadedVersion: "1.0.0",
        pendingStatus: "active",
        restartRequired: false,
      }),
    ]));

    // Uninstall data adapter -> returns restartRequired: true + guidance, and pluginRuntime still shows pending_remove until restart
    const delRes = await fetch(`${base}/api/market/deployment/installations/${dmInstanceId}`, { method: "DELETE" });
    expect(delRes.status).toBe(200);
    expect(await delRes.json()).toMatchObject({
      instanceId: dmInstanceId,
      restartRequired: true,
      guidance: expect.objectContaining({ restartService: "data-engine" }),
    });
    const invAfterDel = marketInventorySchema.parse(await (await fetch(`${base}/api/market/deployment/installations`)).json());
    expect(invAfterDel.pluginRuntime?.plugins).toEqual(expect.arrayContaining([
      expect.objectContaining({
        kind: "data-adapter",
        pluginId: "dm",
        runtimeStatus: "loaded",
        loadedVersion: "1.0.0",
        pendingStatus: "pending_remove",
        diskPresent: false,
        restartRequired: true,
      }),
    ]));

    // When data-engine runtime endpoint is unreachable -> honestly reports readable: false & runtimeStatus: "unavailable"
    runtimeReadable = false;
    const invOffline = marketInventorySchema.parse(await (await fetch(`${base}/api/market/deployment/installations`)).json());
    expect(invOffline.pluginRuntime?.readable).toBe(false);
    expect(invOffline.pluginRuntime?.plugins).toEqual([
      expect.objectContaining({
        kind: "identity-plugin",
        pluginId: "standard-ldap",
        runtimeStatus: "unavailable",
        pendingStatus: null,
      }),
    ]);

    // GET /api/market/deployment/adoptable includes unmanaged Java plugins
    const adoptableRes = await fetch(`${base}/api/market/deployment/adoptable?kind=identity-plugin`);
    expect(adoptableRes.status).toBe(200);
    const adoptableBody = await adoptableRes.json() as { assets: Array<{ kind: string; assetId: string; spiCompatible: boolean }> };
    expect(adoptableBody.assets).toEqual([
      expect.objectContaining({ kind: "identity-plugin", assetId: "wecom", spiCompatible: true }),
    ]);

    // POST /api/market/deployment/adopt/preflight & /adopt for identity-plugin
    const wecom = buildIdentityPluginMarketZip({ pluginId: "wecom", provides: ["redirect"] });
    const adoptPreForm = new FormData();
    adoptPreForm.set("request", JSON.stringify({ kind: "identity-plugin", assetId: "wecom" }));
    adoptPreForm.append("packages", new Blob([new Uint8Array(wecom.bytes)]), "wecom.zip");
    const adoptPreRes = await fetch(`${base}/api/market/deployment/adopt/preflight`, { method: "POST", body: adoptPreForm });
    expect(adoptPreRes.status).toBe(200);
    expect(await adoptPreRes.json()).toMatchObject({ ok: true, asset: expect.objectContaining({ kind: "identity-plugin", assetId: "wecom" }) });

    const adoptApplyForm = new FormData();
    adoptApplyForm.set("request", JSON.stringify({ kind: "identity-plugin", assetId: "wecom" }));
    adoptApplyForm.append("packages", new Blob([new Uint8Array(wecom.bytes)]), "wecom.zip");
    const adoptApplyRes = await fetch(`${base}/api/market/deployment/adopt`, { method: "POST", body: adoptApplyForm });
    expect(adoptApplyRes.status).toBe(200);
    expect(await adoptApplyRes.json()).toMatchObject({
      installation: expect.objectContaining({ id: "example:identity-plugin:wecom", scope: { kind: "deployment" } }),
    });

    // P1-5: When the entire data-engine Java backend is unreachable (503/ECONNREFUSED) after deployment superAdmin
    // auth has already passed, GET /api/market/deployment/installations maps to readable: false instead of 502!
    mocks.postStorage.mockRejectedValueOnce(new HttpError(503, "data-engine restarting", "BACKEND_UNAVAILABLE"));
    const fullOutageRes = await fetch(`${base}/api/market/deployment/installations`);
    expect(fullOutageRes.status).toBe(200);
    const fullOutageBody = marketInventorySchema.parse(await fullOutageRes.json());
    expect(fullOutageBody).toMatchObject({
      canRead: true,
      canChange: false,
      scope: { kind: "deployment" },
      installations: null,
      pluginRuntime: {
        readable: false,
        plugins: [],
      },
    });
    expect(fullOutageBody.pluginRuntime?.error).toBeTruthy();

    // Auth refusal (403) from Java backend MUST STILL fail closed and NOT degrade to readable: false
    mocks.postStorage.mockRejectedValueOnce(new HttpError(403, "Forbidden", "FORBIDDEN"));
    const authFailRes = await fetch(`${base}/api/market/deployment/installations`);
    expect(authFailRes.status).toBe(403);
  });
});
