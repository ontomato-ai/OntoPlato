import AdmZip from "adm-zip";
import { describe, expect, it, vi } from "vitest";
import type { MarketInstallationStore } from "../installation-store";
import { MarketInstaller } from "../installer";
import type { MarketOwner } from "../owners";
import { resolveMarketDependencies, type MarketRequirement } from "../dependencies";
import { marketPayloadChecksum, parseMarketManifest, readMarketPackage, supportsMarketPlatform } from "../manifest";

function artifact(name: string, version: string) {
  return {
    id: `example:skill:${name}`,
    kind: "skill",
    version,
    platformRange: "^5.0.0",
    title: name,
    description: "Example skill",
    provides: ["run"],
    inputs: [],
    checksum: marketPayloadChecksum(new Map()),
    sourceLevel: "public",
    maintainer: { name: "Example", contact: "https://example.com/contact" },
  };
}

function candidate(name: string, version: string) {
  return { manifest: parseMarketManifest(artifact(name, version)) };
}

function demand(from: ReturnType<typeof candidate>, to: ReturnType<typeof candidate>, range: string): MarketRequirement {
  return {
    id: to.manifest.id, from: { id: from.manifest.id, version: from.manifest.version },
    input: to.manifest.id, required: true, versionRange: range, scopes: ["domain"], uses: ["run"],
  };
}

describe("market manifest", () => {
  it("uses the platform version core while keeping package prereleases explicit", () => {
    expect(supportsMarketPlatform(">=5.0.0 <5.1.0", "5.0.0-rc.24")).toBe(true);
    expect(supportsMarketPlatform(">=5.0.0 <5.1.0", "5.1.0-dev-ci100.1-gabcdef")).toBe(false);
    expect(supportsMarketPlatform(">=5.0.0-rc.20 <5.1.0", "5.0.0-ci100.1-gabcdef")).toBe(true);
  });

  it("verifies file bytes independently of archive order and wrapper directory", () => {
    const skill = Buffer.from("example skill");
    const data = Buffer.from([0x01, 0x02]);
    const checksum = marketPayloadChecksum(new Map([["files/data.bin", data], ["SKILL.md", skill]]));
    const archive = (payload: Buffer) => {
      const zip = new AdmZip();
      zip.addFile("example/SKILL.md", skill);
      zip.addFile("example/files/data.bin", payload);
      zip.addFile("example/ontoplato-market.json", Buffer.from(JSON.stringify({ ...artifact("demo", "1.0.0"), checksum })));
      return zip.toBuffer();
    };
    expect(readMarketPackage(archive(data)).files.get("SKILL.md")).toEqual(skill);
    expect(() => readMarketPackage(archive(Buffer.from([0x01, 0x03])))).toThrow(/checksum/u);
  });
});

describe("market dependencies", () => {
  it("intersects all constraints and drops the requirements of a superseded selected version", async () => {
    const root = candidate("root", "1.0.0");
    const a1 = candidate("a", "1.0.0");
    const a2 = candidate("a", "2.0.0");
    const b = candidate("b", "1.0.0");
    const c1 = candidate("c", "1.0.0");
    const c2 = candidate("c", "2.0.0");
    const demands = new Map([
      [root, [demand(root, a1, "*"), demand(root, b, "^1.0.0")]],
      [a1, [demand(a1, c1, "^1.0.0")]],
      [a2, [demand(a2, c1, "^2.0.0")]],
      [b, [demand(b, a1, "^1.0.0"), demand(b, c1, "^1.0.0")]],
    ]);
    const graph = await resolveMarketDependencies(root, [root, a1, a2, b, c1, c2], "domain",
      "5.0.0", item => demands.get(item) ?? []);
    expect(graph.ordered).toEqual([c1, a1, b, root]);
  });

  it("reports both requirements at a conflict without searching a lower version of the requester", async () => {
    const root = candidate("root", "1.0.0");
    const a1 = candidate("a", "1.0.0");
    const a2 = candidate("a", "2.0.0");
    const b = candidate("b", "1.0.0");
    const c = candidate("c", "1.0.0");
    const demands = new Map([
      [root, [demand(root, a1, "*"), demand(root, b, "*")]],
      [a2, [demand(a2, c, "^2.0.0")]],
      [b, [demand(b, c, "^1.0.0")]],
    ]);
    await expect(resolveMarketDependencies(root, [root, a1, a2, b, c], "domain",
      "5.0.0", item => demands.get(item) ?? [])).rejects.toMatchObject({
      code: "MARKET_DEPENDENCY_CONFLICT",
      details: {
        id: c.manifest.id,
        constraints: [
          { from: { id: a2.manifest.id, version: "2.0.0" }, versionRange: "^2.0.0" },
          { from: { id: b.manifest.id, version: "1.0.0" }, versionRange: "^1.0.0" },
        ],
      },
    });
  });
});

describe("market writes", () => {
  it("keeps a completed dependency when applying its consumer fails", async () => {
    const dependency = candidate("dependency", "1.0.0");
    const consumer = {
      manifest: parseMarketManifest({
        ...artifact("consumer", "1.0.0"),
        inputs: [{
          type: "package", key: "dependency", title: "Dependency", required: true, usePoints: ["run"],
          id: dependency.manifest.id, versionRange: "^1.0.0", scopes: ["domain"], uses: ["run"],
        }],
      }),
    };
    const files = new Map<string, Uint8Array>();
    const root = { ...consumer, files };
    const packages = [{ ...dependency, files }, root];
    const install = vi.fn<Parameters<MarketOwner["installOrReplace"]>, ReturnType<MarketOwner["installOrReplace"]>>().mockImplementation(async ({ installation, dependencies }) => {
      if (installation.id === root.manifest.id) {
        expect(dependencies.get("dependency")?.id).toBe(dependency.manifest.id);
        throw new Error("Consumer publication was refused");
      }
      return {
        products: [{ kind: "skill", id: "installed-dependency", version: "1.0.0", ownership: "installed" }],
        grants: [], restartRequired: false,
      };
    });
    const scope = { kind: "domain", domainId: "domain-a" } as const;
    const actor = { userId: "author", userName: "Author", roles: [], scope, credentials: {} };
    const save = vi.fn<Parameters<MarketInstallationStore["save"]>, ReturnType<MarketInstallationStore["save"]>>().mockImplementation(async (_credentials, installation) => installation);
    const installer = new MarketInstaller(new Map([["skill", {
      recording: "after-owner",
      preflight: async () => ({ candidates: new Map(), issues: [], impacts: [] }),
      installOrReplace: install,
      preflightUninstall: vi.fn(),
      uninstall: vi.fn(),
    }]]), { save, changeScope: vi.fn(), list: vi.fn(), get: vi.fn(), delete: vi.fn() }, () => "5.0.0");

    await expect(installer.apply(actor, { operation: "install", artifact: {
      id: root.manifest.id, version: root.manifest.version,
    } }, packages, "file")).rejects.toMatchObject({
      failed: { id: root.manifest.id },
      ownerApplied: false,
      completed: [{ installation: { id: dependency.manifest.id, scope } }],
      cause: { message: "Consumer publication was refused" },
    });
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledWith(actor.credentials, expect.objectContaining({ id: dependency.manifest.id }), false);
  });
});
