import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES,
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  ENGINE_PLUGIN_MAX_EXTRACTED_BYTES,
  ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  ENGINE_PLUGIN_SANDBOX_DIR,
  EXECUTION_ENGINE_ADAPTER_API_VERSION,
  RUNTIME_ENGINE_PLUGIN_PATHS,
  enginePluginPreflightResultSchema,
  enginePluginRuntimeReportSchema,
  enginePluginSlotSchema,
  enginePluginStageResultSchema,
  enginePluginTransferQuerySchema,
  enginePluginUninstallPreflightRequestSchema,
  enginePluginUninstallPreflightResultSchema,
  enginePluginUninstallRequestSchema,
  enginePluginUninstallResultSchema,
  executionEngineAdapterDeclarationSchema,
  executionEngineIdSchema,
  resolveRuntimeArchitecture,
} from "./execution-engine-plugins";
import {
  MARKET_PACKAGE_BYTE_LIMIT,
  MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT,
  isCanonicalMarketSemver,
  isValidMarketSemverRange,
  marketInstallationSchema,
  marketPluginRuntimeFactSchema,
  marketSemverRangeSchema,
  marketSemverSchema,
} from "./market";

const SAMPLE_CHECKSUM = `sha256:${"a".repeat(64)}`;
const SAMPLE_MARKET_ID = "acme:execution-engine-adapter:kimi-cli";

test("exports slim constants and exactly five internal management endpoints", () => {
  assert.equal(EXECUTION_ENGINE_ADAPTER_API_VERSION, 1);
  assert.equal(ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES, 1024 * 1024);
  assert.equal(ENGINE_PLUGIN_DECLARATION_PATH, "payload/adapter.json");
  assert.equal(ENGINE_PLUGIN_ENTRY_PATH, "payload/index.mjs");
  assert.equal(ENGINE_PLUGIN_SANDBOX_DIR, "/opt/ontoplato-engine");
  assert.equal(MARKET_PACKAGE_BYTE_LIMIT, 512 * 1024 * 1024);
  assert.equal(MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT, 768 * 1024 * 1024);
  assert.equal(ENGINE_PLUGIN_MAX_PACKAGE_BYTES, MARKET_PACKAGE_BYTE_LIMIT);
  assert.equal(ENGINE_PLUGIN_MAX_EXTRACTED_BYTES, MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT);
  assert.ok(ENGINE_PLUGIN_MAX_EXTRACTED_BYTES > ENGINE_PLUGIN_MAX_PACKAGE_BYTES);
  assert.deepEqual(Object.keys(RUNTIME_ENGINE_PLUGIN_PATHS).sort(), [
    "preflight",
    "runtime",
    "stage",
    "uninstall",
    "uninstallPreflight",
  ]);
  assert.deepEqual(RUNTIME_ENGINE_PLUGIN_PATHS, {
    runtime: "/v1/engine-plugins/runtime",
    preflight: "/v1/engine-plugins/preflight",
    stage: "/v1/engine-plugins/stage",
    uninstallPreflight: "/v1/engine-plugins/uninstall-preflight",
    uninstall: "/v1/engine-plugins/uninstall",
  });
});

test("resolveRuntimeArchitecture normalizes x64/amd64 and arm64/aarch64 and rejects others", () => {
  assert.equal(resolveRuntimeArchitecture("x64"), "amd64");
  assert.equal(resolveRuntimeArchitecture("amd64"), "amd64");
  assert.equal(resolveRuntimeArchitecture("AMD64"), "amd64");
  assert.equal(resolveRuntimeArchitecture("arm64"), "arm64");
  assert.equal(resolveRuntimeArchitecture("aarch64"), "arm64");
  assert.equal(resolveRuntimeArchitecture("ia32"), null);
  assert.equal(resolveRuntimeArchitecture("riscv64"), null);
});

