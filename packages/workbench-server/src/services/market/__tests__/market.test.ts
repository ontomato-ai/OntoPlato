import AdmZip from "adm-zip";
import { describe, expect, it, vi } from "vitest";
import type { MarketInstallationStore } from "../installation-store";
import * as installationStore from "../installation-store";
import { MarketInstaller } from "../installer";
import type { MarketOwner } from "../owners";
import { resolveMarketDependencies, type MarketRequirement } from "../dependencies";
import {
  createMarketPackage, hasMarketManifest, hasTopLevelMarketManifest, MARKET_PACKAGE_BYTE_LIMIT,
  MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT, marketPayloadChecksum, parseMarketManifest, readMarketArchiveWithModes,
  readMarketPackage, readMarketPackageAsync, supportsMarketPlatform,
} from "../manifest";
import { marketArchives, marketInstaller, prepareMarketForm, resolveMarketRootCandidates } from "../use-cases";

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

  it("enforces compressed package limit (512 MiB) and extracted limit (768 MiB) independently", async () => {
    expect(MARKET_PACKAGE_BYTE_LIMIT).toBe(512 * 1024 * 1024);
    expect(MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT).toBe(768 * 1024 * 1024);

    // Highly compressible 64 KiB payload compresses to a few hundred bytes.
    const compressible = Buffer.alloc(64 * 1024, 0x61);
    const bytes = createMarketPackage(
      new Map<string, Uint8Array>([
        ["SKILL.md", Buffer.from("---\nname: big\ndescription: Big\n---\n")],
        ["assets/blob.bin", compressible],
      ]),
      {
        id: "example:skill:big",
        kind: "skill",
        version: "1.0.0",
        platformRange: "^5.0.0",
        title: "Big Skill",
        description: "Test independent ZIP limits",
        provides: ["big"],
        inputs: [],
        maintainer: { name: "Example", contact: "https://example.com/contact" },
      },
      "public",
    );
    expect(bytes.byteLength).toBeLessThan(8 * 1024);

    // Succeeds when compressed <= maxPackageBytes (16 KiB) and extracted (~65 KiB) > maxPackageBytes but <= maxExtractedBytes (128 KiB).
    const parsed = readMarketPackage(bytes, { maxPackageBytes: 16 * 1024, maxExtractedBytes: 128 * 1024 });
    expect(parsed.files.get("assets/blob.bin")?.byteLength).toBe(64 * 1024);
    const parsedAsync = await readMarketPackageAsync(bytes, { maxPackageBytes: 16 * 1024, maxExtractedBytes: 128 * 1024 });
    expect(parsedAsync.files.get("assets/blob.bin")?.byteLength).toBe(64 * 1024);
    expect(readMarketArchiveWithModes(bytes, { maxPackageBytes: 16 * 1024, maxExtractedBytes: 128 * 1024 }).files.size).toBe(3);

    // Rejects when extracted size exceeds maxExtractedBytes even though compressed size fits maxPackageBytes.
    expect(() => readMarketPackage(bytes, { maxPackageBytes: 16 * 1024, maxExtractedBytes: 32 * 1024 }))
      .toThrow(/Expanded market ZIP exceeds the size limit/u);
    await expect(readMarketPackageAsync(bytes, { maxPackageBytes: 16 * 1024, maxExtractedBytes: 32 * 1024 }))
      .rejects.toThrow(/Expanded market ZIP exceeds the size limit/u);
    expect(() => readMarketArchiveWithModes(bytes, { maxPackageBytes: 16 * 1024, maxExtractedBytes: 32 * 1024 }))
      .toThrow(/Expanded market ZIP exceeds the size limit/u);

    // Rejects when compressed size exceeds maxPackageBytes even though extracted size fits maxExtractedBytes.
    expect(() => readMarketPackage(bytes, { maxPackageBytes: bytes.byteLength - 1, maxExtractedBytes: 128 * 1024 }))
      .toThrow(/Market ZIP exceeds the size limit/u);
    await expect(readMarketPackageAsync(bytes, { maxPackageBytes: bytes.byteLength - 1, maxExtractedBytes: 128 * 1024 }))
      .rejects.toThrow(/Market ZIP exceeds the size limit/u);
  });

  it("validates explicit directory entries (compression method and wrapper-root containment) in parity with agent-runtime", async () => {
    const skill = Buffer.from("example skill");
    const checksum = marketPayloadChecksum(new Map([["SKILL.md", skill]]));
    const manifestJson = Buffer.from(JSON.stringify({ ...artifact("demo", "1.0.0"), checksum }));

    // Wrapper directory `example/` and nested directory `example/files/` are allowed.
    const validWrapped = new AdmZip();
    validWrapped.addFile("example/", Buffer.alloc(0));
    validWrapped.addFile("example/files/", Buffer.alloc(0));
    validWrapped.addFile("example/SKILL.md", skill);
    validWrapped.addFile("example/ontoplato-market.json", manifestJson);
    const validBytes = validWrapped.toBuffer();
    expect(readMarketPackage(validBytes).files.get("SKILL.md")).toEqual(skill);
    expect((await readMarketPackageAsync(validBytes)).files.get("SKILL.md")).toEqual(skill);

    // Stray empty directory outside the single wrapper directory must be rejected.
    const strayDir = new AdmZip();
    strayDir.addFile("example/", Buffer.alloc(0));
    strayDir.addFile("outside/", Buffer.alloc(0));
    strayDir.addFile("example/SKILL.md", skill);
    strayDir.addFile("example/ontoplato-market.json", manifestJson);
    const strayBytes = strayDir.toBuffer();
    expect(() => readMarketPackage(strayBytes)).toThrow(/Directory is outside the package root/u);
    await expect(readMarketPackageAsync(strayBytes)).rejects.toThrow(/Directory is outside the package root/u);

    // Explicit directory entry with an unsupported compression method (not Stored/Deflate) must be rejected.
    const badMethodDir = new AdmZip();
    const dirEntry = badMethodDir.addFile("example/", Buffer.alloc(0));
    dirEntry.header.method = 99;
    badMethodDir.addFile("example/SKILL.md", skill);
    badMethodDir.addFile("example/ontoplato-market.json", manifestJson);
    const badMethodBytes = badMethodDir.toBuffer();
    expect(() => readMarketPackage(badMethodBytes)).toThrow(/Unsupported ZIP compression method/u);
    await expect(readMarketPackageAsync(badMethodBytes)).rejects.toThrow(/Unsupported ZIP compression method/u);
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
    }]]), { save, list: vi.fn(), get: vi.fn(), delete: vi.fn() }, () => "5.0.0");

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

