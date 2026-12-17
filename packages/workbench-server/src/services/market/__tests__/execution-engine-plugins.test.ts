import { chmod, mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import AdmZip from "adm-zip";
import express from "express";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES,
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  EXECUTION_ENGINE_ADAPTER_API_VERSION,
  RUNTIME_ENGINE_PLUGIN_PATHS,
} from "@ontomato/contracts/execution-engine-plugins";
import {
  JAVA_DATA_ADAPTER_MARKET_PATHS,
  JAVA_IDENTITY_PLUGIN_MARKET_PATHS,
} from "@ontomato/contracts/java-plugins";
import type { MarketArchitecture, MarketInstallation } from "@ontomato/contracts/market";
import { marketCatalogMessages } from "../../../i18n/locales/market-catalog";
import { HttpError } from "../../../utils/errors";
import { diskPluginInstanceId } from "../disk-plugin-id";
import {
  DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS,
  DEFAULT_EXECUTION_ENGINE_TRANSFER_TIMEOUT_MS,
  executionEngineMarketOwner,
  readDeploymentPluginRuntimes,
  readExecutionEngineDiskAndRuntime,
  setExecutionEngineRuntimeTimeoutMsForTest,
  synthesizeDiskExecutionEngineInstallation,
} from "../execution-engine-owner";
import { EXECUTION_ENGINE_API_VERSION, inspectExecutionEnginePackage } from "../execution-engine-package";
import { MarketInstaller } from "../installer";
import { inventoryRow } from "../panel-rows";
import {
  createMarketPackage,
  readMarketArchiveWithModes,
  readMarketPackage,
  readMarketPackageAsync,
  type MarketIndex,
} from "../manifest";
import { stageMarketSource } from "../publishing";
import { marketArchives, marketArchivesAsync } from "../use-cases";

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
const superCredentials = { token: "super-token", locale: "en" };
const deploymentActor = {
  userId: "superAdmin",
  credentials: superCredentials,
  scope: { kind: "deployment" as const },
};

function buildEngineMarketZip(options: {
  engineId?: string;
  marketId?: string;
  version?: string;
  apiVersion?: number;
  displayName?: string;
  architectures?: MarketArchitecture[];
  platformRange?: string;
  provides?: string[];
  inputs?: unknown[];
  extraFiles?: Record<string, { bytes: Buffer; executable?: boolean }>;
  omitEntry?: boolean;
  omitDeclaration?: boolean;
} = {}) {
  const engineId = options.engineId ?? "spark-agent";
  const version = options.version ?? "1.0.0";
  const displayName = options.displayName ?? "Spark Agent";
  const marketId = options.marketId ?? `example:execution-engine-adapter:${engineId}`;
  const files = new Map<string, Uint8Array>();
  const executablePaths = new Set<string>();
  if (!options.omitDeclaration) {
    files.set(
      ENGINE_PLUGIN_DECLARATION_PATH,
      Buffer.from(JSON.stringify({
        apiVersion: options.apiVersion ?? 1,
        engineId,
        displayName,
        ...(options.architectures ? { architectures: options.architectures } : {}),
      }, null, 2)),
    );
  }
  if (!options.omitEntry) {
    files.set(
      ENGINE_PLUGIN_ENTRY_PATH,
      Buffer.from("throw new Error('Static validation MUST NEVER execute payload/index.mjs');\n"),
    );
  }
  for (const [filePath, entry] of Object.entries(options.extraFiles ?? {})) {
    files.set(filePath, entry.bytes);
    if (entry.executable) executablePaths.add(filePath);
  }
  const bytes = createMarketPackage(
    files,
    {
      id: marketId,
      kind: "execution-engine-adapter",
      version,
      platformRange: options.platformRange ?? "^5.0.0",
      title: displayName,
      description: "External execution engine adapter",
      provides: options.provides ?? [engineId],
      inputs: options.inputs ?? [],
      maintainer,
    },
    "public",
    "",
    executablePaths,
  );
  return { bytes, pack: readMarketPackage(bytes), engineId, marketId };
}

