import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import AdmZip from "adm-zip";
import { afterEach, describe, expect, it, vi } from "vitest";
import { overrideContentPaths } from "../../../content/layout";
import { createApplicationPackage } from "../../app-builder/application-package";
import { serializeApplicationSource } from "../../app-builder/source-codec";
import {
  createMarketPackage, marketArtifactKey, parseMarketIndex, projectMarketIndexEntry, readMarketPackage,
  verifyMarketArtifact, type MarketIndex, type MarketSource,
} from "../manifest";
import { buildMarketIndex, resolveMarketPlatformVersion, stageMarketSource } from "../publishing";

const sdk = { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 };
vi.mock("../../app-builder/sdk", () => ({
  readCurrentAppSdkRelease: async () => ({ manifest: sdk }),
}));

const cliPath = fileURLToPath(new URL("../market-cli.ts", import.meta.url));
const id = "example:skill:demo";
const version = "1.2.3-rc.1+build.7";
const publicIndex: MarketIndex = { source: "public", entries: [] };
const privateIndex: MarketIndex = { source: "private", entries: [] };
const maintainers = { name: "Example", contact: "https://example.com/contact" };
const noChanges = { maintainers: [], archive: [] };
const publishers = { own: ["example"], public: [] };

const tempDirs: string[] = [];

async function makeTempDir(): Promise<string> {
  const dir = await mkdtemp(join(tmpdir(), "ontoplato-market-publishing-"));
  tempDirs.push(dir);
  return dir;
}

afterEach(async () => {
  overrideContentPaths(null);
  while (tempDirs.length) {
    await rm(tempDirs.pop()!, { recursive: true, force: true });
  }
});

function publication(source: MarketSource, publishedVersion = version) {
  const bytes = createMarketPackage(new Map([["SKILL.md", Buffer.from("# Demo")]]), {
    id, kind: "skill", version: publishedVersion, platformRange: "^5.0.0", title: "Demo", description: "Demo skill",
    provides: ["run"], inputs: [], maintainer: maintainers, sourceLevel: "private",
  }, source);
  return { bytes, package: readMarketPackage(bytes) };
}

function appPayloadZip(name: string, options: { externalPanelId?: string } = {}): Buffer {
  const ownPanelId = `${name}-main`;
  const panelUses = [
    { id: "main", pageKey: "main", path: `/${name}/main`, panelId: ownPanelId, names: { en: "Main" } },
    ...(options.externalPanelId
      ? [{ id: "shared", pageKey: "shared", path: `/${name}/shared`, panelId: options.externalPanelId, names: { en: "Shared" } }]
      : []),
  ];
  const files = serializeApplicationSource({
    kind: "panel",
    appId: `app-${name}`,
    assets: [],
    projections: [],
    application: {
      declaration: { names: { en: name }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: `/${name}`, renderer: "panels" },
      initialOpenEntryIds: [],
      panelUses,
    },
    panels: [{
      id: ownPanelId,
      revision: 1,
      input: {
        name,
        description: "",
        visibility: "domain",
        manifest: { components: {}, state: {}, members: {} },
        content: { html: `<p>${name}</p>` },
      },
    }],
  });
  return createApplicationPackage(name, files, sdk);
}

async function writeSourcePackage(
  root: string,
  relDir: string,
  manifest: Record<string, unknown>,
  payloadZip: Buffer,
  mode: "zip" | "dir" = "zip",
) {
  const dir = join(root, relDir);
  await mkdir(dir, { recursive: true });
  await writeFile(join(dir, "market.json"), JSON.stringify(manifest, null, 2));
  if (mode === "zip") {
    await writeFile(join(dir, "payload.zip"), payloadZip);
  } else {
    const payloadRoot = join(dir, "payload");
    for (const entry of new AdmZip(payloadZip).getEntries()) {
      if (entry.isDirectory) continue;
      const target = join(payloadRoot, entry.entryName);
      await mkdir(dirname(target), { recursive: true });
      await writeFile(target, entry.getData());
    }
  }
}

function providerManifest(publisher = "example", releaseVersion = "1.0.0") {
  return {
    id: `${publisher}:application:provider`,
    kind: "application",
    version: releaseVersion,
    platformRange: "^5.0.0",
    title: "Provider App",
    description: "Provides a shared panel",
    provides: ["panel:shared"],
    inputs: [],
    maintainer: maintainers,
  };
}

