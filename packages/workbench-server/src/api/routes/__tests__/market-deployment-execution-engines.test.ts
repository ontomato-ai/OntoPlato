import AdmZip from "adm-zip";
import { mkdtemp, rm } from "node:fs/promises";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import express from "express";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  RUNTIME_ENGINE_PLUGIN_PATHS,
} from "@ontomato/contracts/execution-engine-plugins";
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
import { diskPluginInstanceId } from "../../../services/market/disk-plugin-id";
import {
  DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS,
  setExecutionEngineRuntimeTimeoutMsForTest,
} from "../../../services/market/execution-engine-owner";
import {
  JAVA_ADAPTER_SPI_RESOURCE,
  JAVA_IDENTITY_SPI_RESOURCE,
} from "../../../services/market/java-plugin-package";
import { createMarketPackage, readMarketPackage } from "../../../services/market/manifest";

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

function buildEngineZip(engineId = "spark-agent", version = "1.0.0") {
  const files = new Map<string, Uint8Array>([
    [ENGINE_PLUGIN_DECLARATION_PATH, Buffer.from(JSON.stringify({
      apiVersion: 1,
      engineId,
      displayName: "Spark Agent",
      architectures: ["amd64"],
    }, null, 2))],
    [ENGINE_PLUGIN_ENTRY_PATH, Buffer.from("export default () => ({});\n")],
  ]);
  const bytes = createMarketPackage(files, {
    id: `example:execution-engine-adapter:${engineId}`,
    kind: "execution-engine-adapter",
    version,
    platformRange: "^5.0.0",
    title: "Spark Agent",
    description: "External execution engine adapter",
    provides: [engineId],
    inputs: [],
    maintainer,
  }, "public");
  return { bytes, pack: readMarketPackage(bytes) };
}