describe("offline bundle direct upload and root package resolution", () => {
  function packageZip(id: string, kind: "application" | "skill", version: string, inputs: unknown[] = []) {
    const payload = new Map<string, Uint8Array>([["payload.txt", Buffer.from(`${id}@${version}`)]]);
    return createMarketPackage(payload, {
      id, kind, version, platformRange: "^5.0.0", title: id, description: `Description ${id}`,
      provides: ["main"], inputs, maintainer: { name: "Example", contact: "https://example.com" },
    }, "public");
  }

  function bundleZip(entries: Array<[string, Buffer]>) {
    const zip = new AdmZip();
    for (const [name, bytes] of entries) zip.addFile(name, bytes);
    return zip.toBuffer();
  }

  it("unpacks a single-layer offline bundle, verifies inner packages, and rejects nested bundles or over-limit counts", async () => {
    const dep = packageZip("example:skill:dep", "skill", "1.0.0");
    const app = packageZip("example:application:main", "application", "1.0.0", [{
      type: "package", key: "dep", title: "Dep", required: true,
      id: "example:skill:dep", versionRange: "^1.0.0", scopes: ["domain"], uses: ["main"], usePoints: ["run"],
    }]);
    const outer = bundleZip([
      ["01-example-skill-dep-1.0.0.zip", dep],
      ["02-example-application-main-1.0.0.zip", app],
    ]);

    const parsed = await marketArchives([outer], "en");
    expect(parsed.map(item => `${item.manifest.id}@${item.manifest.version}`)).toEqual([
      "example:skill:dep@1.0.0",
      "example:application:main@1.0.0",
    ]);

    // Dependency graph identifies the single root package automatically (independent of file names).
    const resolved = resolveMarketRootCandidates(parsed);
    expect(resolved.autoRoot?.manifest.id).toBe("example:application:main");

    // Nested outer bundle (2 layers) is rejected.
    const nested = bundleZip([["01-nested.zip", outer]]);
    await expect(marketArchives([nested], "en")).rejects.toThrow(/ontoplato-market\.json/u);

    // Bundle exceeding 16 inner packages is rejected.
    const tooMany = bundleZip(Array.from({ length: 17 }, (_, index) => [
      `${String(index + 1).padStart(2, "0")}-pkg.zip`,
      packageZip(`example:skill:pkg-${index}`, "skill", "1.0.0"),
    ]));
    await expect(marketArchives([tooMany], "en")).rejects.toThrow(/17/u);

    // Duplicate package across bundle and loose upload is rejected.
    await expect(marketArchives([outer, dep], "en")).rejects.toThrow(/Duplicate supplied artifact/u);

    // Corrupted inner package fails verification.
    const badInner = bundleZip([["01-bad.zip", Buffer.from("not-a-zip")]]);
    await expect(marketArchives([badInner], "en")).rejects.toThrow(/Cannot read market package ZIP/u);
  });

  it("lists only installable root candidates when multiple independent packages are supplied", async () => {
    const dep = packageZip("example:skill:dep", "skill", "1.0.0");
    const appA = packageZip("example:application:alpha", "application", "1.0.0", [{
      type: "package", key: "dep", title: "Dep", required: true,
      id: "example:skill:dep", versionRange: "^1.0.0", scopes: ["domain"], uses: ["main"], usePoints: ["run"],
    }]);
    const appB = packageZip("example:application:beta", "application", "1.0.0");
    const parsed = await marketArchives([dep, appA, appB], "en");
    const resolved = resolveMarketRootCandidates(parsed);
    expect(resolved.autoRoot).toBeUndefined();
    expect(resolved.candidates.map(item => item.manifest.id)).toEqual([
      "example:application:alpha",
      "example:application:beta",
    ]);
  });

  it("auto-selects the matching package on file upgrade from an offline bundle and rejects mismatched uploads", async () => {
    const scope = { kind: "domain" as const, domainId: "domain-a" };
    const instanceId = "00000000-0000-4000-8000-000000000099";
    const dep = packageZip("example:skill:dep", "skill", "1.0.0");
    const appV2 = packageZip("example:application:main", "application", "2.0.0", [{
      type: "package", key: "dep", title: "Dep", required: true,
      id: "example:skill:dep", versionRange: "^1.0.0", scopes: ["domain"], uses: ["main"], usePoints: ["run"],
    }]);
    const otherApp = packageZip("example:application:other", "application", "1.0.0");
    const outer = bundleZip([
      ["01-dep.zip", dep],
      ["02-main.zip", appV2],
    ]);

    const accessSpy = vi.spyOn(installationStore, "readMarketAccess").mockResolvedValue({
      canRead: true, canChange: true, scope, installations: [],
    });
    const getSpy = vi.spyOn(installationStore.javaMarketInstallations, "get").mockResolvedValue({
      instanceId,
      id: "example:application:main",
      title: "Main",
      version: "1.0.0",
      platformRange: "^5.0.0",
      checksum: "sha256:" + "0".repeat(64),
      sourceLevel: "public",
      acquisition: "file",
      scope,
      inputs: {},
      products: [{ kind: "APPLICATION", id: "app-main", version: "1.0.0", ownership: "installed" }],
      grants: [],
    });
    const preflightSpy = vi.spyOn(marketInstaller, "preflight").mockResolvedValue([{
      artifact: { id: "example:application:main", version: "2.0.0" },
      title: "Main",
      description: "Description example:application:main",
      scope,
      inputs: [],
      issues: [],
      impacts: [],
    }]);
    try {
      const refs = [{ kind: "upload" as const, uploadId: "00000000-0000-4000-8000-000000000088" }];
      const form = await prepareMarketForm(
        { userId: "admin", credentials: { token: "tok", locale: "en" } },
        { references: refs, files: [{ uploadId: refs[0]!.uploadId, bytes: outer, filename: "bundle.zip", mime: "application/zip", size: outer.length }] as never },
        instanceId,
        {},
      );
      expect(form.values.root).toEqual({ id: "example:application:main", version: "2.0.0" });
      expect(form.fields.find(field => field.path === "/root")?.control.kind).toBe("hidden");
      expect(preflightSpy).toHaveBeenCalledTimes(1);

      const mismatched = await prepareMarketForm(
        { userId: "admin", credentials: { token: "tok", locale: "en" } },
        { references: refs, files: [{ uploadId: refs[0]!.uploadId, bytes: otherApp, filename: "other.zip", mime: "application/zip", size: otherApp.length }] as never },
        instanceId,
        {},
      );
      expect(mismatched.values.root).toBeNull();
      expect(mismatched.sections?.[0]?.hint).toContain("installed package ID");
    } finally {
      accessSpy.mockRestore();
      getSpy.mockRestore();
      preflightSpy.mockRestore();
    }
  });

  it("localizes preflight-blocked apply and uninstall refusal messages", async () => {
    const scope = { kind: "domain" as const, domainId: "domain-a" };
    const existing = {
      instanceId: "00000000-0000-4000-8000-000000000042",
      id: "example:application:base",
      title: "Base",
      version: "1.0.0",
      platformRange: "^5.0.0",
      checksum: "sha256:" + "0".repeat(64),
      sourceLevel: "public" as const,
      acquisition: "file" as const,
      scope,
      inputs: {},
      products: [],
      grants: [],
    };
    const storage: MarketInstallationStore = {
      list: async () => ({ scope, installations: [existing] }),
      get: async () => existing,
      save: async () => existing,
      delete: async () => undefined,
    };
    const owner: MarketOwner = {
      recording: "after-owner",
      preflight: async () => ({ candidates: new Map(), issues: [{ code: "BLOCKED", message: "missing dep" }], impacts: [] }),
      installOrReplace: async () => { throw new Error("should not install"); },
      preflightUninstall: async () => ({ issues: [{ code: "IN_USE", message: "in use" }], impacts: [] }),
      uninstall: async () => { throw new Error("should not uninstall"); },
    };
    const installer = new MarketInstaller(new Map([["application", owner]]), storage, () => "5.1.0");
    const zhActor = { userId: "admin", credentials: { token: "tok", locale: "zh-CN" }, scope };
    const pkg = readMarketPackage(packageZip("example:application:base", "application", "1.0.0"));

    await expect(installer.apply(zhActor, {
      operation: "install",
      artifact: { id: "example:application:base", version: "1.0.0" },
    }, [pkg], "file")).rejects.toMatchObject({
      status: 409,
      code: "MARKET_PREFLIGHT_BLOCKED",
      message: "请先处理预检中指出的问题，再安装或升级包。",
    });

    await expect(installer.uninstall(zhActor, existing.instanceId)).rejects.toMatchObject({
      status: 409,
      code: "MARKET_PREFLIGHT_BLOCKED",
      message: "请先解除卸载预检中的阻断引用，再卸载此包。",
    });
  });

  it("detects ontoplato-market.json only at archive root or single top-level package folder (P2)", () => {
    expect(hasTopLevelMarketManifest(["package.json", "ontoplato-market.json"], { allowTopLevelDirectory: false })).toBe(true);
    expect(hasTopLevelMarketManifest(["package.json", "assets/ontoplato-market.json"], { allowTopLevelDirectory: false })).toBe(false);
    expect(hasTopLevelMarketManifest(["package.json", "assets/ontoplato-market.json"], { allowTopLevelDirectory: true })).toBe(false);
    expect(hasTopLevelMarketManifest(["assets/ontoplato-market.json", "package.json"], { allowTopLevelDirectory: true })).toBe(false);
    expect(hasTopLevelMarketManifest(["my-skill/SKILL.md", "my-skill/ontoplato-market.json"], { allowTopLevelDirectory: true })).toBe(true);
    expect(hasTopLevelMarketManifest(["my-skill/SKILL.md", "my-skill/ontoplato-market.json"], { allowTopLevelDirectory: false })).toBe(false);
    expect(hasTopLevelMarketManifest(["my-skill/SKILL.md", "my-skill/assets/ontoplato-market.json"], { allowTopLevelDirectory: true })).toBe(false);

    const nestedPlainSkill = new AdmZip();
    nestedPlainSkill.addFile("my-skill/SKILL.md", Buffer.from("# Skill\n"));
    nestedPlainSkill.addFile("my-skill/assets/ontoplato-market.json", Buffer.from("{}"));
    expect(hasMarketManifest(nestedPlainSkill.toBuffer())).toBe(false);

    const wrappedMarketSkill = new AdmZip();
    wrappedMarketSkill.addFile("my-skill/SKILL.md", Buffer.from("# Skill\n"));
    wrappedMarketSkill.addFile("my-skill/ontoplato-market.json", Buffer.from("{}"));
    expect(hasMarketManifest(wrappedMarketSkill.toBuffer())).toBe(true);
    expect(hasMarketManifest(wrappedMarketSkill.toBuffer(), { allowTopLevelDirectory: false })).toBe(false);
  });
});
