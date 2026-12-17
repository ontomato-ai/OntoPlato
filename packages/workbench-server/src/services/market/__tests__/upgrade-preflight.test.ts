import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import AdmZip from "adm-zip";
import { afterEach, describe, expect, it } from "vitest";
import {
  MARKET,
  marketPlatformUpgradePreflightResponseSchema,
  type MarketInstallation,
} from "@ontomato/contracts/market";
import { productCatalogueTypes } from "@ontomato/contracts/read-owners/products";
import type { AssistantCredentials } from "../../../utils/assistant-credentials";
import { diskPluginInstanceId } from "../disk-plugin-id";
import { createMarketPackage, projectMarketIndexEntry, type MarketIndex } from "../manifest";
import { marketDataReads } from "../panel-capability";
import { runPlatformUpgradePreflight } from "../upgrade-preflight";

const tempDirs: string[] = [];

afterEach(() => {
  while (tempDirs.length) {
    rmSync(tempDirs.pop()!, { recursive: true, force: true });
  }
});

const PUBLIC_INDEX_URL = "https://public-market.example.com/index.json";
const PUBLIC_ARTIFACT_BASE = "https://public-market.example.com/releases/download/";
const PRIVATE_INDEX_URL = "https://private-market.example.com/api/v4/projects/99/packages/generic/market-index/1.0.0/index.json";
const PRIVATE_ARTIFACT_BASE = "https://private-market.example.com/api/v4/projects/99/packages/generic/";
const SECRET_TOKEN = "example-private-market-token-placeholder";
const DIGEST = `sha256:${"a".repeat(64)}`;

const domainCredentials: AssistantCredentials = { token: "token-domain-a", locale: "en" };
const superCredentials: AssistantCredentials = { token: "token-super", locale: "en" };

function makeEnv(options: { includePrivate?: boolean } = {}): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {
    ONTOPLATO_MARKET_PUBLIC_INDEX_URL: PUBLIC_INDEX_URL,
    ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL: PUBLIC_ARTIFACT_BASE,
  };
  if (options.includePrivate) {
    const dir = mkdtempSync(join(tmpdir(), "market-upgrade-token-"));
    tempDirs.push(dir);
    const tokenFile = join(dir, "token");
    writeFileSync(tokenFile, `${SECRET_TOKEN}\n`, "utf8");
    env.ONTOPLATO_MARKET_PRIVATE_INDEX_URL = PRIVATE_INDEX_URL;
    env.ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL = PRIVATE_ARTIFACT_BASE;
    env.ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE = tokenFile;
  }
  return env;
}

function buildPackageZip(overrides: {
  id: string;
  kind: "application" | "component-package" | "identity-plugin" | "data-adapter" | "skill" | "execution-engine-adapter";
  version: string;
  platformRange: string;
  title?: string;
  source?: "public" | "private";
  provides?: string[];
  payload?: Record<string, string>;
}) {
  const source = overrides.source ?? "public";
  const payloadEntries = Object.entries(overrides.payload ?? { "README.txt": `${overrides.id}@${overrides.version}` });
  const payload = new Map(payloadEntries.map(([path, text]) => [path, Buffer.from(text, "utf8")]));
  const zip = createMarketPackage(payload, {
    id: overrides.id,
    kind: overrides.kind,
    version: overrides.version,
    platformRange: overrides.platformRange,
    title: overrides.title ?? overrides.id,
    description: `Package ${overrides.id}`,
    maintainer: { name: "Example Team", contact: "market@example.com" },
    provides: overrides.provides ?? ["main"],
    inputs: [],
  }, source);
  const checksum = JSON.parse(
    new TextDecoder().decode(new AdmZip(zip).getEntry("ontoplato-market.json")!.getData()),
  ).checksum as string;
  return { zip, checksum };
}

function makeInstallation(overrides: Partial<MarketInstallation> & {
  instanceId: string;
  id: string;
  version: string;
  platformRange: string;
}): MarketInstallation {
  return {
    title: overrides.title ?? overrides.id,
    checksum: overrides.checksum ?? `sha256:${"b".repeat(64)}`,
    sourceLevel: overrides.sourceLevel ?? "public",
    acquisition: overrides.acquisition ?? "source",
    scope: overrides.scope ?? { kind: "domain", domainId: "domain-a" },
    inputs: overrides.inputs ?? {},
    products: overrides.products ?? [{ kind: "APPLICATION", id: "app-1", version: overrides.version, ownership: "installed" }],
    grants: overrides.grants ?? [],
    ...overrides,
  };
}

