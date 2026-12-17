import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  MARKET_KIND_SCOPES, marketKindSchema, marketKindSupportsScope, type MarketKind, type MarketScopeKind,
} from "@ontomato/contracts/market";
import { planMarketCatalog, type MarketCatalogPlanRequest } from "../catalog-plan";
import {
  marketArtifactChecksum, marketArtifactPath, marketKindOf, MarketPackageError,
  type MarketIndex, type MarketIndexEntry, type MarketIndexVersion, type MarketSource,
} from "../manifest";

const rootId = "example:application:root";
const dependencyId = "vendor:skill:dependency";
const sharedId = "common:skill:shared";
const sharedComponentId = "common:component-package:shared";
const version = "1.0.0";

type PackageInput = Extract<MarketIndexVersion["inputs"][number], { type: "package" }>;

function demand(id: string, scopes: PackageInput["scopes"] = ["domain"]): PackageInput {
  return {
    id, scopes, type: "package", key: id, title: id, required: true,
    versionRange: "*", uses: ["run"], usePoints: ["run"],
  };
}

function entry(source: MarketSource, id: string, releases: Array<Partial<MarketIndexVersion>> = [{}]): MarketIndexEntry {
  return {
    id, kind: marketKindOf(id),
    maintainer: { name: "Example", contact: "https://example.com/contact" },
    versions: releases.map(({ version: release = version, ...fields }) => ({
      version: release, platformRange: "^5.0.0", title: id, description: "Catalog package",
      provides: ["run"], inputs: [], archived: false,
      artifact: {
        path: marketArtifactPath(source, { id, version: release }),
        sha256: marketArtifactChecksum(Buffer.from(id)),
      },
      ...fields,
    })),
  };
}

function request(source: MarketSource): MarketCatalogPlanRequest {
  return { root: { source, id: rootId, version }, scope: "domain", platformVersion: "5.0.0" };
}