function consumerManifest(
  publisher = "example",
  providerPublisher = publisher,
  releaseVersion = "1.0.0",
) {
  return {
    id: `${publisher}:application:consumer`,
    kind: "application",
    version: releaseVersion,
    platformRange: "^5.0.0",
    title: "Consumer App",
    description: "Depends on provider app",
    provides: ["app:consumer"],
    inputs: [{
      key: "provider-panel",
      title: "Provider panel",
      type: "package",
      id: `${providerPublisher}:application:provider`,
      versionRange: "^1.0.0",
      scopes: ["domain"],
      uses: ["panel:shared"],
      required: true,
      usePoints: ["application.json#/panelUses/1/panelId"],
    }],
    maintainer: maintainers,
  };
}

describe("market index", () => {
  it("uses the exact UTF-8 JSON coordinate, including prerelease and build metadata", () => {
    const key = "000a2894c241de7b69a79c76d26c898b4c949d10404e5cdbe8c91c7625ea80da";
    expect(marketArtifactKey({ id, version })).toBe(key);
    const publicRelease = publication("public");
    const privateRelease = publication("private");
    expect(projectMarketIndexEntry(publicRelease.package.manifest, "public", publicRelease.bytes).versions[0].artifact.path)
      .toBe(`market-${key}/package.zip`);
    expect(projectMarketIndexEntry(privateRelease.package.manifest, "private", privateRelease.bytes).versions[0].artifact.path)
      .toBe(`market-${key}/1.0.0/package.zip`);
  });

  it("validates unique identifiers, versions, kinds, paths and download digests", () => {
    const { bytes, package: { manifest } } = publication("public");
    const entry = projectMarketIndexEntry(manifest, "public", bytes);
    const [release] = entry.versions;
    expect(parseMarketIndex({ ...publicIndex, entries: [entry] }, "public").entries).toEqual([entry]);
    expect(() => parseMarketIndex({ ...publicIndex, entries: [entry, entry] }, "public")).toThrow(/Duplicate market identifier/u);
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [] }] }, "public")).toThrow();
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [release, release] }] }, "public"))
      .toThrow(/Duplicate market version/u);
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, kind: "application" }] }, "public"))
      .toThrow(/Kind must match/u);
    const invalidRelease = { ...release, sourceLevel: "public", artifact: { path: "../package.zip", sha256: "SHA256:abcd" } };
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [invalidRelease] }] }, "public")).toThrow();
    expect(() => parseMarketIndex({ ...publicIndex, entries: [{ ...entry, versions: [{
      ...release, artifact: { ...release.artifact, path: "unexpected/package.zip" },
    }] }] }, "public")).toThrow(/Artifact path must match/u);
  });

  it("takes the source from CI and checks the source on projection, index read and artifact download", () => {
    const { bytes, package: { manifest } } = publication("public");
    expect(manifest.sourceLevel).toBe("public");
    expect(() => projectMarketIndexEntry(manifest, "private", bytes)).toThrow(/expected private/u);
    expect(() => parseMarketIndex(publicIndex, "private")).toThrow(/Expected the private market index/u);
    const [release] = projectMarketIndexEntry(manifest, "public", bytes).versions;
    expect(verifyMarketArtifact(bytes, "public", id, release).manifest).toEqual(manifest);
    expect(() => verifyMarketArtifact(bytes, "private", id, release)).toThrow(/expected private/u);
    expect(() => verifyMarketArtifact(Buffer.concat([bytes, Buffer.from("tampered")]), "public", id, release))
      .toThrow(/download checksum/u);
  });
});

describe("market publication", () => {
  it("keeps published versions immutable after archiving and changing maintainer", () => {
    const previous = buildMarketIndex(publicIndex, [publication("public")], publishers, noChanges);
    const maintainer = { name: "Next", contact: "https://example.com/next" };
    const next = buildMarketIndex(previous, [], publishers, { archive: [{ id, version }], maintainers: [{ id, maintainer }] });
    expect(next.entries[0]).toEqual({
      ...previous.entries[0], maintainer, versions: [{ ...previous.entries[0].versions[0], archived: true }],
    });
    expect(() => buildMarketIndex(next, [publication("public")], publishers, noChanges)).toThrow(/already published/u);
    expect(() => buildMarketIndex(privateIndex, [publication("private")], publishers, noChanges, next))
      .toThrow(/already published/u);
  });

  it("requires authorization in this source and rejects a private publication from a public publisher", () => {
    const absent = { own: [], public: [] };
    expect(() => buildMarketIndex(publicIndex, [publication("public")], absent, noChanges))
      .toThrow(/not registered in the public publisher list/u);
    expect(() => buildMarketIndex(privateIndex, [publication("private")], absent, noChanges))
      .toThrow(/not registered in the private publisher list/u);
    expect(() => buildMarketIndex(privateIndex, [publication("private")], { ...publishers, public: ["example"] }, noChanges))
      .toThrow(/registered in the public publisher list/u);
    expect(() => buildMarketIndex(privateIndex, [], { own: ["example"], public: ["example"] }, noChanges))
      .toThrow(/registered in the public publisher list/u);
    expect(buildMarketIndex(privateIndex, [publication("private")], publishers, noChanges).entries[0].id).toBe(id);
  });
});