describe("Execution engine adapter static validation, staging, disk-truth owner, and dual-service runtime", () => {
  const tempDirs: string[] = [];
  let runtimeServer: Server | undefined;

  beforeEach(() => {
    mocks.postStorage.mockReset();
    vi.unstubAllEnvs();
  });

  afterEach(async () => {
    setExecutionEngineRuntimeTimeoutMsForTest(DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS);
    vi.unstubAllEnvs();
    if (runtimeServer) {
      await new Promise<void>(resolve => runtimeServer!.close(() => resolve()));
      runtimeServer = undefined;
    }
    while (tempDirs.length) {
      await rm(tempDirs.pop()!, { recursive: true, force: true });
    }
  });

  async function makeTempDir(): Promise<string> {
    const dir = await mkdtemp(join(tmpdir(), "ontoplato-engine-plugins-"));
    tempDirs.push(dir);
    return dir;
  }

  async function startFakeRuntime(app: express.Express, token = "runtime-service-token"): Promise<string> {
    runtimeServer = await new Promise<Server>(resolve => {
      const s = app.listen(0, "127.0.0.1", () => resolve(s));
    });
    const url = `http://127.0.0.1:${(runtimeServer.address() as AddressInfo).port}`;
    vi.stubEnv("AGENT_RUNTIME_URL", url);
    vi.stubEnv("AGENT_RUNTIME_SERVICE_TOKEN", token);
    return url;
  }

  it("validates execution-engine-adapter archives strictly offline without executing payload scripts", async () => {
    const valid = buildEngineMarketZip({
      architectures: ["amd64", "arm64"],
      extraFiles: { "payload/bin/runner": { bytes: Buffer.from("#!/bin/sh\n"), executable: true } },
    });
    const inspected = inspectExecutionEnginePackage(valid.pack);
    expect(inspected).toMatchObject({
      engineId: "spark-agent",
      displayName: "Spark Agent",
      apiVersion: 1,
      declaredApiVersion: "1",
      expectedApiVersion: 1,
      apiCompatible: true,
      architectures: ["amd64", "arm64"],
    });
    expect(valid.pack.archiveBytes).toBeInstanceOf(Buffer);
    expect(readMarketArchiveWithModes(valid.bytes).executablePaths.has("payload/bin/runner")).toBe(true);

    // Reject provides mismatch
    const badProvides = buildEngineMarketZip({ provides: ["other-engine"] });
    expect(() => inspectExecutionEnginePackage(badProvides.pack)).toThrow(/must strictly equal \[spark-agent\]/);

    // Reject non-empty inputs
    const withInputs = buildEngineMarketZip({
      inputs: [{
        type: "site",
        key: "endpoint",
        title: "Endpoint",
        required: true,
        inputType: "TEXT",
        constraints: {},
        usePoints: ["adapter"],
      }],
    });
    expect(() => inspectExecutionEnginePackage(withInputs.pack)).toThrow(/cannot declare market inputs/);

    // Reject missing payload/adapter.json or payload/index.mjs
    const noDecl = buildEngineMarketZip({ omitDeclaration: true });
    expect(() => inspectExecutionEnginePackage(noDecl.pack)).toThrow(/Missing required payload\/adapter\.json/);
    const noEntry = buildEngineMarketZip({ omitEntry: true });
    expect(() => inspectExecutionEnginePackage(noEntry.pack)).toThrow(/Missing required payload\/index\.mjs/);

    // Reject AppleDouble metadata files
    const appleDouble = buildEngineMarketZip({
      extraFiles: { "payload/._adapter.json": { bytes: Buffer.from("junk") } },
    });
    expect(() => inspectExecutionEnginePackage(appleDouble.pack)).toThrow(/AppleDouble/);

    // Reject incompatible API version (shared single SPI constant with contracts)
    expect(EXECUTION_ENGINE_API_VERSION).toBe(EXECUTION_ENGINE_ADAPTER_API_VERSION);
    const apiV2 = buildEngineMarketZip({ apiVersion: 2 });
    expect(() => inspectExecutionEnginePackage(apiV2.pack)).toThrow(/Incompatible execution engine API version/);
    expect(inspectExecutionEnginePackage(apiV2.pack, { checkApiCompatibility: false }).apiCompatible).toBe(false);

    // Reject valid JSON payload/adapter.json exceeding shared 1 MiB limit (ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES)
    const oversizedJson = `${" ".repeat(ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES + 16)}${JSON.stringify({
      apiVersion: EXECUTION_ENGINE_ADAPTER_API_VERSION,
      engineId: "spark-agent",
      displayName: "Spark Agent",
    })}`;
    const oversizedPack = buildEngineMarketZip({
      omitDeclaration: true,
      extraFiles: { [ENGINE_PLUGIN_DECLARATION_PATH]: { bytes: Buffer.from(oversizedJson) } },
    });
    expect(() => inspectExecutionEnginePackage(oversizedPack.pack)).toThrow(/exceeds the .*byte limit/);

    // Accept valid ontoplato-market.json larger than 1 MiB (parity with agent-runtime zip.ts 768 MiB extracted cap)
    const largeManifestBytes = createMarketPackage(
      new Map<string, Uint8Array>([
        [ENGINE_PLUGIN_DECLARATION_PATH, Buffer.from(JSON.stringify({
          apiVersion: EXECUTION_ENGINE_ADAPTER_API_VERSION,
          engineId: "large-manifest",
          displayName: "Large Manifest",
        }))],
        [ENGINE_PLUGIN_ENTRY_PATH, Buffer.from("export default () => ({});\n")],
      ]),
      {
        id: "example:execution-engine-adapter:large-manifest",
        kind: "execution-engine-adapter",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "Large Manifest",
        description: "d".repeat(ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES + 32),
        provides: ["large-manifest"],
        inputs: [],
        maintainer,
      },
      "public",
    );
    const largeManifestPack = readMarketPackage(largeManifestBytes);
    expect(inspectExecutionEnginePackage(largeManifestPack).engineId).toBe("large-manifest");

    // Large binaries (> 1 MiB) in execution-engine-adapter packages are checksum-verified without retaining full
    // decompressed buffers in pack.files, while preserving archiveBytes and small metadata files.
    const largeBinary = Buffer.alloc(1024 * 1024 + 4096, 0x7f);
    const largeBinaryBytes = createMarketPackage(
      new Map<string, Uint8Array>([
        [ENGINE_PLUGIN_DECLARATION_PATH, Buffer.from(JSON.stringify({
          apiVersion: EXECUTION_ENGINE_ADAPTER_API_VERSION,
          engineId: "big-binary-engine",
          displayName: "Big Binary Engine",
          architectures: ["amd64", "arm64"],
        }))],
        [ENGINE_PLUGIN_ENTRY_PATH, Buffer.from("export default () => ({});\n")],
        ["payload/bin/engine", largeBinary],
      ]),
      {
        id: "example:execution-engine-adapter:big-binary-engine",
        kind: "execution-engine-adapter",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "Big Binary Engine",
        description: "Verifies low-memory execution engine reading",
        provides: ["big-binary-engine"],
        inputs: [],
        maintainer,
      },
      "public",
      "",
      new Set(["payload/bin/engine"]),
    );
    const largeBinaryPack = readMarketPackage(largeBinaryBytes);
    expect(largeBinaryPack.archiveBytes).toBe(largeBinaryBytes);
    expect(largeBinaryPack.files.get("payload/bin/engine")?.byteLength).toBe(0);
    expect(largeBinaryPack.fileSizes?.get("payload/bin/engine")).toBe(largeBinary.byteLength);
    expect(largeBinaryPack.files.get(ENGINE_PLUGIN_DECLARATION_PATH)?.byteLength).toBeGreaterThan(0);
    expect(largeBinaryPack.files.get(ENGINE_PLUGIN_ENTRY_PATH)?.byteLength).toBeGreaterThan(0);
    expect(inspectExecutionEnginePackage(largeBinaryPack)).toMatchObject({
      engineId: "big-binary-engine",
      files: ["payload/adapter.json", "payload/bin/engine", "payload/index.mjs"],
    });

    // Both direct upload and outer offline bundle upload preserve low-memory reading through marketArchives() & marketArchivesAsync().
    const [directPack] = marketArchives([largeBinaryBytes]);
    expect(directPack!.files.get("payload/bin/engine")?.byteLength).toBe(0);
    expect(directPack!.archiveBytes).toBe(largeBinaryBytes);
    const [directAsyncPack] = await marketArchivesAsync([largeBinaryBytes]);
    expect(directAsyncPack!.files.get("payload/bin/engine")?.byteLength).toBe(0);
    expect(directAsyncPack!.fileSizes?.get("payload/bin/engine")).toBe(largeBinary.byteLength);
    expect(directAsyncPack!.archiveBytes).toBe(largeBinaryBytes);
    expect(inspectExecutionEnginePackage(directAsyncPack!).engineId).toBe("big-binary-engine");

    const outerBundle = new AdmZip();
    outerBundle.addFile("01-big-binary-engine-1.0.0.zip", largeBinaryBytes);
    const outerBundleBytes = outerBundle.toBuffer();
    const [bundledPack] = marketArchives([outerBundleBytes]);
    expect(bundledPack!.files.get("payload/bin/engine")?.byteLength).toBe(0);
    expect(bundledPack!.archiveBytes?.byteLength).toBe(largeBinaryBytes.byteLength);
    const [bundledAsyncPack] = await marketArchivesAsync([outerBundleBytes]);
    expect(bundledAsyncPack!.files.get("payload/bin/engine")?.byteLength).toBe(0);
    expect(bundledAsyncPack!.archiveBytes?.byteLength).toBe(largeBinaryBytes.byteLength);

    // Tampering a single byte inside a > 1 MiB binary must still be rejected by payload checksum verification (sync & async).
    const tamperedZip = new AdmZip(largeBinaryBytes);
    const tamperedBinary = Buffer.from(largeBinary);
    tamperedBinary[tamperedBinary.byteLength - 1] = 0x00;
    tamperedZip.updateFile("payload/bin/engine", tamperedBinary);
    const tamperedBytes = tamperedZip.toBuffer();
    expect(() => readMarketPackage(tamperedBytes)).toThrow(/checksum/u);
    await expect(readMarketPackageAsync(tamperedBytes)).rejects.toThrow(/checksum/u);

    expect(DEFAULT_EXECUTION_ENGINE_TRANSFER_TIMEOUT_MS).toBe(300_000);
    expect(DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS).toBe(10_000);

    // Reject symlink ZIP entry via readMarketArchiveWithModes
    const symlinkZip = new AdmZip();
    symlinkZip.addFile("payload/link", Buffer.from("/etc/passwd"));
    symlinkZip.getEntries()[0]!.attr = ((0o120777 << 16) >>> 0);
    expect(() => readMarketArchiveWithModes(symlinkZip.toBuffer())).toThrow(/Invalid ZIP entry/);
  });

  it("stages execution-engine-adapter packages preserving +x bits and rejects invalid SPI", async () => {
    const root = await makeTempDir();
    const emptyPublic: MarketIndex = { source: "public", entries: [] };

    const pkgDir = join(root, "engines", "spark-agent-1.0.0");
    const payloadDir = join(pkgDir, "payload");
    const binDir = join(payloadDir, "bin");
    await mkdir(binDir, { recursive: true });
    await writeFile(join(pkgDir, "market.json"), JSON.stringify({
      id: "example:execution-engine-adapter:spark-agent",
      kind: "execution-engine-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Spark Agent",
      description: "External execution engine adapter",
      provides: ["spark-agent"],
      inputs: [],
      maintainer,
    }, null, 2));
    await writeFile(join(payloadDir, "adapter.json"), JSON.stringify({
      apiVersion: 1,
      engineId: "spark-agent",
      displayName: "Spark Agent",
      architectures: ["amd64"],
    }, null, 2));
    await writeFile(join(payloadDir, "index.mjs"), "export default () => ({});\n");
    const binPath = join(binDir, "spark-cli");
    await writeFile(binPath, "#!/bin/sh\necho ok\n");
    await chmod(binPath, 0o755);

    const staged = await stageMarketSource({
      source: "public",
      packagesDir: root,
      previous: emptyPublic,
      changes: { maintainers: [], archive: [] },
      platformVersion: "5.1.0-dev",
    });
    expect(staged.hasChanges).toBe(true);
    expect(staged.artifacts).toHaveLength(1);
    const artifact = staged.artifacts[0]!;
    const { executablePaths } = readMarketArchiveWithModes(artifact.bytes);
    expect(executablePaths.has("payload/bin/spark-cli")).toBe(true);
    expect(executablePaths.has("payload/adapter.json")).toBe(false);
    const reparsed = readMarketPackage(artifact.bytes);
    expect(reparsed.archiveBytes).toBeInstanceOf(Buffer);
    expect(inspectExecutionEnginePackage(reparsed).engineId).toBe("spark-agent");

    // Reject SPI v2 during stageMarketSource
    const badRoot = await makeTempDir();
    const badDir = join(badRoot, "bad-engine");
    const badPayload = join(badDir, "payload");
    await mkdir(badPayload, { recursive: true });
    await writeFile(join(badDir, "market.json"), JSON.stringify({
      id: "example:execution-engine-adapter:bad-engine",
      kind: "execution-engine-adapter",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Bad Engine",
      description: "Incompatible SPI v2",
      provides: ["bad-engine"],
      inputs: [],
      maintainer,
    }, null, 2));
    await writeFile(join(badPayload, "adapter.json"), JSON.stringify({
      apiVersion: 2,
      engineId: "bad-engine",
      displayName: "Bad Engine",
    }));
    await writeFile(join(badPayload, "index.mjs"), "export default () => ({});\n");
    await expect(stageMarketSource({
      source: "public",
      packagesDir: badRoot,
      previous: emptyPublic,
      changes: { maintainers: [], archive: [] },
      platformVersion: "5.1.0-dev",
    })).rejects.toThrow(/Incompatible execution engine API version/);
  });

  it("synthesizes disk installations strictly and rejects partial or invalid SemVer disk metadata", () => {
    const checksum = `sha256:${"a".repeat(64)}`;
    const synthesized = synthesizeDiskExecutionEngineInstallation({
      kind: "execution-engine-adapter",
      engineId: "spark-agent",
      displayName: "Spark Agent",
      runtimeStatus: "loaded",
      expectedApiVersion: 1,
      pendingStatus: "active",
      diskPresent: true,
      diskMarketId: "example:execution-engine-adapter:spark-agent",
      diskVersion: "1.2.0",
      diskPlatformRange: "^5.0.0",
      diskSourceLevel: "public",
      diskChecksum: checksum,
      diskTitle: "Spark Agent",
      diskDeclaredApiVersion: "1",
      diskArchitectures: ["amd64"],
      restartRequired: false,
      restartService: "agent-runtime",
    });
    expect(synthesized).toEqual({
      instanceId: diskPluginInstanceId(
        "execution-engine-adapter",
        "spark-agent",
        "example:execution-engine-adapter:spark-agent",
      ),
      id: "example:execution-engine-adapter:spark-agent",
      title: "Spark Agent",
      version: "1.2.0",
      platformRange: "^5.0.0",
      checksum,
      sourceLevel: "public",
      scope: { kind: "deployment" },
      inputs: {},
      products: [{ kind: "execution-engine-adapter", id: "spark-agent", version: "1.2.0", ownership: "installed" }],
      grants: [],
    });
    expect(Object.hasOwn(synthesized!, "acquisition")).toBe(false);
    // Panel row builder safely handles omitted acquisition without fabricating a label.
    const row = inventoryRow(synthesized!, true, new Map(), "en");
    expect(row.fields.acquisition).toBeUndefined();
    expect(row.valueLabels?.acquisition).toBeUndefined();

    // Reject missing fields, non-canonical SemVer, or invalid platformRange
    expect(synthesizeDiskExecutionEngineInstallation({
      kind: "execution-engine-adapter",
      engineId: "bad-ver",
      runtimeStatus: "not_found",
      expectedApiVersion: 1,
      pendingStatus: "pending_enable",
      diskPresent: true,
      diskMarketId: "example:execution-engine-adapter:bad-ver",
      diskVersion: "v1.0.0",
      diskPlatformRange: "^5.0.0",
      diskSourceLevel: "public",
      diskChecksum: checksum,
      restartRequired: true,
      restartService: "agent-runtime",
    })).toBeUndefined();
    expect(synthesizeDiskExecutionEngineInstallation({
      kind: "execution-engine-adapter",
      engineId: "bad-range",
      runtimeStatus: "not_found",
      expectedApiVersion: 1,
      pendingStatus: "pending_enable",
      diskPresent: true,
      diskMarketId: "example:execution-engine-adapter:bad-range",
      diskVersion: "1.0.0",
      diskPlatformRange: "not-a-range",
      diskSourceLevel: "public",
      diskChecksum: checksum,
      restartRequired: true,
      restartService: "agent-runtime",
    })).toBeUndefined();
  });

  it("streams binary ZIPs to agent-runtime, enforces uninstall safety in parallel, and localizes zh-CN without English passthrough", async () => {
    const pkg = buildEngineMarketZip({ architectures: ["amd64"] });
    const receivedPreflight: Array<{ contentType: string; query: Record<string, string>; bytes: number; auth: string }> = [];
    const receivedStage: Array<{ contentType: string; query: Record<string, string>; bytes: number }> = [];
    const receivedUninstall: Array<{ engineId: string; expectedMarketId?: string }> = [];
    let blockingRunCount = 0;
    let historicalSessionCount = 2;
    let uninstallRestartRequired = true;

    const app = express();
    app.post(RUNTIME_ENGINE_PLUGIN_PATHS.preflight, (req, res) => {
      const chunks: Buffer[] = [];
      req.on("data", chunk => chunks.push(Buffer.from(chunk)));
      req.on("end", () => {
        receivedPreflight.push({
          contentType: req.header("content-type") ?? "",
          query: req.query as Record<string, string>,
          bytes: Buffer.concat(chunks).byteLength,
          auth: req.header("authorization") ?? "",
        });
        res.json({
          engineId: pkg.engineId,
          displayName: "Spark Agent",
          marketId: pkg.marketId,
          version: "1.0.0",
          platformRange: "^5.0.0",
          sourceLevel: "public",
          checksum: pkg.pack.manifest.checksum,
          title: "Spark Agent",
          declaredApiVersion: 1,
          expectedApiVersion: 1,
          architectures: ["amd64"],
          runtimeArchitecture: "amd64",
          issues: [],
          impacts: [{
            code: "ENGINE_PLUGIN_RESTART_REQUIRED",
            message: "Restart agent-runtime to enable execution engine \"spark-agent\" (1.0.0).",
            params: { engineId: pkg.engineId, version: "1.0.0", restartService: "agent-runtime" },
          }],
        });
      });
    });
    app.post(RUNTIME_ENGINE_PLUGIN_PATHS.stage, (req, res) => {
      const chunks: Buffer[] = [];
      req.on("data", chunk => chunks.push(Buffer.from(chunk)));
      req.on("end", () => {
        receivedStage.push({
          contentType: req.header("content-type") ?? "",
          query: req.query as Record<string, string>,
          bytes: Buffer.concat(chunks).byteLength,
        });
        res.status(201).json({
          engineId: pkg.engineId,
          displayName: "Spark Agent",
          marketId: pkg.marketId,
          version: "1.0.0",
          checksum: pkg.pack.manifest.checksum,
          slot: { engineId: pkg.engineId, active: null, next: null, pendingRemove: false },
          pendingStatus: "pending_enable",
          restartRequired: true,
          restartService: "agent-runtime",
        });
      });
    });
    let uninstallPreflightCalls = 0;
    app.use(express.json());
    app.post(RUNTIME_ENGINE_PLUGIN_PATHS.uninstallPreflight, (req, res) => {
      uninstallPreflightCalls += 1;
      const { engineId } = req.body as { engineId: string };
      res.json({
        engineId,
        blockingRunCount,
        historicalSessionCount,
        issues: blockingRunCount > 0 ? [{
          code: "ENGINE_PLUGIN_IN_USE",
          message: `Execution engine "${engineId}" has ${blockingRunCount} active or queued run(s)`,
          params: { engineId, blockingRunCount: String(blockingRunCount) },
        }] : [],
        impacts: [
          ...(historicalSessionCount > 0 ? [{
            code: "ENGINE_PLUGIN_HISTORICAL_SESSIONS",
            message: `${historicalSessionCount} historical session(s) used execution engine "${engineId}".`,
            params: { engineId, historicalSessionCount: String(historicalSessionCount) },
          }] : []),
          uninstallRestartRequired
            ? {
              code: "ENGINE_PLUGIN_RESTART_REQUIRED",
              message: `Execution engine "${engineId}" will be hidden immediately and removed on the next agent-runtime restart.`,
              params: { engineId, restartService: "agent-runtime" },
            }
            : {
              code: "ENGINE_PLUGIN_IMMEDIATE_REMOVE",
              message: `Staged execution engine "${engineId}" is not loaded in this process and will be removed immediately.`,
              params: { engineId },
            },
        ],
      });
    });
    app.post(RUNTIME_ENGINE_PLUGIN_PATHS.uninstall, (req, res) => {
      const body = req.body as { engineId: string; expectedMarketId?: string };
      receivedUninstall.push(body);
      res.json({
        engineId: body.engineId,
        slot: null,
        pendingStatus: uninstallRestartRequired ? "pending_remove" : null,
        restartRequired: uninstallRestartRequired,
        restartService: "agent-runtime",
      });
    });
    await startFakeRuntime(app);

    // Deployment-only scope enforced
    await expect(executionEngineMarketOwner.preflight({
      actor: { ...deploymentActor, scope: { kind: "domain", domainId: "domain-a" } },
      package: pkg.pack,
      choices: {},
      available: [pkg.pack.manifest],
    })).rejects.toMatchObject({ status: 422, code: "MARKET_SCOPE_UNSUPPORTED" });
    expect(executionEngineMarketOwner.recording).toBe("disk");

    // Preflight + stage binary ZIP in zh-CN
    const zhActor = { ...deploymentActor, credentials: { token: "super-token", locale: "zh-CN" } };
    // Reject packages without original ZIP archiveBytes (no re-packing fallback that loses +x bits)
    const { archiveBytes: _discarded, ...packWithoutArchive } = pkg.pack;
    await expect(executionEngineMarketOwner.preflight({
      actor: zhActor,
      package: packWithoutArchive,
      choices: {},
      available: [pkg.pack.manifest],
    })).rejects.toMatchObject({ status: 400, code: "MARKET_PACKAGE_INVALID" });

    // Confirm zero-copy Uint8Array view is passed to fetch (shares exact backing ArrayBuffer)
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const preflight = await executionEngineMarketOwner.preflight({
      actor: zhActor,
      package: pkg.pack,
      choices: {},
      available: [pkg.pack.manifest],
    });
    const sentBody = fetchSpy.mock.calls[0]?.[1]?.body;
    expect(sentBody).toBeInstanceOf(Uint8Array);
    expect((sentBody as Uint8Array).buffer).toBe(pkg.pack.archiveBytes!.buffer);
    fetchSpy.mockRestore();
    expect(receivedPreflight).toHaveLength(1);
    expect(receivedPreflight[0]).toMatchObject({
      contentType: "application/zip",
      bytes: pkg.bytes.byteLength,
      auth: "Bearer runtime-service-token",
      query: {
        operation: "install",
        expectedMarketId: pkg.marketId,
        expectedVersion: "1.0.0",
        expectedChecksum: pkg.pack.manifest.checksum,
        expectedEngineId: pkg.engineId,
      },
    });
    expect(preflight.impacts[0]!.message).toContain("重启 agent-runtime");
    expect(preflight.impacts[0]!.message).not.toContain("Restart agent-runtime");

    const installed = await executionEngineMarketOwner.installOrReplace({
      actor: zhActor,
      package: pkg.pack,
      choices: {},
      available: [pkg.pack.manifest],
      prepared: preflight.prepared,
      installation: {
        instanceId: executionEngineMarketOwner.instanceIdFor!(pkg.pack),
        id: pkg.marketId,
        title: "Spark Agent",
        version: "1.0.0",
        platformRange: "^5.0.0",
        checksum: pkg.pack.manifest.checksum,
        sourceLevel: "public",
        acquisition: "file",
        scope: { kind: "deployment" },
        inputs: {},
      },
      dependencies: new Map(),
    });
    expect(receivedStage[0]!.contentType).toBe("application/zip");
    expect(installed.restartRequired).toBe(true);
    expect(installed.guidance).toMatchObject({
      restartService: "agent-runtime",
      settingsPath: "智能体设置 → 执行引擎",
    });

    const installation: MarketInstallation = {
      instanceId: diskPluginInstanceId("execution-engine-adapter", pkg.engineId, pkg.marketId),
      id: pkg.marketId,
      title: "Spark Agent",
      version: "1.0.0",
      platformRange: "^5.0.0",
      checksum: pkg.pack.manifest.checksum,
      sourceLevel: "public",
      acquisition: "source",
      scope: { kind: "deployment" },
      inputs: {},
      products: [{ kind: "execution-engine-adapter", id: pkg.engineId, version: "1.0.0", ownership: "installed" }],
      grants: [],
    };

    // Uninstall blocked by both agent config AND active runs
    blockingRunCount = 3;
    mocks.postStorage.mockResolvedValueOnce({
      engineId: pkg.engineId,
      agents: [{ domainId: "dom-1", domainName: "Finance", agentId: "ag-1", agentName: "Analyst" }],
    });
    const blocked = await executionEngineMarketOwner.preflightUninstall({ actor: zhActor, installation });
    expect(blocked.issues.map(i => i.code)).toEqual(["ENGINE_PLUGIN_AGENT_IN_USE", "ENGINE_PLUGIN_IN_USE"]);
    expect(blocked.issues[0]!.message).toContain("Finance (dom-1)");
    expect(blocked.issues[0]!.message).toContain("Analyst (ag-1)");
    expect(blocked.issues[0]!.resolution).toContain("智能体设置 → 执行引擎");
    expect(blocked.issues[1]!.message).toContain("3");
    expect(blocked.issues[1]!.message).not.toContain("active or queued");

    // Confirm MarketInstaller.uninstall runs exactly ONE dual-side preflight round (never duplicated)
    const installer = new MarketInstaller(
      new Map([["execution-engine-adapter", executionEngineMarketOwner]]),
      {
        list: async () => ({ scope: { kind: "deployment" }, installations: [installation] }),
        get: async () => installation,
        save: async () => { throw new Error("disk owner must not save"); },
        delete: async () => { throw new Error("disk owner must not delete"); },
      },
      () => "5.1.0",
    );
    mocks.postStorage.mockClear();
    uninstallPreflightCalls = 0;
    mocks.postStorage.mockResolvedValueOnce({
      engineId: pkg.engineId,
      agents: [{ domainId: "dom-1", domainName: "Finance", agentId: "ag-1", agentName: "Analyst" }],
    });
    await expect(installer.uninstall(zhActor, installation.instanceId))
      .rejects.toMatchObject({ status: 409, code: "MARKET_PREFLIGHT_BLOCKED" });
    expect(mocks.postStorage).toHaveBeenCalledTimes(1);
    expect(uninstallPreflightCalls).toBe(1);
    expect(receivedUninstall).toHaveLength(0);

    // Only historical sessions -> allowed with localized impacts stating count, read-only, and no switch to PI
    blockingRunCount = 0;
    mocks.postStorage.mockResolvedValue({ engineId: pkg.engineId, agents: [] });
    const allowed = await executionEngineMarketOwner.preflightUninstall({ actor: zhActor, installation });
    expect(allowed.issues).toEqual([]);
    expect(allowed.impacts[0]!.message).toContain("2");
    expect(allowed.impacts[0]!.message).toContain("只读");
    expect(allowed.impacts[0]!.message).toContain("PI");

    mocks.postStorage.mockClear();
    uninstallPreflightCalls = 0;
    const removedLoaded = await installer.uninstall(zhActor, installation.instanceId);
    expect(mocks.postStorage).toHaveBeenCalledTimes(1);
    expect(uninstallPreflightCalls).toBe(1);
    expect(receivedUninstall[0]).toEqual({ engineId: pkg.engineId, expectedMarketId: pkg.marketId });
    expect(removedLoaded.restartRequired).toBe(true);
    expect(removedLoaded.guidance?.restartService).toBe("agent-runtime");

    // Staged pending_enable engine -> immediate removal (restartRequired: false)
    uninstallRestartRequired = false;
    historicalSessionCount = 0;
    const removedStaged = await installer.uninstall(zhActor, installation.instanceId);
    expect(removedStaged.restartRequired).toBe(false);
    expect(removedStaged.guidance?.restartService).toBeUndefined();
    expect(removedStaged.guidance?.message).toContain("无需重启 agent-runtime");
  });

  it("reads Java and execution engine runtimes in parallel with independent degradation", async () => {
    // 1. agent-runtime unavailable (unconfigured token) while data-engine is healthy
    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string) => {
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
      throw new Error(`Unexpected endpoint: ${endpoint}`);
    });
    const engineDown = await readDeploymentPluginRuntimes({ token: "super", locale: "zh-CN" });
    expect(engineDown.pluginRuntime.readable).toBe(true);
    expect(engineDown.pluginRuntime.executionEngineReadable).toBe(false);
    expect(engineDown.pluginRuntime.executionEngineError).toContain("agent-runtime");
    expect(engineDown.installations.map(i => i.id)).toEqual(["example:data-adapter:dm"]);

    // 2. data-engine runtime fails while agent-runtime is healthy
    const app = express();
    app.get(RUNTIME_ENGINE_PLUGIN_PATHS.runtime, (_req, res) => {
      res.json({
        expectedApiVersion: 1,
        runtimeArchitecture: "arm64",
        builtInEngines: ["pi"],
        plugins: [{
          kind: "execution-engine-adapter",
          engineId: "spark-agent",
          displayName: "Spark Agent",
          runtimeStatus: "loaded",
          loadedMarketId: "example:execution-engine-adapter:spark-agent",
          loadedVersion: "1.0.0",
          loadedChecksum: `sha256:${"d".repeat(64)}`,
          declaredApiVersion: "1",
          expectedApiVersion: 1,
          architectures: ["arm64"],
          pendingStatus: "active",
          diskPresent: true,
          diskMarketId: "example:execution-engine-adapter:spark-agent",
          diskVersion: "1.0.0",
          diskPlatformRange: "^5.0.0",
          diskSourceLevel: "public",
          diskChecksum: `sha256:${"d".repeat(64)}`,
          diskTitle: "Spark Agent",
          diskDeclaredApiVersion: "1",
          diskArchitectures: ["arm64"],
          restartRequired: false,
          restartService: "agent-runtime",
        }],
      });
    });
    await startFakeRuntime(app);
    mocks.postStorage.mockRejectedValue(new HttpError(503, "data-engine down", "BACKEND_UNAVAILABLE"));

    const javaDown = await readDeploymentPluginRuntimes(superCredentials);
    expect(javaDown.pluginRuntime.readable).toBe(false);
    expect(javaDown.pluginRuntime.executionEngineReadable).toBe(true);
    expect(javaDown.pluginRuntime.runtimeArchitecture).toBe("arm64");
    expect(javaDown.installations.map(i => i.id)).toEqual(["example:execution-engine-adapter:spark-agent"]);
    expect(javaDown.installations[0]?.acquisition).toBeUndefined();

    // 3. Failed startup probe never propagates loadedMarketId/loadedVersion/loadedChecksum, while preserving diskProblem
    const failedApp = express();
    failedApp.get(RUNTIME_ENGINE_PLUGIN_PATHS.runtime, (_req, res) => {
      res.json({
        expectedApiVersion: 1,
        runtimeArchitecture: "arm64",
        builtInEngines: ["pi"],
        plugins: [{
          kind: "execution-engine-adapter",
          engineId: "broken-engine",
          displayName: "Broken Engine",
          runtimeStatus: "failed",
          loadedMarketId: "example:execution-engine-adapter:broken-engine",
          loadedVersion: "1.0.0",
          loadedChecksum: `sha256:${"e".repeat(64)}`,
          expectedApiVersion: 1,
          failureReason: "installed() returned false",
          pendingStatus: "active",
          diskPresent: true,
          diskMarketId: "example:execution-engine-adapter:broken-engine",
          diskVersion: "1.0.0",
          diskPlatformRange: "^5.0.0",
          diskSourceLevel: "public",
          diskChecksum: `sha256:${"e".repeat(64)}`,
          diskProblem: "Corrupted adapter declaration",
          restartRequired: false,
          restartService: "agent-runtime",
        }],
      });
    });
    if (runtimeServer) {
      await new Promise<void>(resolve => runtimeServer!.close(() => resolve()));
      runtimeServer = undefined;
    }
    await startFakeRuntime(failedApp);
    const failedSnap = await readExecutionEngineDiskAndRuntime(superCredentials);
    expect(failedSnap.readable).toBe(true);
    expect(failedSnap.plugins[0]).toMatchObject({
      pluginId: "broken-engine",
      runtimeStatus: "failed",
      failureReason: "installed() returned false",
      diskMarketId: "example:execution-engine-adapter:broken-engine",
      diskVersion: "1.0.0",
      diskProblem: "Corrupted adapter declaration",
    });
    expect(failedSnap.plugins[0]?.loadedMarketId).toBeUndefined();
    expect(failedSnap.plugins[0]?.loadedVersion).toBeUndefined();
    expect(failedSnap.plugins[0]?.loadedChecksum).toBeUndefined();

    // 4. Hung agent-runtime status read times out cleanly without stalling Java plugins
    const hungApp = express();
    hungApp.get(RUNTIME_ENGINE_PLUGIN_PATHS.runtime, (_req, _res) => {
      // Intentionally never responds to simulate a hung TCP connection.
    });
    if (runtimeServer) {
      await new Promise<void>(resolve => runtimeServer!.close(() => resolve()));
      runtimeServer = undefined;
    }
    await startFakeRuntime(hungApp);
    setExecutionEngineRuntimeTimeoutMsForTest(60);
    mocks.postStorage.mockImplementation(async (_op: string, endpoint: string) => {
      if (endpoint === JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime) return { expectedApiVersion: 1, plugins: [] };
      if (endpoint === JAVA_DATA_ADAPTER_MARKET_PATHS.runtime) {
        return { expectedApiVersion: 1, builtInTypes: ["postgresql"], plugins: [] };
      }
      throw new Error(`Unexpected endpoint: ${endpoint}`);
    });
    const startedAt = Date.now();
    const timedOut = await readDeploymentPluginRuntimes(superCredentials);
    expect(Date.now() - startedAt).toBeLessThan(2000);
    expect(timedOut.pluginRuntime.readable).toBe(true);
    expect(timedOut.pluginRuntime.executionEngineReadable).toBe(false);
    expect(timedOut.pluginRuntime.executionEngineError).toBeTruthy();
  });

  it("keeps all 8 locales aligned for execution engine keys and placeholders", () => {
    const locales = Object.keys(marketCatalogMessages) as Array<keyof typeof marketCatalogMessages>;
    expect(locales.sort()).toEqual(["ar", "de", "en", "fr", "it", "ja", "zh-CN", "zh-TW"]);
    const engineKeys = Object.keys(marketCatalogMessages.en)
      .filter(key => key.includes("ExecutionEngine") || key.includes("executionEngine"))
      .sort();
    expect(engineKeys.length).toBeGreaterThanOrEqual(33);
    const placeholders = (text: string) => [...text.matchAll(/\{([a-zA-Z0-9_]+)\}/gu)].map(m => m[1]).sort();
    for (const locale of locales) {
      const bundle = marketCatalogMessages[locale];
      for (const key of engineKeys) {
        const value = bundle[key as keyof typeof bundle];
        expect(value.trim().length, `${locale}.${key}`).toBeGreaterThan(0);
        expect(placeholders(value), `${locale}.${key}`).toEqual(
          placeholders(marketCatalogMessages.en[key as keyof typeof marketCatalogMessages.en]),
        );
      }
    }
  });
});