function makeIndex(source: "public" | "private", zips: Buffer[]): MarketIndex {
  const entriesById = new Map<string, ReturnType<typeof projectMarketIndexEntry>>();
  for (const zip of zips) {
    const manifest = JSON.parse(new AdmZip(zip).getEntry("ontoplato-market.json")!.getData().toString("utf8"));
    const projected = projectMarketIndexEntry(manifest, source, zip);
    const existing = entriesById.get(projected.id);
    if (existing) existing.versions.push(...projected.versions);
    else entriesById.set(projected.id, projected);
  }
  return { source, entries: [...entriesById.values()] };
}

function mockFetchForIndexes(indexes: Partial<Record<"public" | "private", MarketIndex | { status: number }>>): typeof globalThis.fetch {
  return (async (input: Parameters<typeof globalThis.fetch>[0]) => {
    const url = String(input);
    const target = url === PUBLIC_INDEX_URL ? indexes.public : url === PRIVATE_INDEX_URL ? indexes.private : undefined;
    if (!target) return new Response("not found", { status: 404 });
    if ("status" in target) return new Response("error", { status: target.status });
    return new Response(JSON.stringify(target), { status: 200, headers: { "Content-Type": "application/json" } });
  }) as typeof globalThis.fetch;
}

describe("platform upgrade preflight", () => {
  it("rejects bare dev, rc, latest and floating channel tags while accepting exact tags, commits, and digests", async () => {
    const emptyInventory = async () => ({
      scope: { kind: "domain" as const, domainId: "domain-a" },
      installations: [],
    });
    const fetch = mockFetchForIndexes({ public: { source: "public", entries: [] } });
    const deps = {
      readInventory: emptyInventory,
      currentVersion: () => "5.0.0-ci1.1-g123456789abc",
      sourceDeps: { env: makeEnv(), fetch },
    };

    for (const badRelease of ["dev", "rc", "latest", "DEV", "RC", "LATEST", "ghcr.io/example/workbench:dev", "ghcr.io/example/workbench:latest", "v5.1.0-dev", "5.0.0-rc"]) {
      await expect(runPlatformUpgradePreflight(domainCredentials, {
        targetRelease: badRelease,
        targetVersion: "5.1.0",
        targetBuiltins: { builtins: [] },
      }, [], deps)).rejects.toMatchObject({ status: 400, code: "MARKET_TARGET_RELEASE_INVALID" });
    }

    for (const badVersion of ["dev", "rc", "latest", "v5.1.0", "5.1"]) {
      await expect(runPlatformUpgradePreflight(domainCredentials, {
        targetRelease: "v5.1.0",
        targetVersion: badVersion,
        targetBuiltins: { builtins: [] },
      }, [], deps)).rejects.toMatchObject({ status: 400, code: "MARKET_TARGET_VERSION_INVALID" });
    }

    for (const goodRelease of [
      "v5.1.0",
      "v5.0.0-rc.26",
      "d502a8308d1868c0a98e852e03e3ecc38a3aac71",
      DIGEST,
      `ghcr.io/example/ontoplato-workbench@${DIGEST}`,
    ]) {
      const report = await runPlatformUpgradePreflight(domainCredentials, {
        targetRelease: goodRelease,
        targetVersion: "5.1.0",
        targetBuiltins: { builtins: [] },
        targetArchitecture: "amd64",
      }, [], deps);
      expect(marketPlatformUpgradePreflightResponseSchema.parse(report)).toEqual(report);
      expect(report.currentVersion).toBe("5.0.0-ci1.1-g123456789abc");
      expect(report.targetRelease).toBe(goodRelease);
      expect(report.targetVersion).toBe("5.1.0");
    }
  });

  it("applies the 4 direct verdicts: builtin_absorbed, platform_incompatible (with online/offline candidates), Java plugin SPI check, and compatible", async () => {
    const salesV2 = buildPackageZip({
      id: "example:application:sales",
      kind: "application",
      version: "2.0.0",
      platformRange: "^6.0.0",
      title: "Sales App",
    });
    const offlineV2 = buildPackageZip({
      id: "example:application:legacy",
      kind: "application",
      version: "2.0.0",
      platformRange: "^6.0.0",
      title: "Legacy App",
    });

    const fetch = mockFetchForIndexes({ public: makeIndex("public", [salesV2.zip]) });
    const installations: MarketInstallation[] = [
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1",
        id: "example:application:ready",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
      }),
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2",
        id: "example:application:sales",
        version: "1.0.0",
        platformRange: "^5.0.0",
      }),
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3",
        id: "example:application:legacy",
        version: "1.0.0",
        platformRange: "^5.0.0",
      }),
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4",
        id: "example:application:census-bi",
        version: "1.0.0",
        platformRange: "^5.0.0",
        inputs: {
          dataset: { id: "Census", scope: { kind: "domain", domainId: "domain-a" }, inputType: "OBJECT_TYPE" },
        },
        grants: [{ policyId: "pol-1", targetKind: "APPLICATION", targetId: "app-census", verb: "USE" }],
      }),
    ];

    const report = await runPlatformUpgradePreflight(
      domainCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [{
            id: "example:application:census-bi",
            kind: "application",
            builtinId: "census-bi",
            handoff: "Verify Census BI entries and switch domain users to the built-in application.",
          }],
        },
      },
      [offlineV2.zip],
      {
        readInventory: async () => ({
          scope: { kind: "domain", domainId: "domain-a" },
          installations,
        }),
        currentVersion: () => "5.0.0",
        sourceDeps: { env: makeEnv(), fetch },
      },
    );

    expect(marketPlatformUpgradePreflightResponseSchema.parse(report)).toEqual(report);
    const byId = new Map(report.rows.map(row => [row.id, row]));

    expect(byId.get("example:application:ready")).toMatchObject({ verdict: "compatible", unconfirmedFacts: [] });

    const sales = byId.get("example:application:sales")!;
    expect(sales.verdict).toBe("platform_incompatible");
    expect(sales.candidates).toEqual([
      expect.objectContaining({
        source: "public",
        id: "example:application:sales",
        version: "2.0.0",
        matchLevel: "range_only",
        unconfirmedFacts: ["range_only_candidate"],
      }),
    ]);

    const legacy = byId.get("example:application:legacy")!;
    expect(legacy.verdict).toBe("platform_incompatible");
    expect(legacy.candidates).toEqual([
      expect.objectContaining({
        source: "file",
        id: "example:application:legacy",
        version: "2.0.0",
        matchLevel: "artifact_checked",
        unconfirmedFacts: [],
      }),
    ]);

    const absorbed = byId.get("example:application:census-bi")!;
    expect(absorbed.verdict).toBe("builtin_absorbed");
    expect(absorbed.handoff?.builtinId).toBe("census-bi");
    expect(absorbed.handoff?.checklist.length).toBeGreaterThanOrEqual(4);
  });

  it("merges disk-synthesized Java plugins in deployment scope and validates targetPluginSpi from targetBuiltins or top-level", async () => {
    const ldapInstanceId = diskPluginInstanceId("identity-plugin", "standard-ldap", "example:identity-plugin:standard-ldap");
    const dmInstanceId = diskPluginInstanceId("data-adapter", "dm", "example:data-adapter:dm");
    const diskPlugins: MarketInstallation[] = [
      makeInstallation({
        instanceId: ldapInstanceId,
        id: "example:identity-plugin:standard-ldap",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
        scope: { kind: "deployment" },
        products: [{ kind: "identity-plugin", id: "standard-ldap", version: "1.0.0", ownership: "installed" }],
      }),
      makeInstallation({
        instanceId: dmInstanceId,
        id: "example:data-adapter:dm",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
        scope: { kind: "deployment" },
        products: [{ kind: "data-adapter", id: "dm", version: "1.0.0", ownership: "installed" }],
      }),
    ];

    const report = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [],
          targetPluginSpi: { identityApiVersion: 1, adapterApiVersion: 2 },
        },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: async () => ({
          scope: { kind: "deployment" },
          installations: [],
        }),
        readDiskPlugins: async () => ({
          installations: diskPlugins,
          pluginRuntime: {
            readable: true,
            plugins: [
              {
                kind: "identity-plugin",
                pluginId: "standard-ldap",
                instanceId: ldapInstanceId,
                runtimeStatus: "loaded",
                declaredApiVersion: "1",
                diskDeclaredApiVersion: "1",
                expectedApiVersion: 1,
                pendingStatus: "active",
                diskPresent: true,
                restartRequired: false,
                restartService: "data-engine",
              },
              {
                kind: "data-adapter",
                pluginId: "dm",
                instanceId: dmInstanceId,
                runtimeStatus: "loaded",
                declaredApiVersion: "1",
                diskDeclaredApiVersion: "1",
                expectedApiVersion: 1,
                pendingStatus: "active",
                diskPresent: true,
                restartRequired: false,
                restartService: "data-engine",
              },
            ],
          },
        }),
        sourceDeps: { env: {} },
      },
    );

    expect(marketPlatformUpgradePreflightResponseSchema.parse(report)).toEqual(report);
    const byId = new Map(report.rows.map(row => [row.id, row]));
    expect(byId.get("example:identity-plugin:standard-ldap")).toMatchObject({
      verdict: "compatible",
      unconfirmedFacts: [],
    });
    expect(byId.get("example:data-adapter:dm")).toMatchObject({
      verdict: "platform_incompatible",
    });
  });

  it("never leaks upstream URLs or private tokens in preflight responses", async () => {
    const privatePkgV2 = buildPackageZip({
      id: "corp:application:erp",
      kind: "application",
      version: "2.0.0",
      platformRange: "^6.0.0",
      source: "private",
    });
    const fetch = mockFetchForIndexes({
      public: { status: 503 },
      private: makeIndex("private", [privatePkgV2.zip]),
    });

    const installation = makeInstallation({
      instanceId: "cccccccc-cccc-4ccc-8ccc-ccccccccccc1",
      id: "corp:application:erp",
      version: "1.0.0",
      platformRange: "^5.0.0",
      sourceLevel: "private",
      products: [{ kind: "APPLICATION", id: "app-erp", version: "1.0.0", ownership: "installed" }],
    });

    const report = await runPlatformUpgradePreflight(
      domainCredentials,
      { targetRelease: "v6.0.0", targetVersion: "6.0.0", targetBuiltins: { builtins: [] } },
      [],
      {
        readInventory: async () => ({
          scope: { kind: "domain", domainId: "domain-a" },
          installations: [installation],
        }),
        currentVersion: () => "5.0.0",
        sourceDeps: { env: makeEnv({ includePrivate: true }), fetch },
      },
    );

    const serialized = JSON.stringify(report);
    expect(serialized).not.toContain(PUBLIC_INDEX_URL);
    expect(serialized).not.toContain(PUBLIC_ARTIFACT_BASE);
    expect(serialized).not.toContain(PRIVATE_INDEX_URL);
    expect(serialized).not.toContain(PRIVATE_ARTIFACT_BASE);
    expect(serialized).not.toContain("private-market.example.com");
    expect(serialized).not.toContain("public-market.example.com");
    expect(serialized).not.toContain(SECRET_TOKEN);
    expect(report.rows[0]?.verdict).toBe("platform_incompatible");
  });

  it("retires the domain-market platformUpgradePreflight panel read while keeping the HTTP preflight engine", () => {
    expect(productCatalogueTypes[MARKET]?.reads?.platformUpgradePreflight).toBeUndefined();
    expect(marketDataReads.some(read => read.typeId === MARKET && read.method === "platformUpgradePreflight")).toBe(false);
  });

  it("checks execution engine built-in absorption, SPI, target architecture, offline candidates, and runtime unavailability", async () => {
    const engineId = "spark-agent";
    const engineMarketId = `example:execution-engine-adapter:${engineId}`;
    const engineInstanceId = diskPluginInstanceId("execution-engine-adapter", engineId, engineMarketId);
    const engineInstall = makeInstallation({
      instanceId: engineInstanceId,
      id: engineMarketId,
      title: "Spark Agent",
      version: "1.0.0",
      platformRange: ">=5.0.0 <7.0.0",
      scope: { kind: "deployment" },
      products: [{ kind: "execution-engine-adapter", id: engineId, version: "1.0.0", ownership: "installed" }],
    });
    const emptyDeploymentDb = async () => ({ scope: { kind: "deployment" as const }, installations: [] });

    // 1. executionEngineReadable === false throws 503 MARKET_PLUGIN_RUNTIME_UNAVAILABLE
    await expect(runPlatformUpgradePreflight(
      superCredentials,
      { targetRelease: "v6.0.0", targetVersion: "6.0.0", targetBuiltins: { builtins: [] } },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: false,
            executionEngineError: "agent-runtime unreachable",
            plugins: [],
          },
        }),
        sourceDeps: { env: {} },
      },
    )).rejects.toMatchObject({ status: 503, code: "MARKET_PLUGIN_RUNTIME_UNAVAILABLE" });

    // 2. Corrupt/unreadable disk engine slot without marketId throws 503 MARKET_PLUGIN_RUNTIME_UNAVAILABLE
    await expect(runPlatformUpgradePreflight(
      superCredentials,
      { targetRelease: "v6.0.0", targetVersion: "6.0.0", targetBuiltins: { builtins: [] } },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: "broken-slot",
              runtimeStatus: "failed",
              failureReason: "corrupt slot file",
              pendingStatus: null,
              diskPresent: false,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    )).rejects.toMatchObject({ status: 503, code: "MARKET_PLUGIN_RUNTIME_UNAVAILABLE" });

    // 2b. Corrupt runtime slot/manifest (diskProblem set on execution engine) -> 503 (never folded into pending_remove or 200)
    await expect(runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [],
          builtinExecutionEngines: ["pi"],
          targetPluginSpi: { executionEngineApiVersion: 1 },
        },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              runtimeStatus: "loaded",
              loadedMarketId: engineMarketId,
              loadedVersion: "1.0.0",
              expectedApiVersion: 1,
              pendingStatus: null,
              diskPresent: false,
              diskProblem: "Invalid or missing ontoplato-market.json",
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    )).rejects.toMatchObject({ status: 503, code: "MARKET_PLUGIN_RUNTIME_UNAVAILABLE" });

    // 2c. Valid ontoplato-market.json (synthesized installation exists) with ONLY payload/adapter.json corrupt
    // -> does NOT abort preflight with 503; marks that row candidate_unconfirmed(["owner_engine"]) with diskProblem
    // while healthy plugins receive normal verdicts.
    const healthyEngineId = "healthy-engine";
    const healthyMarketId = `example:execution-engine-adapter:${healthyEngineId}`;
    const healthyInstanceId = diskPluginInstanceId("execution-engine-adapter", healthyEngineId, healthyMarketId);
    const healthyInstall = makeInstallation({
      instanceId: healthyInstanceId,
      id: healthyMarketId,
      title: "Healthy Engine",
      version: "1.0.0",
      platformRange: ">=5.0.0 <7.0.0",
      scope: { kind: "deployment" },
      products: [{ kind: "execution-engine-adapter", id: healthyEngineId, version: "1.0.0", ownership: "installed" }],
    });
    const partialCorrupt = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [],
          builtinExecutionEngines: ["pi"],
          targetPluginSpi: { executionEngineApiVersion: 1 },
        },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall, healthyInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            runtimeArchitecture: "amd64",
            plugins: [
              {
                kind: "execution-engine-adapter",
                pluginId: engineId,
                instanceId: engineInstanceId,
                runtimeStatus: "loaded",
                loadedMarketId: engineMarketId,
                loadedVersion: "1.0.0",
                expectedApiVersion: 1,
                pendingStatus: null,
                diskPresent: true,
                diskMarketId: engineMarketId,
                diskVersion: "1.0.0",
                diskProblem: "Invalid or missing payload/adapter.json: Unexpected token",
                restartRequired: false,
                restartService: "agent-runtime",
              },
              {
                kind: "execution-engine-adapter",
                pluginId: healthyEngineId,
                instanceId: healthyInstanceId,
                runtimeStatus: "loaded",
                loadedMarketId: healthyMarketId,
                loadedVersion: "1.0.0",
                declaredApiVersion: "1",
                diskDeclaredApiVersion: "1",
                diskArchitectures: ["amd64"],
                expectedApiVersion: 1,
                pendingStatus: "active",
                diskPresent: true,
                restartRequired: false,
                restartService: "agent-runtime",
              },
            ],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(marketPlatformUpgradePreflightResponseSchema.parse(partialCorrupt)).toEqual(partialCorrupt);
    const brokenRow = partialCorrupt.rows.find(row => row.id === engineMarketId);
    const healthyRow = partialCorrupt.rows.find(row => row.id === healthyMarketId);
    expect(brokenRow).toMatchObject({
      verdict: "candidate_unconfirmed",
      unconfirmedFacts: ["owner_engine"],
      reason: "Invalid or missing payload/adapter.json: Unexpected token",
    });
    expect(healthyRow).toMatchObject({
      verdict: "compatible",
      unconfirmedFacts: [],
    });

    // 2d. Normal pending_remove (no diskProblem) still passes cleanly without 503
    const pendingRemoveOnly = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [],
          builtinExecutionEngines: ["pi"],
          targetPluginSpi: { executionEngineApiVersion: 1 },
        },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              runtimeStatus: "loaded",
              loadedMarketId: engineMarketId,
              loadedVersion: "1.0.0",
              expectedApiVersion: 1,
              pendingStatus: "pending_remove",
              diskPresent: false,
              restartRequired: true,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(pendingRemoveOnly.rows).toEqual([]);

    // 3a. Exact full market ID match in targetBuiltins.builtins[] -> builtin_absorbed with handoff
    const absorbed = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [{
            id: engineMarketId,
            kind: "execution-engine-adapter",
            builtinId: engineId,
            handoff: "Remove the external Spark Agent package and switch to the built-in Spark Agent engine.",
          }],
          builtinExecutionEngines: ["pi", engineId],
          targetPluginSpi: { executionEngineApiVersion: 1 },
        },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            runtimeArchitecture: "amd64",
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              instanceId: engineInstanceId,
              runtimeStatus: "loaded",
              declaredApiVersion: "1",
              diskDeclaredApiVersion: "1",
              diskArchitectures: ["amd64"],
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(marketPlatformUpgradePreflightResponseSchema.parse(absorbed)).toEqual(absorbed);
    expect(absorbed.rows[0]).toMatchObject({
      verdict: "builtin_absorbed",
      handoff: { builtinId: engineId },
    });

    // 3b. Different-publisher external package colliding with target built-in engineId (not in builtins[]) -> platform_incompatible (NOT builtin_absorbed)
    const slotConflict = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [],
          builtinExecutionEngines: ["pi", engineId],
          targetPluginSpi: { executionEngineApiVersion: 1 },
        },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            runtimeArchitecture: "amd64",
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              instanceId: engineInstanceId,
              runtimeStatus: "loaded",
              declaredApiVersion: "1",
              diskDeclaredApiVersion: "1",
              diskArchitectures: ["amd64"],
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(marketPlatformUpgradePreflightResponseSchema.parse(slotConflict)).toEqual(slotConflict);
    expect(slotConflict.rows[0]).toMatchObject({
      verdict: "platform_incompatible",
      candidates: [],
      unconfirmedFacts: [],
    });
    expect(slotConflict.rows[0]?.handoff).toBeUndefined();
    expect(slotConflict.rows[0]?.reason).toContain(engineId);

    // 3c. Missing targetBuiltins.builtinExecutionEngines (undefined, distinct from []) -> candidate_unconfirmed (["owner_engine"]), not compatible
    const missingBuiltinList = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [],
          targetPluginSpi: { executionEngineApiVersion: 1 },
        },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            runtimeArchitecture: "amd64",
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              instanceId: engineInstanceId,
              runtimeStatus: "loaded",
              declaredApiVersion: "1",
              diskDeclaredApiVersion: "1",
              diskArchitectures: ["amd64"],
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(missingBuiltinList.rows[0]).toMatchObject({
      verdict: "candidate_unconfirmed",
      unconfirmedFacts: ["owner_engine"],
    });

    // 4. Missing targetArchitecture for architecture-restricted engine -> candidate_unconfirmed (["owner_engine"])
    const missingArch = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: { builtins: [], targetPluginSpi: { executionEngineApiVersion: 1 } },
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              instanceId: engineInstanceId,
              runtimeStatus: "loaded",
              diskDeclaredApiVersion: "1",
              diskArchitectures: ["amd64"],
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(missingArch.rows[0]).toMatchObject({
      verdict: "candidate_unconfirmed",
      unconfirmedFacts: ["owner_engine"],
    });

    // 5. Architecture mismatch + offline candidates: filters wrong engineId/SPI/arch and confirms matching arm64 v2
    const candidateGoodArm64 = buildPackageZip({
      id: engineMarketId,
      kind: "execution-engine-adapter",
      version: "2.0.0",
      platformRange: "^6.0.0",
      provides: [engineId],
      payload: {
        "payload/adapter.json": JSON.stringify({
          apiVersion: 2,
          engineId,
          displayName: "Spark Agent",
          architectures: ["arm64"],
        }),
        "payload/index.mjs": "export default () => ({});\n",
      },
    });
    const candidateWrongArch = buildPackageZip({
      id: engineMarketId,
      kind: "execution-engine-adapter",
      version: "2.1.0",
      platformRange: "^6.0.0",
      provides: [engineId],
      payload: {
        "payload/adapter.json": JSON.stringify({
          apiVersion: 2,
          engineId,
          displayName: "Spark Agent",
          architectures: ["amd64"],
        }),
        "payload/index.mjs": "export default () => ({});\n",
      },
    });
    const candidateWrongEngineId = buildPackageZip({
      id: engineMarketId,
      kind: "execution-engine-adapter",
      version: "2.2.0",
      platformRange: "^6.0.0",
      provides: ["renamed-engine"],
      payload: {
        "payload/adapter.json": JSON.stringify({
          apiVersion: 2,
          engineId: "renamed-engine",
          displayName: "Renamed",
          architectures: ["arm64"],
        }),
        "payload/index.mjs": "export default () => ({});\n",
      },
    });
    const incompatibleWithCandidates = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: { builtins: [], targetPluginSpi: { executionEngineApiVersion: 2 } },
        targetArchitecture: "arm64",
      },
      [candidateGoodArm64.zip, candidateWrongArch.zip, candidateWrongEngineId.zip],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              instanceId: engineInstanceId,
              runtimeStatus: "loaded",
              diskDeclaredApiVersion: "1",
              diskArchitectures: ["amd64"],
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(incompatibleWithCandidates.rows[0]).toMatchObject({
      verdict: "platform_incompatible",
      candidates: [expect.objectContaining({
        source: "file",
        id: engineMarketId,
        version: "2.0.0",
        matchLevel: "artifact_checked",
        ownerConfirmed: true,
        unconfirmedFacts: [],
      })],
    });

    // 6. Matching disk SPI + matching targetArchitecture + explicit builtinExecutionEngines -> compatible; missing target SPI -> candidate_unconfirmed (["owner_engine"])
    const compatibleEngine = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: {
          builtins: [],
          builtinExecutionEngines: ["pi"],
          targetPluginSpi: { executionEngineApiVersion: 1 },
        },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            runtimeArchitecture: "amd64",
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              instanceId: engineInstanceId,
              runtimeStatus: "loaded",
              diskDeclaredApiVersion: "1",
              diskArchitectures: ["amd64"],
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(compatibleEngine.rows[0]).toMatchObject({ verdict: "compatible", unconfirmedFacts: [] });

    const missingTargetSpi = await runPlatformUpgradePreflight(
      superCredentials,
      {
        targetRelease: "v6.0.0",
        targetVersion: "6.0.0",
        targetBuiltins: { builtins: [] },
        targetArchitecture: "amd64",
      },
      [],
      {
        currentVersion: () => "5.1.0",
        readInventory: emptyDeploymentDb,
        readDiskPlugins: async () => ({
          installations: [engineInstall],
          pluginRuntime: {
            readable: true,
            executionEngineReadable: true,
            plugins: [{
              kind: "execution-engine-adapter",
              pluginId: engineId,
              instanceId: engineInstanceId,
              runtimeStatus: "loaded",
              diskDeclaredApiVersion: "1",
              diskArchitectures: ["amd64"],
              expectedApiVersion: 1,
              pendingStatus: "active",
              diskPresent: true,
              restartRequired: false,
              restartService: "agent-runtime",
            }],
          },
        }),
        sourceDeps: { env: {} },
      },
    );
    expect(missingTargetSpi.rows[0]).toMatchObject({
      verdict: "candidate_unconfirmed",
      unconfirmedFacts: ["owner_engine"],
    });
  });
});