test("executionEngineIdSchema and adapter declaration validate strictly", () => {
  assert.equal(executionEngineIdSchema.parse("kimi-cli"), "kimi-cli");
  assert.equal(executionEngineIdSchema.parse("a"), "a");
  assert.throws(() => executionEngineIdSchema.parse(""));
  assert.throws(() => executionEngineIdSchema.parse("-leading-dash"));
  assert.throws(() => executionEngineIdSchema.parse("UpperCase"));
  assert.throws(() => executionEngineIdSchema.parse("has.dot"));
  assert.throws(() => executionEngineIdSchema.parse("has_underscore"));
  assert.throws(() => executionEngineIdSchema.parse("a".repeat(64)));

  const parsed = executionEngineAdapterDeclarationSchema.parse({
    apiVersion: 1,
    engineId: "kimi-cli",
    displayName: "Kimi CLI",
    architectures: ["amd64", "arm64"],
  });
  assert.equal(parsed.engineId, "kimi-cli");

  assert.throws(() =>
    executionEngineAdapterDeclarationSchema.parse({
      apiVersion: 1,
      engineId: "kimi-cli",
      displayName: "Kimi CLI",
      architectures: ["amd64", "amd64"],
    }),
  );
  assert.throws(() =>
    executionEngineAdapterDeclarationSchema.parse({
      apiVersion: 1,
      engineId: "kimi-cli",
      displayName: " Kimi CLI ",
    }),
  );
  assert.throws(() =>
    executionEngineAdapterDeclarationSchema.parse({
      apiVersion: 1,
      engineId: "kimi-cli",
      displayName: "Kimi CLI",
      extraField: true,
    }),
  );
});

test("shared market SemVer helpers validate canonical versions and ranges", () => {
  assert.equal(isCanonicalMarketSemver("1.2.3"), true);
  assert.equal(isCanonicalMarketSemver("1.2.3-rc.1+build.4"), true);
  assert.equal(isCanonicalMarketSemver("v1.2.3"), false);
  assert.equal(isCanonicalMarketSemver("01.2.3"), false);
  assert.equal(marketSemverSchema.parse("2.0.0"), "2.0.0");
  assert.throws(() => marketSemverSchema.parse("v2.0.0"));

  assert.equal(isValidMarketSemverRange(">=5.0.0 <6.0.0"), true);
  assert.equal(isValidMarketSemverRange("^5.1.0 || ~6.0.0"), true);
  assert.equal(isValidMarketSemverRange("5.0.0 - 6.0.0"), true);
  assert.equal(isValidMarketSemverRange("*"), true);
  assert.equal(isValidMarketSemverRange(""), false);
  assert.equal(isValidMarketSemverRange("not-a-range"), false);
  assert.equal(isValidMarketSemverRange(" >=5.0.0 "), false);
  assert.equal(marketSemverRangeSchema.parse(">=5.0.0 <6.0.0"), ">=5.0.0 <6.0.0");
  assert.throws(() => marketSemverRangeSchema.parse("not-a-range"));
});