describe("market staging", () => {
  it.each([
    ["consumer before provider", "01-consumer", "02-provider"],
    ["provider before consumer", "02-consumer", "01-provider"],
  ] as const)("stages two dependent packages in the same batch regardless of directory order (%s)", async (_label, consumerDir, providerDir) => {
    const packagesDir = await makeTempDir();
    await writeFile(join(packagesDir, ".gitkeep"), "");
    await writeSourcePackage(packagesDir, consumerDir, consumerManifest(), appPayloadZip("consumer", { externalPanelId: "provider-main" }), "zip");
    await writeSourcePackage(packagesDir, providerDir, providerManifest(), appPayloadZip("provider"), "dir");

    const staged = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: publicIndex,
      publishers,
      changes: noChanges,
    });

    expect(staged.hasChanges).toBe(true);
    expect(staged.artifacts).toHaveLength(2);
    expect(staged.index.entries.map(entry => entry.id).sort()).toEqual([
      "example:application:consumer",
      "example:application:provider",
    ]);
    for (const artifact of staged.artifacts) {
      const release = staged.index.entries
        .find(entry => entry.id === artifact.id)!
        .versions.find(item => item.version === artifact.version)!;
      expect(artifact.path).toBe(release.artifact.path);
      expect(verifyMarketArtifact(artifact.bytes, "public", artifact.id, release).manifest.sourceLevel).toBe("public");
    }
  });

  it("skips coordinates already in the formal index and detects idempotent vs effective changes.json", async () => {
    const packagesDir = await makeTempDir();
    await writeSourcePackage(packagesDir, "provider/1.0.0", providerManifest(), appPayloadZip("provider"), "zip");
    await writeSourcePackage(packagesDir, "consumer/1.0.0", consumerManifest(), appPayloadZip("consumer", { externalPanelId: "provider-main" }), "zip");

    const first = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: publicIndex,
      publishers,
      changes: noChanges,
    });
    expect(first.artifacts).toHaveLength(2);

    const repeat = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: first.index,
      publishers,
      changes: noChanges,
    });
    expect(repeat.hasChanges).toBe(false);
    expect(repeat.artifacts).toEqual([]);
    expect(repeat.index).toEqual(first.index);

    const changes = {
      maintainers: [{ id: "example:application:provider", maintainer: { name: "Updated", contact: "https://example.com/updated" } }],
      archive: [{ id: "example:application:consumer", version: "1.0.0" }],
    };
    const updated = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: first.index,
      publishers,
      changes,
    });
    expect(updated.hasChanges).toBe(true);
    expect(updated.artifacts).toEqual([]);
    expect(updated.index.entries.find(entry => entry.id === "example:application:provider")?.maintainer.name).toBe("Updated");
    expect(updated.index.entries.find(entry => entry.id === "example:application:consumer")?.versions[0].archived).toBe(true);

    const alreadyApplied = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: updated.index,
      publishers,
      changes,
    });
    expect(alreadyApplied.hasChanges).toBe(false);
    expect(alreadyApplied.artifacts).toEqual([]);
  });

  it("lets a private staged package depend on a public index entry", async () => {
    const publicDir = await makeTempDir();
    await writeSourcePackage(publicDir, "provider", providerManifest("public-org"), appPayloadZip("provider"), "zip");
    const stagedPublic = await stageMarketSource({
      source: "public",
      packagesDir: publicDir,
      previous: publicIndex,
      publishers: { own: ["public-org"], public: [] },
      changes: noChanges,
    });

    const privateDir = await makeTempDir();
    await writeSourcePackage(
      privateDir,
      "consumer",
      consumerManifest("private-org", "public-org"),
      appPayloadZip("consumer", { externalPanelId: "provider-main" }),
      "zip",
    );
    const stagedPrivate = await stageMarketSource({
      source: "private",
      packagesDir: privateDir,
      previous: privateIndex,
      publishers: { own: ["private-org"], public: ["public-org"] },
      changes: noChanges,
      publicIndex: stagedPublic.index,
    });

    expect(stagedPrivate.hasChanges).toBe(true);
    expect(stagedPrivate.artifacts).toHaveLength(1);
    expect(stagedPrivate.artifacts[0].path).toMatch(/^market-[a-f0-9]{64}\/1\.0\.0\/package\.zip$/u);
  });

  it("rejects invalid package directory layouts and duplicate coordinates", async () => {
    const bothPayloads = await makeTempDir();
    await writeSourcePackage(bothPayloads, "dup-payload", providerManifest(), appPayloadZip("provider"), "zip");
    await mkdir(join(bothPayloads, "dup-payload", "payload"));
    await expect(stageMarketSource({
      source: "public", packagesDir: bothPayloads, previous: publicIndex, publishers, changes: noChanges,
    })).rejects.toThrow(/only market\.json and either payload\.zip or payload\//u);

    const extraFile = await makeTempDir();
    await writeSourcePackage(extraFile, "extra", providerManifest(), appPayloadZip("provider"), "zip");
    await writeFile(join(extraFile, "extra", "README.md"), "extra");
    await expect(stageMarketSource({
      source: "public", packagesDir: extraFile, previous: publicIndex, publishers, changes: noChanges,
    })).rejects.toThrow(/only market\.json and either payload\.zip or payload\//u);

    const strayFile = await makeTempDir();
    await writeFile(join(strayFile, "stray.txt"), "oops");
    await expect(stageMarketSource({
      source: "public", packagesDir: strayFile, previous: publicIndex, publishers, changes: noChanges,
    })).rejects.toThrow(/Unexpected entry outside a market package directory/u);

    const duplicateCoord = await makeTempDir();
    await writeSourcePackage(duplicateCoord, "a", providerManifest(), appPayloadZip("provider"), "zip");
    await writeSourcePackage(duplicateCoord, "b", providerManifest(), appPayloadZip("provider"), "zip");
    await expect(stageMarketSource({
      source: "public", packagesDir: duplicateCoord, previous: publicIndex, publishers, changes: noChanges,
    })).rejects.toThrow(/Duplicate market coordinate/u);
  });

  it("resolves platform version from build-info.json first and falls back to pom.xml <revision>", async () => {
    const root = await makeTempDir();
    await writeFile(join(root, "pom.xml"), "<project><properties><revision>5.2.0-dev</revision></properties></project>");
    overrideContentPaths({ runtimeRoot: root });
    expect(await resolveMarketPlatformVersion()).toBe("5.2.0-dev");

    await writeFile(join(root, "build-info.json"), JSON.stringify({ version: "5.3.0-ci42-gabcdef123456", sources: [] }));
    expect(await resolveMarketPlatformVersion()).toBe("5.3.0-ci42-gabcdef123456");
  });

  it("runs stage --check with plain node without tsx or third-party dependencies", async () => {
    const dir = await makeTempDir();
    const packagesDir = join(dir, "packages");
    await mkdir(packagesDir, { recursive: true });
    await writeFile(join(packagesDir, ".gitkeep"), "");
    const previousPath = join(dir, "previous.json");
    const changesPath = join(dir, "changes.json");
    await writeFile(previousPath, JSON.stringify(publicIndex));
    await writeFile(changesPath, JSON.stringify(noChanges));

    const runCheck = () => JSON.parse(execFileSync(process.execPath, [
      cliPath, "stage", "--check", "--packages", packagesDir, "--previous", previousPath, "--changes", changesPath,
    ], { encoding: "utf8" }));

    expect(runCheck()).toEqual({ hasChanges: false, pending: [], changesPending: false });

    await writeSourcePackage(packagesDir, "provider", providerManifest(), appPayloadZip("provider"), "zip");
    expect(runCheck()).toEqual({
      hasChanges: true,
      pending: [{ id: "example:application:provider", version: "1.0.0" }],
      changesPending: false,
    });

    const staged = await stageMarketSource({
      source: "public", packagesDir, previous: publicIndex, publishers, changes: noChanges,
    });
    await writeFile(previousPath, JSON.stringify(staged.index));
    expect(runCheck()).toEqual({ hasChanges: false, pending: [], changesPending: false });

    await writeFile(changesPath, JSON.stringify({
      maintainers: [],
      archive: [{ id: "example:application:provider", version: "1.0.0" }],
    }));
    expect(runCheck()).toEqual({ hasChanges: true, pending: [], changesPending: true });
  });
});
