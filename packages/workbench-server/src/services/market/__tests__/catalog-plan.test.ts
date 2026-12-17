import { describe, expect, it } from "vitest";
import { planMarketCatalog, type MarketCatalogPlanRequest } from "../catalog-plan";
import { marketArtifactChecksum, marketArtifactPath, type MarketIndex, type MarketIndexEntry, type MarketIndexVersion, type MarketSource } from "../manifest";

const rootId = "example:application:root";
const dependencyId = "vendor:skill:dependency";
const sharedId = "common:skill:shared";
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
    id, kind: id === rootId ? "application" : "skill",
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
  ] as const)("selects $expected when the second requirement accepts $scopes", async ({ scopes, expected }) => {
    await expect(planMarketCatalog([{
      source: "public",
      entries: [
        entry("public", rootId, [{ inputs: [demand(dependencyId), demand(sharedId, ["domain", "deployment"])] }]),
        entry("public", dependencyId, [{ inputs: [demand(sharedId, [...scopes])] }]),
        entry("public", sharedId),
      ],
    }], request("public"))).resolves.toMatchObject([{ id: sharedId, scope: expected }, { id: dependencyId }, { id: rootId }]);
  });

  it("reports both scope constraints when a required dependency has no common scope", async () => {
    await expect(planMarketCatalog([{
      source: "public",
      entries: [
        entry("public", rootId, [{ inputs: [demand(dependencyId), demand(sharedId, ["deployment"])] }]),
        entry("public", dependencyId, [{ inputs: [demand(sharedId, ["domain"])] }]),
        entry("public", sharedId),
      ],
    }], request("public"))).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT",
      details: {
        id: sharedId,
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
});