describe("Deployment market HTTP routes for execution engine adapters", () => {
  const tempDirs: string[] = [];
  let wbServer: Server | undefined;
  let runtimeServer: Server | undefined;

  beforeEach(() => {
    mocks.postStorage.mockReset();
    vi.unstubAllEnvs();
  });

  afterEach(async () => {
    setExecutionEngineRuntimeTimeoutMsForTest(DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS);
    vi.unstubAllEnvs();
    if (wbServer) {
      await new Promise<void>(resolve => wbServer!.close(() => resolve()));
      wbServer = undefined;
    }
    if (runtimeServer) {
      await new Promise<void>(resolve => runtimeServer!.close(() => resolve()));
      runtimeServer = undefined;
    }
    overrideContentPaths(null);
    while (tempDirs.length) {
      await rm(tempDirs.pop()!, { recursive: true, force: true });
    }
  });

  it("installs, lists, upgrades, blocks/uninstalls execution engines from disk without touching Java market_installation", async () => {
    const v1 = buildEngineZip("spark-agent", "1.0.0");
    const v2 = buildEngineZip("spark-agent", "1.1.0");
    const staleDbId = "88888888-8888-4888-8888-888888888888";
    const expectedInstanceId = diskPluginInstanceId(
      "execution-engine-adapter",
      "spark-agent",
      "example:execution-engine-adapter:spark-agent",
    );

    const dbInstallations = [{
      instanceId: staleDbId,
      domainId: null,
      facts: {
        id: "example:execution-engine-adapter:legacy-db-only",
        title: "Legacy DB Engine",
        version: "0.1.0",
        platformRange: "^5.0.0",
        checksum: `sha256:${"7".repeat(64)}`,
        sourceLevel: "public",
        acquisition: "file",
        inputs: {},
        products: [{ kind: "EXECUTION_ENGINE_ADAPTER", id: "legacy-db-only", version: "0.1.0", ownership: "installed" }],
        grants: [],
      },
    }];
    let agentUsage: Array<{ domainId: string; domainName: string; agentId: string; agentName: string }> = [];
    let runtimeOnline = true;
    let runtimeHung = false;
    let enginePlugins: Array<Record<string, unknown>> = [];
    const seenOperations: string[] = [];
    let javaUsageCalls = 0;
    let runtimeUninstallPreflightCalls = 0;
    let runtimeUninstallCalls = 0;

    const runtimeApp = express();
    runtimeApp.post(RUNTIME_ENGINE_PLUGIN_PATHS.preflight, (req, res) => {
      seenOperations.push(`preflight:${String(req.query.operation)}`);
      if (!runtimeOnline) { res.status(503).json({ error: { code: "UNAVAILABLE", message: "offline" } }); return; }
      const version = String(req.query.expectedVersion);
      res.json({
        engineId: "spark-agent",
        displayName: "Spark Agent",
        marketId: "example:execution-engine-adapter:spark-agent",
        version,
        platformRange: "^5.0.0",
        sourceLevel: "public",
        checksum: String(req.query.expectedChecksum),
        title: "Spark Agent",
        declaredApiVersion: 1,
        expectedApiVersion: 1,
        architectures: ["amd64"],
        runtimeArchitecture: "amd64",
        issues: [],
        impacts: [{
          code: "ENGINE_PLUGIN_RESTART_REQUIRED",
          message: "Restart required",
          params: { engineId: "spark-agent", version, restartService: "agent-runtime" },
        }],
      });
    });
    runtimeApp.post(RUNTIME_ENGINE_PLUGIN_PATHS.stage, (req, res) => {
      seenOperations.push(`stage:${String(req.query.operation)}`);
      const version = String(req.query.expectedVersion);
      const checksum = String(req.query.expectedChecksum);
      const loaded = req.query.operation === "upgrade";
      enginePlugins = [{
        kind: "execution-engine-adapter",
        engineId: "spark-agent",
        displayName: "Spark Agent",
        runtimeStatus: loaded ? "loaded" : "not_found",
        ...(loaded ? {
          loadedMarketId: "example:execution-engine-adapter:spark-agent",
          loadedVersion: "1.0.0",
          loadedChecksum: v1.pack.manifest.checksum,
          declaredApiVersion: "1",
          architectures: ["amd64"],
        } : {}),
        expectedApiVersion: 1,
        pendingStatus: loaded ? "pending_replace" : "pending_enable",
        diskPresent: true,
        diskMarketId: "example:execution-engine-adapter:spark-agent",
        diskVersion: version,
        diskPlatformRange: "^5.0.0",
        diskSourceLevel: "public",
        diskChecksum: checksum,
        diskTitle: "Spark Agent",
        diskDeclaredApiVersion: "1",
        diskArchitectures: ["amd64"],
        restartRequired: true,
        restartService: "agent-runtime",
      }];
      res.status(201).json({
        engineId: "spark-agent",
        displayName: "Spark Agent",
        marketId: "example:execution-engine-adapter:spark-agent",
        version,
        checksum,
        slot: { engineId: "spark-agent", active: null, next: null, pendingRemove: false },
        pendingStatus: loaded ? "pending_replace" : "pending_enable",
        restartRequired: true,
        restartService: "agent-runtime",
      });
    });
    runtimeApp.use(express.json());
    runtimeApp.get(RUNTIME_ENGINE_PLUGIN_PATHS.runtime, (_req, res) => {
      if (runtimeHung) return;
      if (!runtimeOnline) { res.status(503).json({ error: { code: "UNAVAILABLE", message: "offline" } }); return; }
      res.json({
        expectedApiVersion: 1,
        runtimeArchitecture: "amd64",
        builtInEngines: ["pi"],
        plugins: enginePlugins,
      });
    });
    runtimeApp.post(RUNTIME_ENGINE_PLUGIN_PATHS.uninstallPreflight, (req, res) => {
      runtimeUninstallPreflightCalls += 1;
      const { engineId } = req.body as { engineId: string };
      res.json({
        engineId,
        blockingRunCount: 0,
        historicalSessionCount: 1,
        issues: [],
        impacts: [{
          code: "ENGINE_PLUGIN_HISTORICAL_SESSIONS",
          message: "1 historical session",
          params: { engineId, historicalSessionCount: "1" },
        }],
      });
    });
    runtimeApp.post(RUNTIME_ENGINE_PLUGIN_PATHS.uninstall, (req, res) => {
      runtimeUninstallCalls += 1;
      const { engineId, expectedMarketId } = req.body as { engineId: string; expectedMarketId?: string };
      expect(expectedMarketId).toBe("example:execution-engine-adapter:spark-agent");
      enginePlugins = [{
        kind: "execution-engine-adapter",
        engineId,
        displayName: "Spark Agent",
        runtimeStatus: "loaded",
        loadedMarketId: expectedMarketId,
        loadedVersion: "1.0.0",
        loadedChecksum: v1.pack.manifest.checksum,
        declaredApiVersion: "1",
        expectedApiVersion: 1,
        architectures: ["amd64"],
        pendingStatus: "pending_remove",
        diskPresent: false,
        restartRequired: true,
        restartService: "agent-runtime",
      }];
      res.json({
        engineId,
        slot: { engineId, active: null, next: null, pendingRemove: true },
        pendingStatus: "pending_remove",
        restartRequired: true,
        restartService: "agent-runtime",
      });
    });

    runtimeServer = await new Promise<Server>(resolve => {
      const s = runtimeApp.listen(0, "127.0.0.1", () => resolve(s));
    });
    vi.stubEnv("AGENT_RUNTIME_URL", `http://127.0.0.1:${(runtimeServer.address() as AddressInfo).port}`);
    vi.stubEnv("AGENT_RUNTIME_SERVICE_TOKEN", "runtime-token");

    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string) => {
      if (endpoint === "/internal/product-storage/market-installations/access") {
        return { domainId: null, canRead: true, canChange: true, installations: dbInstallations };
      }
      if (endpoint === "/internal/product-storage/market-installations/list") {
        return { domainId: null, installations: dbInstallations };
      }
      if (endpoint.startsWith("/internal/product-storage/market-installations/") && endpoint.endsWith("/get")) {
        const id = endpoint.split("/")[4];
        const found = dbInstallations.find(item => item.instanceId === id);
        if (!found) throw new HttpError(404, "Not found", "MARKET_INSTANCE_NOT_FOUND");
        return found;
      }
      if (endpoint === "/internal/product-storage/market-installations/execution-engine-usage") {
        javaUsageCalls += 1;
        return { engineId: "spark-agent", agents: agentUsage };
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime) {
        return { expectedApiVersion: 1, plugins: [] };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.runtime) {
        return {
          expectedApiVersion: 1,
          builtInTypes: ["postgresql"],
          plugins: [{
            kind: "data-adapter",
            pluginId: "dm",
            runtimeStatus: "loaded",
            expectedApiVersion: 1,
            pendingStatus: "active",
            diskPresent: true,
            diskMarketId: "example:data-adapter:dm",
            diskVersion: "1.0.0",
            diskPlatformRange: "^5.0.0",
            diskSourceLevel: "public",
            diskChecksum: `sha256:${"c".repeat(64)}`,
            restartRequired: false,
          }],
        };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.uninstallPreflight) {
        return { pluginDir: "dm", providerTypes: ["dm"], issues: [], impacts: [] };
      }
      throw new Error(`Unexpected postStorage call (must never write market_installation): ${endpoint}`);
    });

    const tempRoot = await mkdtemp(join(tmpdir(), "ontoplato-market-engine-routes-"));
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
    wbServer = await new Promise<Server>(resolve => {
      const s = app.listen(0, "127.0.0.1", () => resolve(s));
    });
    const base = `http://127.0.0.1:${(wbServer.address() as AddressInfo).port}`;

    // 1. Install v1 via multipart apply
    const installForm = new FormData();
    installForm.set("request", JSON.stringify({
      operation: "install",
      artifact: { id: v1.pack.manifest.id, version: "1.0.0" },
    }));
    installForm.append("packages", new Blob([new Uint8Array(v1.bytes)]), "spark-agent-1.0.0.zip");
    const installRes = await fetch(`${base}/api/market/deployment/apply`, { method: "POST", body: installForm });
    expect(installRes.status).toBe(200);
    const installed = await installRes.json() as {
      completed: Array<{ installation: MarketInstallation; restartRequired: boolean; guidance: Record<string, unknown> }>;
    };
    expect(installed.completed[0]!.installation.instanceId).toBe(expectedInstanceId);
    expect(installed.completed[0]!.restartRequired).toBe(true);
    expect(installed.completed[0]!.guidance).toMatchObject({
      restartService: "agent-runtime",
      settingsPath: "Agent Builder → open the target agent → Model → Execution Engine",
    });

    // 2. Legacy DB execution-engine row is ignored on both listing and get (404)
    const staleRes = await fetch(`${base}/api/market/deployment/installations/${staleDbId}/uninstall-preflight`, {
      method: "POST",
    });
    expect(staleRes.status).toBe(404);

    // 3. GET /installations merges disk execution engine + Java plugin without fabricating acquisition
    const inv = marketInventorySchema.parse(await (await fetch(`${base}/api/market/deployment/installations`)).json());
    expect(inv.installations?.map(item => item.id)).toEqual([
      "example:data-adapter:dm",
      "example:execution-engine-adapter:spark-agent",
    ]);
    for (const item of inv.installations ?? []) {
      expect(item.acquisition).toBeUndefined();
    }
    expect(inv.pluginRuntime).toMatchObject({
      readable: true,
      executionEngineReadable: true,
      runtimeArchitecture: "amd64",
    });
    expect(inv.pluginRuntime?.plugins).toEqual(expect.arrayContaining([expect.objectContaining({
      kind: "execution-engine-adapter",
      pluginId: "spark-agent",
      instanceId: expectedInstanceId,
      pendingStatus: "pending_enable",
      diskArchitectures: ["amd64"],
      restartService: "agent-runtime",
    })]));

    // 3b. After superAdmin auth succeeds, when Java market endpoints are unavailable (503), healthy agent-runtime engines are preserved!
    mocks.postStorage.mockRejectedValueOnce(new HttpError(503, "data-engine restarting", "BACKEND_UNAVAILABLE"));
    const javaOutageRes = await fetch(`${base}/api/market/deployment/installations`);
    expect(javaOutageRes.status).toBe(200);
    const javaOutageInv = marketInventorySchema.parse(await javaOutageRes.json());
    expect(javaOutageInv.canRead).toBe(true);
    expect(javaOutageInv.canChange).toBe(false);
    expect(javaOutageInv.installations?.map(item => item.id)).toEqual(["example:execution-engine-adapter:spark-agent"]);
    expect(javaOutageInv.pluginRuntime).toMatchObject({
      readable: false,
      executionEngineReadable: true,
      runtimeArchitecture: "amd64",
    });
    expect(javaOutageInv.pluginRuntime?.error).toBeTruthy();
    expect(javaOutageInv.pluginRuntime?.plugins).toEqual([expect.objectContaining({
      kind: "execution-engine-adapter",
      pluginId: "spark-agent",
    })]);

    // 3c. When agent-runtime hangs, Java plugin operations resolve immediately without waiting on agent-runtime,
    // and deployment inventory returns Java plugins cleanly after the read timeout.
    runtimeHung = true;
    const dmInstanceId = diskPluginInstanceId("data-adapter", "dm", "example:data-adapter:dm");
    const javaOpStart = Date.now();
    const javaPreflightRes = await fetch(`${base}/api/market/deployment/installations/${dmInstanceId}/uninstall-preflight`, {
      method: "POST",
    });
    expect(javaPreflightRes.status).toBe(200);
    expect(Date.now() - javaOpStart).toBeLessThan(1000);

    setExecutionEngineRuntimeTimeoutMsForTest(50);
    const hungInvStart = Date.now();
    const hungInv = marketInventorySchema.parse(await (await fetch(`${base}/api/market/deployment/installations`)).json());
    expect(Date.now() - hungInvStart).toBeLessThan(2000);
    expect(hungInv.pluginRuntime?.readable).toBe(true);
    expect(hungInv.pluginRuntime?.executionEngineReadable).toBe(false);
    expect(hungInv.installations?.map(item => item.id)).toEqual(["example:data-adapter:dm"]);
    runtimeHung = false;
    setExecutionEngineRuntimeTimeoutMsForTest(DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS);

    // 4. Upgrade v1 -> v2 via multipart apply
    const upgradeForm = new FormData();
    upgradeForm.set("request", JSON.stringify({
      operation: "upgrade",
      instanceId: expectedInstanceId,
      artifact: { id: v2.pack.manifest.id, version: "1.1.0" },
    }));
    upgradeForm.append("packages", new Blob([new Uint8Array(v2.bytes)]), "spark-agent-1.1.0.zip");
    const upgradeRes = await fetch(`${base}/api/market/deployment/apply`, { method: "POST", body: upgradeForm });
    expect(upgradeRes.status).toBe(200);
    expect(seenOperations).toEqual(["preflight:install", "stage:install", "preflight:upgrade", "stage:upgrade"]);

    // 5. Uninstall blocked when an agent uses the engine — runs ONLY ONE dual-side preflight round
    agentUsage = [{ domainId: "dom-fin", domainName: "Finance", agentId: "ag-1", agentName: "FinBot" }];
    javaUsageCalls = 0;
    runtimeUninstallPreflightCalls = 0;
    runtimeUninstallCalls = 0;
    const blockedRes = await fetch(`${base}/api/market/deployment/installations/${expectedInstanceId}`, { method: "DELETE" });
    expect(blockedRes.status).toBe(409);
    const blockedBody = await blockedRes.json() as { details: { issues: Array<{ code: string; message: string }> } };
    expect(blockedBody.details.issues[0]!.code).toBe("ENGINE_PLUGIN_AGENT_IN_USE");
    expect(blockedBody.details.issues[0]!.message).toContain("FinBot");
    expect(javaUsageCalls).toBe(1);
    expect(runtimeUninstallPreflightCalls).toBe(1);
    expect(runtimeUninstallCalls).toBe(0);

    // 6. Once agent switches away, uninstall succeeds in ONE dual-side preflight round + ONE /uninstall call
    agentUsage = [];
    javaUsageCalls = 0;
    runtimeUninstallPreflightCalls = 0;
    runtimeUninstallCalls = 0;
    const delRes = await fetch(`${base}/api/market/deployment/installations/${expectedInstanceId}`, { method: "DELETE" });
    expect(delRes.status).toBe(200);
    expect(javaUsageCalls).toBe(1);
    expect(runtimeUninstallPreflightCalls).toBe(1);
    expect(runtimeUninstallCalls).toBe(1);
    expect(await delRes.json()).toMatchObject({
      instanceId: expectedInstanceId,
      restartRequired: true,
      guidance: expect.objectContaining({ restartService: "agent-runtime" }),
    });
    const invAfter = marketInventorySchema.parse(await (await fetch(`${base}/api/market/deployment/installations`)).json());
    expect(invAfter.installations?.map(item => item.id)).toEqual(["example:data-adapter:dm"]);
    expect(invAfter.pluginRuntime?.plugins).toEqual(expect.arrayContaining([expect.objectContaining({
      kind: "execution-engine-adapter",
      pluginId: "spark-agent",
      pendingStatus: "pending_remove",
      restartService: "agent-runtime",
    })]));

    // 7. When agent-runtime goes offline, Java runtime remains readable while executionEngineReadable degrades independently
    runtimeOnline = false;
    const invDegraded = marketInventorySchema.parse(await (await fetch(`${base}/api/market/deployment/installations`)).json());
    expect(invDegraded.pluginRuntime?.readable).toBe(true);
    expect(invDegraded.pluginRuntime?.executionEngineReadable).toBe(false);
    expect(invDegraded.pluginRuntime?.executionEngineError).toBeTruthy();
  });

  it("isolates offline file inspect and preflight to only the requested package kind without waiting on unrelated services", async () => {
    const buildJar = (manifestLines: string[], spiPath?: string, providerClass?: string) => {
      const zip = new AdmZip();
      zip.addFile("META-INF/MANIFEST.MF", Buffer.from(["Manifest-Version: 1.0", ...manifestLines, ""].join("\r\n")));
      if (spiPath && providerClass) {
        zip.addFile(spiPath, Buffer.from(`${providerClass}\n`));
        zip.addFile(`${providerClass.replaceAll(".", "/")}.class`, Buffer.from("CAFEBABE"));
      }
      return zip.toBuffer();
    };
    const identityJar = buildJar(
      ["OntoPlato-Identity-Api-Version: 1"],
      JAVA_IDENTITY_SPI_RESOURCE,
      "com.example.CasIdentityProvider",
    );
    const identityZip = createMarketPackage(
      new Map([["cas-1.0.0.jar", identityJar]]),
      {
        id: "example:identity-plugin:cas",
        kind: "identity-plugin",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "CAS",
        description: "CAS identity plugin",
        provides: ["redirect"],
        inputs: [],
        maintainer,
      },
      "public",
    );
    const adapterJar = buildJar(
      ["OntoPlato-Adapter-Api-Version: 1", "OntoPlato-Adapter-Types: dm"],
      JAVA_ADAPTER_SPI_RESOURCE,
      "com.example.DmAdapterProvider",
    );
    const adapterZip = createMarketPackage(
      new Map([["dm-1.0.0.jar", adapterJar]]),
      {
        id: "example:data-adapter:dm",
        kind: "data-adapter",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "DM Adapter",
        description: "DM data adapter",
        provides: ["dm"],
        inputs: [],
        maintainer,
      },
      "public",
    );
    const engine = buildEngineZip("spark-agent", "1.0.0");

    let runtimeHung = true;
    let engineRuntimeCalls = 0;
    let enginePreflightCalls = 0;
    const runtimeApp = express();
    runtimeApp.get(RUNTIME_ENGINE_PLUGIN_PATHS.runtime, (_req, res) => {
      engineRuntimeCalls += 1;
      if (runtimeHung) return;
      res.json({
        expectedApiVersion: 1,
        runtimeArchitecture: "amd64",
        builtInEngines: ["claude", "codex"],
        plugins: [{
          kind: "execution-engine-adapter",
          engineId: "spark-agent",
          displayName: "Spark Agent",
          runtimeStatus: "loaded",
          loadedMarketId: "example:execution-engine-adapter:spark-agent",
          loadedVersion: "1.0.0",
          loadedChecksum: engine.pack.manifest.checksum,
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          architectures: ["amd64"],
          pendingStatus: "active",
          diskPresent: true,
          diskMarketId: "example:execution-engine-adapter:spark-agent",
          diskVersion: "1.0.0",
          diskPlatformRange: "^5.0.0",
          diskSourceLevel: "public",
          diskChecksum: engine.pack.manifest.checksum,
          diskTitle: "Spark Agent",
          diskDeclaredApiVersion: "1",
          diskArchitectures: ["amd64"],
          restartRequired: false,
          restartService: "agent-runtime",
        }],
      });
    });
    runtimeApp.post(RUNTIME_ENGINE_PLUGIN_PATHS.preflight, (req, res) => {
      enginePreflightCalls += 1;
      res.json({
        engineId: "spark-agent",
        displayName: "Spark Agent",
        marketId: "example:execution-engine-adapter:spark-agent",
        version: String(req.query.expectedVersion),
        platformRange: "^5.0.0",
        sourceLevel: "public",
        checksum: String(req.query.expectedChecksum),
        title: "Spark Agent",
        declaredApiVersion: 1,
        expectedApiVersion: 1,
        architectures: ["amd64"],
        runtimeArchitecture: "amd64",
        issues: [],
        impacts: [],
      });
    });
    runtimeServer = await new Promise<Server>(resolve => {
      const s = runtimeApp.listen(0, "127.0.0.1", () => resolve(s));
    });
    vi.stubEnv("AGENT_RUNTIME_URL", `http://127.0.0.1:${(runtimeServer.address() as AddressInfo).port}`);
    vi.stubEnv("AGENT_RUNTIME_SERVICE_TOKEN", "runtime-token");

    const storageEndpoints: string[] = [];
    const identityInstanceId = diskPluginInstanceId("identity-plugin", "cas", "example:identity-plugin:cas");
    const adapterInstanceId = diskPluginInstanceId("data-adapter", "dm", "example:data-adapter:dm");
    const engineInstanceId = diskPluginInstanceId("execution-engine-adapter", "spark-agent", "example:execution-engine-adapter:spark-agent");
    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string) => {
      storageEndpoints.push(endpoint);
      if (endpoint === "/internal/product-storage/market-installations/access") {
        return { domainId: null, canRead: true, canChange: true, installations: [] };
      }
      if (endpoint === "/internal/product-storage/market-installations/list") {
        return { domainId: null, installations: [] };
      }
      if (endpoint.endsWith("/get")) {
        throw new HttpError(404, "Not found", "MARKET_INSTANCE_NOT_FOUND");
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime) {
        return {
          expectedApiVersion: 1,
          plugins: [{
            kind: "identity-plugin",
            pluginId: "cas",
            runtimeStatus: "loaded",
            expectedApiVersion: 1,
            pendingStatus: "active",
            diskPresent: true,
            diskMarketId: "example:identity-plugin:cas",
            diskVersion: "1.0.0",
            diskPlatformRange: "^5.0.0",
            diskSourceLevel: "public",
            diskChecksum: readMarketPackage(identityZip).manifest.checksum,
            restartRequired: false,
          }],
        };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.runtime) {
        return {
          expectedApiVersion: 1,
          builtInTypes: ["postgresql"],
          plugins: [{
            kind: "data-adapter",
            pluginId: "dm",
            runtimeStatus: "loaded",
            expectedApiVersion: 1,
            pendingStatus: "active",
            diskPresent: true,
            diskMarketId: "example:data-adapter:dm",
            diskVersion: "1.0.0",
            diskPlatformRange: "^5.0.0",
            diskSourceLevel: "public",
            diskChecksum: readMarketPackage(adapterZip).manifest.checksum,
            restartRequired: false,
          }],
        };
      }
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.preflight) {
        return {
          pluginId: "cas",
          jarName: "cas-1.0.0.jar",
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          providerClasses: ["com.example.CasIdentityProvider"],
          configuredInYaml: false,
          configuredCapabilities: [],
          issues: [],
          impacts: [],
        };
      }
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.preflight) {
        return {
          pluginDir: "dm",
          jarName: "dm-1.0.0.jar",
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          providerTypes: ["dm"],
          issues: [],
          impacts: [],
        };
      }
      throw new Error(`Unexpected postStorage endpoint: ${endpoint}`);
    });

    const tempRoot = await mkdtemp(join(tmpdir(), "ontoplato-market-offline-isolation-"));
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
    app.use("/api/market/deployment", createDeploymentMarketRouter({
      fetch: async () => {
        throw new Error("Offline file preflight must never fetch remote market catalogs");
      },
    }));
    app.use((err: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
      const status = err instanceof HttpError ? err.status : 500;
      const message = err instanceof Error ? err.message : String(err);
      res.status(status).json({ success: false, error: { message } });
    });
    wbServer = await new Promise<Server>(resolve => {
      const s = app.listen(0, "127.0.0.1", () => resolve(s));
    });
    const base = `http://127.0.0.1:${(wbServer.address() as AddressInfo).port}`;

    const postPreflight = async (request: Record<string, unknown>, zipBytes: Buffer, filename: string) => {
      const form = new FormData();
      form.set("request", JSON.stringify(request));
      form.append("packages", new Blob([new Uint8Array(zipBytes)]), filename);
      return fetch(`${base}/api/market/deployment/preflight`, { method: "POST", body: form });
    };

    // 0. /inspect resolves fast while agent-runtime is hung without touching disk plugins or remote catalogs.
    storageEndpoints.length = 0;
    const inspectForm = new FormData();
    inspectForm.append("packages", new Blob([new Uint8Array(identityZip)]), "cas-1.0.0.zip");
    const inspectStart = Date.now();
    const inspectRes = await fetch(`${base}/api/market/deployment/inspect`, { method: "POST", body: inspectForm });
    expect(inspectRes.status).toBe(200);
    expect(Date.now() - inspectStart).toBeLessThan(1000);
    expect(engineRuntimeCalls).toBe(0);
    expect(storageEndpoints).toEqual(["/internal/product-storage/market-installations/access"]);

    // 0. GET /sources returns canChange quickly without waiting on hung agent-runtime or disk plugin runtimes.
    storageEndpoints.length = 0;
    const sourcesStart = Date.now();
    const sourcesRes = await fetch(`${base}/api/market/deployment/sources`);
    expect(sourcesRes.status).toBe(200);
    expect(await sourcesRes.json()).toMatchObject({ canChange: true });
    expect(Date.now() - sourcesStart).toBeLessThan(1000);
    expect(engineRuntimeCalls).toBe(0);
    expect(storageEndpoints).not.toContain(JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime);
    expect(storageEndpoints).not.toContain(JAVA_DATA_ADAPTER_MARKET_PATHS.runtime);

    // 1. identity-plugin install & upgrade preflight resolve fast while agent-runtime is hung,
    // touching only identity-plugin endpoints (never agent-runtime, data-adapter, or DB list/get).
    for (const req of [
      { operation: "install", artifact: { id: "example:identity-plugin:cas", version: "1.0.0" } },
      { operation: "upgrade", instanceId: identityInstanceId, artifact: { id: "example:identity-plugin:cas", version: "1.0.0" } },
    ]) {
      storageEndpoints.length = 0;
      const started = Date.now();
      const res = await postPreflight(req, identityZip, "cas-1.0.0.zip");
      expect(res.status).toBe(200);
      expect(Date.now() - started).toBeLessThan(1000);
      expect(engineRuntimeCalls).toBe(0);
      expect(storageEndpoints).not.toContain(JAVA_DATA_ADAPTER_MARKET_PATHS.runtime);
      expect(storageEndpoints).not.toContain("/internal/product-storage/market-installations/list");
      expect(storageEndpoints.some(ep => ep.endsWith("/get"))).toBe(false);
    }

    // 2. data-adapter install & upgrade preflight resolve fast while agent-runtime is hung,
    // touching only data-adapter endpoints (never agent-runtime, identity-plugin, or DB list/get).
    for (const req of [
      { operation: "install", artifact: { id: "example:data-adapter:dm", version: "1.0.0" } },
      { operation: "upgrade", instanceId: adapterInstanceId, artifact: { id: "example:data-adapter:dm", version: "1.0.0" } },
    ]) {
      storageEndpoints.length = 0;
      const started = Date.now();
      const res = await postPreflight(req, adapterZip, "dm-1.0.0.zip");
      expect(res.status).toBe(200);
      expect(Date.now() - started).toBeLessThan(1000);
      expect(engineRuntimeCalls).toBe(0);
      expect(storageEndpoints).not.toContain(JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime);
      expect(storageEndpoints).not.toContain("/internal/product-storage/market-installations/list");
      expect(storageEndpoints.some(ep => ep.endsWith("/get"))).toBe(false);
    }

    // 3. component-package missing upgrade target returns 404 immediately without querying disk plugins or hung agent-runtime.
    storageEndpoints.length = 0;
    const compZip = createMarketPackage(
      new Map([
        ["package.json", Buffer.from(JSON.stringify({ name: "charts", version: "1.0.0" }))],
        ["index.js", Buffer.from("export default {};\n")],
      ]),
      {
        id: "example:component-package:charts",
        kind: "component-package",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "Charts",
        description: "Charts",
        provides: [],
        inputs: [],
        maintainer,
      },
      "public",
    );
    const compStart = Date.now();
    const compRes = await postPreflight(
      { operation: "upgrade", instanceId: "00000000-4000-8000-8000-000000000099", artifact: { id: "example:component-package:charts", version: "1.0.0" } },
      compZip,
      "charts-1.0.0.zip",
    );
    expect(compRes.status).toBe(404);
    expect(Date.now() - compStart).toBeLessThan(1000);
    expect(engineRuntimeCalls).toBe(0);
    expect(storageEndpoints).not.toContain(JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime);
    expect(storageEndpoints).not.toContain(JAVA_DATA_ADAPTER_MARKET_PATHS.runtime);

    // 4. execution-engine-adapter install & upgrade preflight query agent-runtime only
    // (never Java plugin runtime endpoints or DB list/get).
    runtimeHung = false;
    for (const req of [
      { operation: "install", artifact: { id: "example:execution-engine-adapter:spark-agent", version: "1.0.0" } },
      { operation: "upgrade", instanceId: engineInstanceId, artifact: { id: "example:execution-engine-adapter:spark-agent", version: "1.0.0" } },
    ]) {
      storageEndpoints.length = 0;
      const beforeRuntime = engineRuntimeCalls;
      const beforePreflight = enginePreflightCalls;
      const res = await postPreflight(req, engine.bytes, "spark-agent-1.0.0.zip");
      expect(res.status).toBe(200);
      expect(engineRuntimeCalls).toBe(beforeRuntime + 1);
      expect(enginePreflightCalls).toBe(beforePreflight + 1);
      expect(storageEndpoints).not.toContain(JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime);
      expect(storageEndpoints).not.toContain(JAVA_DATA_ADAPTER_MARKET_PATHS.runtime);
      expect(storageEndpoints).not.toContain("/internal/product-storage/market-installations/list");
      expect(storageEndpoints.some(ep => ep.endsWith("/get"))).toBe(false);
    }
  });
});