describe("market catalog dependency plan", () => {
  it("does not resolve a public root's dependency from the private index", async () => {
    await expect(planMarketCatalog([
      { source: "public", entries: [entry("public", rootId, [{ inputs: [demand(dependencyId)] }])] },
      { source: "private", entries: [entry("private", dependencyId)] },
    ], request("public"))).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT", details: { id: dependencyId },
    });
  });

  it("lets a private root use public dependencies while keeping their own requests public", async () => {
    const privateRoot = entry("private", rootId, [{ inputs: [demand(dependencyId), demand(sharedId)] }]);
    const publicDependency = entry("public", dependencyId, [{ inputs: [demand(sharedId)] }]);
    const indexes: MarketIndex[] = [
      { source: "private", entries: [privateRoot, entry("private", sharedId, [{ version: "2.0.0", archived: true }])] },
      { source: "public", entries: [publicDependency, entry("public", sharedId)] },
    ];
    const plan = await planMarketCatalog(indexes, request("private"));
    expect(plan.map(({ id, source, version }) => ({ id, source, version }))).toEqual([
      { id: sharedId, source: "public", version },
      { id: dependencyId, source: "public", version },
      { id: rootId, source: "private", version },
    ]);
    await expect(planMarketCatalog([
      { source: "private", entries: [privateRoot, entry("private", sharedId)] },
      { source: "public", entries: [publicDependency] },
    ], request("private"))).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT",
      details: { id: sharedId, constraints: expect.arrayContaining([expect.objectContaining({ from: { id: dependencyId, version } })]) },
    });
  });

  it("skips archived dependency versions, omits optional dependencies, and still plans an explicitly selected archived root", async () => {
    const optionalInput: PackageInput = {
      ...demand(sharedId),
      required: false,
      disableWhenMissing: ["run"],
    };
    const indexes = [{
      source: "public" as const,
      entries: [
        entry("public", rootId, [
          { version: "0.9.0", archived: true, inputs: [demand(dependencyId)] },
          { version, inputs: [demand(dependencyId), optionalInput] },
        ]),
        entry("public", dependencyId, [{ version: "2.0.0", archived: true }, { version }]),
        entry("public", sharedId),
      ],
    }];
    await expect(planMarketCatalog(indexes, request("public"))).resolves.toMatchObject([
      { id: dependencyId, version }, { id: rootId, version },
    ]);
    await expect(planMarketCatalog(indexes, {
      ...request("public"),
      root: { source: "public", id: rootId, version: "0.9.0" },
    })).resolves.toMatchObject([
      { id: dependencyId, version }, { id: rootId, version: "0.9.0" },
    ]);
  });

  it("rejects the same coordinate in two indexes even when one occurrence is archived", async () => {
    await expect(planMarketCatalog([
      { source: "public", entries: [entry("public", rootId), entry("public", dependencyId)] },
      { source: "private", entries: [entry("private", dependencyId, [{ archived: true }])] },
    ], request("public"))).rejects.toThrow(`Market coordinate occurs in more than one index: ${dependencyId}@${version}`);
  });

  it.each([
    { scopes: ["domain", "deployment"], expected: "domain" },
    { scopes: ["deployment"], expected: "deployment" },
  ] as const)("selects $expected for a dual-scope component-package when the second requirement accepts $scopes", async ({ scopes, expected }) => {
    await expect(planMarketCatalog([{
      source: "public",
      entries: [
        entry("public", rootId, [{ inputs: [demand(dependencyId), demand(sharedComponentId, ["domain", "deployment"])] }]),
        entry("public", dependencyId, [{ inputs: [demand(sharedComponentId, [...scopes])] }]),
        entry("public", sharedComponentId),
      ],
    }], request("public"))).resolves.toMatchObject([{ id: sharedComponentId, scope: expected }, { id: dependencyId }, { id: rootId }]);
  });

  it("intersects dependency scopes with MARKET_KIND_SCOPES, rejecting skill@deployment while allowing component-package@deployment", async () => {
    await expect(planMarketCatalog([{
      source: "public",
      entries: [
        entry("public", rootId, [{ inputs: [demand(sharedId, ["deployment"])] }]),
        entry("public", sharedId),
      ],
    }], request("public"))).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT",
      details: {
        id: sharedId,
        constraints: [expect.objectContaining({ from: { id: rootId, version }, scopes: ["deployment"] })],
      },
    });

    await expect(planMarketCatalog([{
      source: "public",
      entries: [
        entry("public", rootId, [{ inputs: [demand(sharedComponentId, ["deployment"])] }]),
        entry("public", sharedComponentId),
      ],
    }], request("public"))).resolves.toMatchObject([
      { id: sharedComponentId, scope: "deployment" },
      { id: rootId, scope: "domain" },
    ]);

    const adapterId = "vendor:data-adapter:warehouse";
    await expect(planMarketCatalog([{
      source: "public",
      entries: [
        entry("public", rootId, [{ inputs: [demand(adapterId, ["domain"])] }]),
        entry("public", adapterId),
      ],
    }], request("public"))).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT",
      details: { id: adapterId },
    });
  });

  it("reports both scope constraints when a required dependency has no common scope", async () => {
    await expect(planMarketCatalog([{
      source: "public",
      entries: [
        entry("public", rootId, [{ inputs: [demand(dependencyId), demand(sharedComponentId, ["deployment"])] }]),
        entry("public", dependencyId, [{ inputs: [demand(sharedComponentId, ["domain"])] }]),
        entry("public", sharedComponentId),
      ],
    }], request("public"))).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT",
      details: {
        id: sharedComponentId,
        constraints: expect.arrayContaining([
          expect.objectContaining({ from: { id: rootId, version }, scopes: ["deployment"] }),
          expect.objectContaining({ from: { id: dependencyId, version }, scopes: ["domain"] }),
        ]),
      },
    });
  });

  it("allows the same publisher across sources and refuses only full package IDs active in both sources", async () => {
    const publicRoot = entry("public", rootId, [{ inputs: [demand(dependencyId)] }]);
    const publicDependency = entry("public", dependencyId);
    const otherPrivateSamePublisher = entry("private", "example:skill:other");
    const otherPrivateDepPublisher = entry("private", "vendor:skill:other");
    const publicIndex = { source: "public" as const, entries: [publicRoot, publicDependency] };

    // Same publisher may maintain distinct public and private packages concurrently.
    await expect(planMarketCatalog([publicIndex, {
      source: "private", entries: [otherPrivateSamePublisher, otherPrivateDepPublisher],
    }], request("public"))).resolves.toMatchObject([
      { id: dependencyId, source: "public", version },
      { id: rootId, source: "public", version },
    ]);

    // Same full package ID unarchived in both sources is refused as root or dependency.
    await expect(planMarketCatalog([publicIndex, {
      source: "private", entries: [entry("private", rootId, [{ version: "2.0.0" }])],
    }], request("public"))).rejects.toThrow(`Market package ${rootId} has unarchived versions in both market sources`);
    await expect(planMarketCatalog([publicIndex, {
      source: "private", entries: [entry("private", dependencyId, [{ version: "2.0.0" }])],
    }], request("public"))).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT",
      message: expect.stringContaining(`Market package ${dependencyId} has unarchived versions in both market sources`),
      details: { id: dependencyId, reason: "packageSourceConflict" },
    });

    // Archiving the old source's version of that ID clears the conflict.
    await expect(planMarketCatalog([publicIndex, {
      source: "private", entries: [entry("private", rootId, [{ version: "0.9.0", archived: true }])],
    }], request("public"))).resolves.toMatchObject([
      { id: dependencyId, source: "public", version },
      { id: rootId, source: "public", version },
    ]);
  });

  it("validates requested scope against the root package kind using the authoritative contract mapping", async () => {
    const expectedScopes: Record<MarketKind, readonly MarketScopeKind[]> = {
      application: ["domain"],
      skill: ["domain"],
      "component-package": ["domain", "deployment"],
      "identity-plugin": ["deployment"],
      "data-adapter": ["deployment"],
      "execution-engine-adapter": ["deployment"],
    };

    for (const kind of marketKindSchema.options) {
      expect(MARKET_KIND_SCOPES[kind]).toEqual(expectedScopes[kind]);
      const id = `example:${kind}:sample`;
      const indexes: MarketIndex[] = [{ source: "public", entries: [entry("public", id)] }];

      for (const scope of ["domain", "deployment"] as const) {
        const planCall = planMarketCatalog(indexes, {
          root: { source: "public", id, version },
          platformVersion: "5.0.0",
          scope,
        });
        if (marketKindSupportsScope(kind, scope)) {
          await expect(planCall).resolves.toMatchObject([{ id, version, scope }]);
        } else {
          await expect(planCall).rejects.toThrow(MarketPackageError);
          await expect(planCall).rejects.toThrow(
            `Market package ${id} (kind '${kind}') does not support scope '${scope}'; allowed scopes: ${expectedScopes[kind].join(", ")}`,
          );
        }
      }
    }
  });

  it("enforces package kind scope validation through market-cli plan", () => {
    const testDir = dirname(fileURLToPath(import.meta.url));
    const repoRoot = resolve(testDir, "../../../../../..");
    const cliPath = resolve(testDir, "../market-cli.ts");
    const tsxLoader = resolve(repoRoot, "packages/contracts/node_modules/tsx/dist/loader.mjs");
    const tempDir = mkdtempSync(join(tmpdir(), "market-cli-plan-scope-"));
    try {
      const pluginId = "example:identity-plugin:sso";
      const appId = "example:application:demo";
      const compId = "example:component-package:widgets";
      const indexFile = join(tempDir, "index.json");
      const index: MarketIndex = {
        source: "public",
        entries: [
          entry("public", pluginId),
          entry("public", appId),
          entry("public", compId),
        ],
      };
      writeFileSync(indexFile, JSON.stringify(index));

      const runPlan = (id: string, scope: MarketScopeKind) => execFileSync(
        process.execPath,
        [
          "--import", tsxLoader, cliPath, "plan",
          "--index", indexFile,
          "--source", "public",
          "--id", id,
          "--version", version,
          "--platform", "5.0.0",
          "--scope", scope,
        ],
        { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] },
      );

      // identity-plugin rejects domain and accepts deployment.
      expect(() => runPlan(pluginId, "domain")).toThrow(
        /does not support scope 'domain'; allowed scopes: deployment/u,
      );
      expect(JSON.parse(runPlan(pluginId, "deployment"))).toMatchObject([
        { id: pluginId, version, scope: "deployment" },
      ]);

      // application rejects deployment and accepts domain.
      expect(() => runPlan(appId, "deployment")).toThrow(
        /does not support scope 'deployment'; allowed scopes: domain/u,
      );
      expect(JSON.parse(runPlan(appId, "domain"))).toMatchObject([
        { id: appId, version, scope: "domain" },
      ]);

      // component-package accepts both domain and deployment.
      expect(JSON.parse(runPlan(compId, "domain"))).toMatchObject([
        { id: compId, version, scope: "domain" },
      ]);
      expect(JSON.parse(runPlan(compId, "deployment"))).toMatchObject([
        { id: compId, version, scope: "deployment" },
      ]);
    } finally {
      rmSync(tempDir, { recursive: true, force: true });
    }
  });
});
