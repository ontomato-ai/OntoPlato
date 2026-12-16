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
import { panelReadInputMatches, panelRecordSchema } from "@ontomato/contracts/panel-projection";
import { productCatalogueTypes } from "@ontomato/contracts/read-owners/products";
import { HttpError } from "../../../utils/errors";
import type { AssistantCredentials } from "../../../utils/assistant-credentials";
import { createMarketPackage, projectMarketIndexEntry, type MarketIndex } from "../manifest";
import { marketDataReads } from "../panel-capability";
import { marketUpgradePreflightRows } from "../panel-rows";
import { parseTargetBuiltinsParam, runPlatformUpgradePreflight } from "../upgrade-preflight";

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

const domainCredentials: AssistantCredentials = {
  token: "token-domain-a",
  locale: "en",
};

const zhCredentials: AssistantCredentials = {
  token: "token-domain-a",
  locale: "zh-CN",
};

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
  inputs?: unknown[];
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
    inputs: overrides.inputs ?? [],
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
    if (existing) {
      existing.versions.push(...projected.versions);
    } else {
      entriesById.set(projected.id, projected);
    }
  }
  return { source, entries: [...entriesById.values()] };
}

function mockFetchForIndexes(indexes: Partial<Record<"public" | "private", MarketIndex | { status: number }>>): typeof globalThis.fetch {
  return (async (input: Parameters<typeof globalThis.fetch>[0]) => {
    const url = String(input);
    if (url === PUBLIC_INDEX_URL) {
      const target = indexes.public;
      if (!target) return new Response("not found", { status: 404 });
      if ("status" in target) return new Response("error", { status: target.status });
      return new Response(JSON.stringify(target), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url === PRIVATE_INDEX_URL) {
      const target = indexes.private;
      if (!target) return new Response("not found", { status: 404 });
      if ("status" in target) return new Response("error", { status: target.status });
      return new Response(JSON.stringify(target), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return new Response("unexpected url", { status: 500 });
  }) as typeof globalThis.fetch;
}

describe("platform upgrade preflight", () => {
  it("rejects bare dev, rc, latest and floating channel tags while accepting exact tags, commits, and digests", async () => {
    const emptyInventory = async () => ({
      scope: { kind: "domain" as const, domainId: "domain-a" },
      installations: [],
      deploymentDependencies: [],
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
      }, [], deps);
      expect(marketPlatformUpgradePreflightResponseSchema.parse(report)).toEqual(report);
      expect(report.currentVersion).toBe("5.0.0-ci1.1-g123456789abc");
      expect(report.targetRelease).toBe(goodRelease);
      expect(report.targetVersion).toBe("5.1.0");
    }
  });

  it("classifies compatible, platform_incompatible with range-only candidate, dependency_mismatch, input_mapping_required, candidate_unconfirmed, and builtin_absorbed", async () => {
    const depId = "example:component-package:charts";
    const depInstanceId = "11111111-1111-4111-8111-111111111111";

    const appV2 = buildPackageZip({
      id: "example:application:sales",
      kind: "application",
      version: "2.0.0",
      platformRange: "^6.0.0",
      title: "Sales App",
      inputs: [{
        key: "region",
        title: "Region",
        type: "site",
        inputType: "OBJECT_TYPE",
        constraints: {},
        required: true,
        usePoints: ["panel:main"],
      }],
    });

    const publicIndex = makeIndex("public", [appV2.zip]);
    const fetch = mockFetchForIndexes({ public: publicIndex });

    const installations: MarketInstallation[] = [
      // 1. Compatible application (no package deps, range supports 6.0.0)
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1",
        id: "example:application:ready",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
      }),
      // 2. Platform incompatible application with a range-only catalog candidate
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2",
        id: "example:application:sales",
        version: "1.0.0",
        platformRange: "^5.0.0",
      }),
      // 3. Application whose deployment dependency is incompatible with 6.0.0
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3",
        id: "example:application:uses-charts",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
        inputs: {
          charts: {
            id: depId,
            scope: { kind: "deployment" },
            installationId: depInstanceId,
            inputType: "PACKAGE",
            usePoints: ["panel:chart"],
          },
        },
      }),
      // 4. Non-application plugin with matching platformRange -> owner SPI/runtime facts unconfirmed in 1b
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4",
        id: "example:identity-plugin:sso",
        version: "1.0.0",
        platformRange: ">=5.0.0 <7.0.0",
        products: [{ kind: "IDENTITY_PLUGIN", id: "sso", version: "1.0.0", ownership: "installed" }],
      }),
      // 5. Package absorbed into target release builtins (even though its old platformRange is ^5.0.0)
      makeInstallation({
        instanceId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa5",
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
      [],
      {
        readInventory: async () => ({
          scope: { kind: "domain", domainId: "domain-a" },
          installations,
          deploymentDependencies: [{
            instanceId: depInstanceId,
            id: depId,
            version: "1.0.0",
            platformRange: "^5.0.0",
            checksum: `sha256:${"c".repeat(64)}`,
            sourceLevel: "public",
            scope: { kind: "deployment" },
          }],
        }),
        currentVersion: () => "5.0.0",
        sourceDeps: { env: makeEnv(), fetch },
      },
    );

    expect(marketPlatformUpgradePreflightResponseSchema.parse(report)).toEqual(report);
    const byId = new Map(report.rows.map(row => [row.id, row]));

    expect(byId.get("example:application:ready")?.verdict).toBe("compatible");
    expect(byId.get("example:application:ready")?.unconfirmedFacts).toContain("target_sdk");

    const sales = byId.get("example:application:sales")!;
    expect(sales.verdict).toBe("platform_incompatible");
    expect(sales.candidates).toHaveLength(1);
    expect(sales.candidates[0]).toMatchObject({
      source: "public",
      id: "example:application:sales",
      version: "2.0.0",
      matchLevel: "range_only",
      ownerConfirmed: false,
      unmappedInputs: ["region"],
    });
    expect(sales.candidates[0]!.unconfirmedFacts).toEqual(expect.arrayContaining(["range_only_candidate", "target_sdk", "runtime_facts"]));

    expect(byId.get("example:application:uses-charts")?.verdict).toBe("dependency_mismatch");

    const plugin = byId.get("example:identity-plugin:sso")!;
    expect(plugin.verdict).toBe("candidate_unconfirmed");
    expect(plugin.unconfirmedFacts).toEqual(expect.arrayContaining(["owner_spi", "runtime_facts"]));

    const absorbed = byId.get("example:application:census-bi")!;
    expect(absorbed.verdict).toBe("builtin_absorbed");
    expect(absorbed.handoff?.builtinId).toBe("census-bi");
    expect(absorbed.handoff?.guidance).toBe("Verify Census BI entries and switch domain users to the built-in application.");
    expect(absorbed.handoff?.checklist.length).toBeGreaterThanOrEqual(4);
  });

  it("requires an exact id+version+checksum artifact to confirm dependency constraints and detects input mapping gaps offline", async () => {
    const depId = "example:component-package:charts";
    const depInstanceId = "22222222-2222-4222-8222-222222222222";

    const originalApp = buildPackageZip({
      id: "example:application:report",
      kind: "application",
      version: "1.0.0",
      platformRange: "^5.0.0",
      inputs: [{
        key: "charts",
        title: "Charts",
        type: "package",
        id: depId,
        versionRange: "^1.0.0",
        scopes: ["deployment"],
        uses: ["BarChart"],
        required: true,
        usePoints: ["panel:main"],
      }],
    });

    const wrongChecksumApp = buildPackageZip({
      id: "example:application:report",
      kind: "application",
      version: "1.0.0",
      platformRange: "^5.0.0",
      payload: { "README.txt": "tampered" },
      inputs: [],
    });

    const upgradeV2 = buildPackageZip({
      id: "example:application:legacy",
      kind: "application",
      version: "2.0.0",
      platformRange: "^6.0.0",
      inputs: [{
        key: "warehouse",
        title: "Warehouse",
        type: "site",
        inputType: "OBJECT_TYPE",
        constraints: {},
        required: true,
        usePoints: ["panel:main"],
      }],
    });

    const installations: MarketInstallation[] = [
      makeInstallation({
        instanceId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1",
        id: "example:application:report",
        version: "1.0.0",
        platformRange: "^5.0.0",
        checksum: originalApp.checksum,
        inputs: {
          charts: {
            id: depId,
            scope: { kind: "deployment" },
            installationId: depInstanceId,
            inputType: "PACKAGE",
            usePoints: ["panel:main"],
          },
        },
      }),
      makeInstallation({
        instanceId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2",
        id: "example:application:legacy",
        version: "1.0.0",
        platformRange: "^5.0.0",
        inputs: {},
      }),
    ];

    const deploymentDependencies = [{
      instanceId: depInstanceId,
      id: depId,
      version: "1.2.0",
      platformRange: "^5.0.0",
      checksum: `sha256:${"d".repeat(64)}`,
      sourceLevel: "public" as const,
      scope: { kind: "deployment" as const },
    }];

    const deps = {
      readInventory: async () => ({
        scope: { kind: "domain" as const, domainId: "domain-a" },
        installations,
        deploymentDependencies,
      }),
      currentVersion: () => "5.0.0",
      sourceDeps: { env: { ONTOPLATO_MARKET_PUBLIC_INDEX_URL: "", ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL: "" } },
      checkApplicationPayload: async () => {},
    };

    // Without matching original artifact (supplying wrong checksum), dependency constraints cannot be confirmed.
    const withoutOriginal = await runPlatformUpgradePreflight(
      zhCredentials,
      { targetRelease: "v5.1.0", targetVersion: "5.1.0", targetBuiltins: { builtins: [] } },
      [wrongChecksumApp.zip],
      deps,
    );
    const reportRowMissing = withoutOriginal.rows.find(row => row.id === "example:application:report")!;
    expect(reportRowMissing.verdict).toBe("candidate_unconfirmed");
    expect(reportRowMissing.unconfirmedFacts).toContain("original_declaration");
    expect(reportRowMissing.reason).toContain("无法确认依赖约束");

    // With exact matching original artifact, dependency constraint ^1.0.0 is confirmed against charts@1.2.0.
    const withOriginal = await runPlatformUpgradePreflight(
      domainCredentials,
      { targetRelease: "v5.1.0", targetVersion: "5.1.0", targetBuiltins: { builtins: [] } },
      [originalApp.zip],
      deps,
    );
    expect(withOriginal.rows.find(row => row.id === "example:application:report")?.verdict).toBe("compatible");

    // Offline prepared upgrade artifact 2.0.0 for 6.0.0 with new required input reports input_mapping_required.
    const offlineUpgrade = await runPlatformUpgradePreflight(
      domainCredentials,
      { targetRelease: "v6.0.0", targetVersion: "6.0.0", targetBuiltins: { builtins: [] } },
      [upgradeV2.zip],
      {
        ...deps,
        checkApplicationPayload: async () => {
          throw new HttpError(400, "SDK mismatch", "APPLICATION_PACKAGE_INCOMPATIBLE_SDK");
        },
      },
    );
    const legacyRow = offlineUpgrade.rows.find(row => row.id === "example:application:legacy")!;
    expect(legacyRow.verdict).toBe("input_mapping_required");
    expect(legacyRow.unmappedInputs).toEqual(["warehouse"]);
    expect(legacyRow.candidates[0]).toMatchObject({
      source: "file",
      id: "example:application:legacy",
      version: "2.0.0",
      matchLevel: "artifact_checked",
      ownerConfirmed: false,
    });
    expect(legacyRow.candidates[0]!.unconfirmedFacts).toContain("target_sdk");
  });

  it("never leaks upstream URLs or private tokens in preflight responses or panel rows", async () => {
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
          deploymentDependencies: [],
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

    const rows = await marketUpgradePreflightRows(
      { ...report, callerScope: { kind: "deployment" } },
      [installation],
      domainCredentials,
    );
    expect(rows).toHaveLength(1);
    const parsedRow = panelRecordSchema.parse(rows[0]);
    const serializedRows = JSON.stringify(parsedRow);
    expect(serializedRows).not.toContain("private-market.example.com");
    expect(serializedRows).not.toContain(SECRET_TOKEN);
    expect(parsedRow.fields.verdict).toBe("platform_incompatible");
    expect(parsedRow.tones?.verdict).toBe("danger");
  });

  it("registers platform:Market.platformUpgradePreflight with matching parameter contracts", () => {
    const declaration = productCatalogueTypes[MARKET]?.reads?.platformUpgradePreflight;
    expect(declaration).toBeDefined();
    expect(declaration?.source).toBe("type");
    expect(declaration?.parameterMode).toBe("fixed");
    if (declaration?.parameterMode === "fixed") {
      expect(declaration.requiredParams).toEqual(["targetRelease", "targetVersion", "targetBuiltins"]);
    }
    expect(panelReadInputMatches("marketTargetRelease", { kind: "scalar", type: "string" })).toBe(true);
    expect(panelReadInputMatches("marketTargetBuiltins", { kind: "scalar", type: "string" })).toBe(true);
    expect(panelReadInputMatches("marketTargetBuiltins", { kind: "json" })).toBe(true);
    expect(marketDataReads.some(read => read.typeId === MARKET && read.method === "platformUpgradePreflight")).toBe(true);

    expect(parseTargetBuiltinsParam('{"builtins":[]}', "en")).toEqual({ builtins: [] });
    expect(() => parseTargetBuiltinsParam("{bad-json", "en")).toThrow(HttpError);
  });
});