test("slot, runtime report, transfer, preflight, stage, and uninstall schemas round-trip cleanly", () => {
  const slot = enginePluginSlotSchema.parse({
    engineId: "kimi-cli",
    active: "rev-20261217-1",
    next: null,
    pendingRemove: false,
  });
  assert.equal(slot.active, "rev-20261217-1");
  assert.throws(() =>
    enginePluginSlotSchema.parse({
      engineId: "kimi-cli",
      active: { revisionId: "rev-1", marketId: SAMPLE_MARKET_ID },
      next: null,
      pendingRemove: false,
    }),
  );

  const report = enginePluginRuntimeReportSchema.parse({
    expectedApiVersion: 1,
    runtimeArchitecture: "arm64",
    builtInEngines: ["claude-code", "codex", "dsh", "pi"],
    plugins: [
      {
        kind: "execution-engine-adapter",
        engineId: "kimi-cli",
        displayName: "Kimi CLI",
        runtimeStatus: "loaded",
        loadedMarketId: SAMPLE_MARKET_ID,
        loadedVersion: "1.2.0",
        loadedChecksum: SAMPLE_CHECKSUM,
        declaredApiVersion: "1",
        expectedApiVersion: 1,
        architectures: ["arm64"],
        pendingStatus: "active",
        diskPresent: true,
        diskMarketId: SAMPLE_MARKET_ID,
        diskVersion: "1.2.0",
        diskPlatformRange: ">=5.0.0 <6.0.0",
        diskSourceLevel: "public",
        diskChecksum: SAMPLE_CHECKSUM,
        diskTitle: "Kimi CLI Adapter",
        diskDeclaredApiVersion: "1",
        diskArchitectures: ["arm64"],
        restartRequired: false,
        restartService: "agent-runtime",
      },
    ],
  });
  assert.equal(report.plugins.length, 1);

  assert.deepEqual(enginePluginTransferQuerySchema.parse({}), { operation: "install" });
  const query = enginePluginTransferQuerySchema.parse({
    operation: "upgrade",
    expectedMarketId: SAMPLE_MARKET_ID,
    expectedVersion: "1.3.0",
    expectedChecksum: SAMPLE_CHECKSUM,
    expectedEngineId: "kimi-cli",
  });
  assert.equal(query.operation, "upgrade");

  const preflight = enginePluginPreflightResultSchema.parse({
    engineId: "kimi-cli",
    displayName: "Kimi CLI",
    marketId: SAMPLE_MARKET_ID,
    version: "1.3.0",
    platformRange: ">=5.0.0 <6.0.0",
    sourceLevel: "public",
    checksum: SAMPLE_CHECKSUM,
    title: "Kimi CLI Adapter",
    declaredApiVersion: 1,
    expectedApiVersion: 1,
    architectures: ["arm64"],
    runtimeArchitecture: "arm64",
    issues: [],
    impacts: [{ code: "ENGINE_PLUGIN_RESTART_REQUIRED", message: "Restart agent-runtime." }],
  });
  assert.equal(preflight.declaredApiVersion, 1);

  const stage = enginePluginStageResultSchema.parse({
    engineId: "kimi-cli",
    displayName: "Kimi CLI",
    marketId: SAMPLE_MARKET_ID,
    version: "1.3.0",
    checksum: SAMPLE_CHECKSUM,
    slot,
    pendingStatus: "pending_replace",
    restartRequired: true,
    restartService: "agent-runtime",
  });
  assert.equal(stage.restartRequired, true);

  const uninstallPreflightReq = enginePluginUninstallPreflightRequestSchema.parse({
    engineId: "kimi-cli",
    expectedMarketId: SAMPLE_MARKET_ID,
  });
  assert.equal(uninstallPreflightReq.expectedMarketId, SAMPLE_MARKET_ID);
  assert.equal(
    enginePluginUninstallPreflightResultSchema.parse({
      engineId: "kimi-cli",
      blockingRunCount: 0,
      historicalSessionCount: 3,
      issues: [],
      impacts: [],
    }).historicalSessionCount,
    3,
  );

  assert.equal(
    enginePluginUninstallRequestSchema.parse({ engineId: "kimi-cli" }).engineId,
    "kimi-cli",
  );
  assert.equal(
    enginePluginUninstallResultSchema.parse({
      engineId: "kimi-cli",
      slot: null,
      pendingStatus: null,
      restartRequired: false,
      restartService: "agent-runtime",
    }).pendingStatus,
    null,
  );

  // Verify marketPluginRuntimeFactSchema covers diskArchitectures, diskProblem, and displayName for execution engines.
  const fact = marketPluginRuntimeFactSchema.parse({
    kind: "execution-engine-adapter",
    pluginId: "kimi-cli",
    displayName: "Kimi CLI",
    runtimeStatus: "loaded",
    pendingStatus: "pending_replace",
    diskPresent: true,
    diskMarketId: SAMPLE_MARKET_ID,
    diskVersion: "1.3.0",
    diskChecksum: SAMPLE_CHECKSUM,
    diskDeclaredApiVersion: "1",
    diskArchitectures: ["arm64"],
    diskProblem: "Corrupted slot metadata",
    architectures: ["amd64", "arm64"],
    runtimeArchitecture: "arm64",
    restartRequired: true,
    restartService: "agent-runtime",
  });
  assert.deepEqual(fact.diskArchitectures, ["arm64"]);
  assert.equal(fact.diskProblem, "Corrupted slot metadata");

  // Verify marketInstallationSchema allows omitting acquisition for disk-synthesized plugins.
  const diskInstallation = marketInstallationSchema.parse({
    instanceId: "00000000-0000-4000-8000-000000000001",
    id: SAMPLE_MARKET_ID,
    version: "1.3.0",
    platformRange: ">=5.0.0 <6.0.0",
    checksum: SAMPLE_CHECKSUM,
    sourceLevel: "public",
    scope: { kind: "deployment" },
    inputs: {},
    products: [{ kind: "execution-engine-adapter", id: "kimi-cli", version: "1.3.0", ownership: "installed" }],
    grants: [],
  });
  assert.equal(diskInstallation.acquisition, undefined);
});

test("accepts external opencode execution engine package while keeping built-in collision rejection contract", () => {
  const builtInEngines = ["claude-code", "codex", "dsh", "pi"] as const;
  const builtInSet = new Set<string>(builtInEngines);
  const opencodeMarketId = "ontoplato:execution-engine-adapter:opencode";

  assert.equal(executionEngineIdSchema.parse("opencode"), "opencode");
  assert.equal(builtInSet.has("opencode"), false);

  const opencodeDeclaration = executionEngineAdapterDeclarationSchema.parse({
    apiVersion: 1,
    engineId: "opencode",
    displayName: "OpenCode",
    architectures: ["amd64", "arm64"],
  });
  assert.equal(opencodeDeclaration.engineId, "opencode");

  const opencodePreflight = enginePluginPreflightResultSchema.parse({
    engineId: "opencode",
    displayName: "OpenCode",
    marketId: opencodeMarketId,
    version: "2.5.1",
    platformRange: ">=5.0.0 <6.0.0",
    sourceLevel: "public",
    checksum: SAMPLE_CHECKSUM,
    title: "OpenCode Execution Engine Adapter",
    declaredApiVersion: 1,
    expectedApiVersion: 1,
    architectures: ["amd64", "arm64"],
    runtimeArchitecture: "arm64",
    issues: [],
    impacts: [{ code: "ENGINE_PLUGIN_RESTART_REQUIRED", message: "Restart agent-runtime." }],
  });
  assert.deepEqual(opencodePreflight.issues, []);

  // Built-in engine IDs remain reserved and must be reported as ENGINE_PLUGIN_BUILTIN_CONFLICT.
  for (const builtInId of builtInEngines) {
    assert.equal(builtInSet.has(builtInId), true);
    const conflictPreflight = enginePluginPreflightResultSchema.parse({
      engineId: builtInId,
      displayName: builtInId,
      marketId: `ontoplato:execution-engine-adapter:${builtInId}`,
      version: "1.0.0",
      platformRange: ">=5.0.0 <6.0.0",
      sourceLevel: "public",
      checksum: SAMPLE_CHECKSUM,
      title: `Colliding ${builtInId}`,
      declaredApiVersion: 1,
      expectedApiVersion: 1,
      architectures: ["amd64", "arm64"],
      runtimeArchitecture: "arm64",
      issues: [
        {
          code: "ENGINE_PLUGIN_BUILTIN_CONFLICT",
          message: `Execution engine id "${builtInId}" is reserved by a built-in execution engine`,
          params: { engineId: builtInId },
        },
      ],
      impacts: [],
    });
    assert.equal(conflictPreflight.issues[0]?.code, "ENGINE_PLUGIN_BUILTIN_CONFLICT");
  }

  const reportWithExternalOpenCode = enginePluginRuntimeReportSchema.parse({
    expectedApiVersion: 1,
    runtimeArchitecture: "amd64",
    builtInEngines: [...builtInEngines],
    plugins: [
      {
        kind: "execution-engine-adapter",
        engineId: "opencode",
        displayName: "OpenCode",
        runtimeStatus: "loaded",
        loadedMarketId: opencodeMarketId,
        loadedVersion: "2.5.1",
        loadedChecksum: SAMPLE_CHECKSUM,
        declaredApiVersion: "1",
        expectedApiVersion: 1,
        architectures: ["amd64", "arm64"],
        pendingStatus: "active",
        diskPresent: true,
        diskMarketId: opencodeMarketId,
        diskVersion: "2.5.1",
        diskPlatformRange: ">=5.0.0 <6.0.0",
        diskSourceLevel: "public",
        diskChecksum: SAMPLE_CHECKSUM,
        diskTitle: "OpenCode Execution Engine Adapter",
        diskDeclaredApiVersion: "1",
        diskArchitectures: ["amd64", "arm64"],
        restartRequired: false,
        restartService: "agent-runtime",
      },
    ],
  });
  assert.deepEqual(reportWithExternalOpenCode.builtInEngines, [...builtInEngines]);
  assert.equal(reportWithExternalOpenCode.plugins[0]?.engineId, "opencode");

  const installation = marketInstallationSchema.parse({
    instanceId: "00000000-0000-4000-8000-000000000002",
    id: opencodeMarketId,
    version: "2.5.1",
    platformRange: ">=5.0.0 <6.0.0",
    checksum: SAMPLE_CHECKSUM,
    sourceLevel: "public",
    scope: { kind: "deployment" },
    inputs: {},
    products: [{ kind: "execution-engine-adapter", id: "opencode", version: "2.5.1", ownership: "installed" }],
    grants: [],
  });
  assert.equal(installation.products[0]?.id, "opencode");
});
