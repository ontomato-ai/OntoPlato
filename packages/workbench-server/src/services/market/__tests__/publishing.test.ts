import { execFileSync } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import AdmZip from "adm-zip";
import { afterEach, describe, expect, it, vi } from "vitest";
import { overrideContentPaths } from "../../../content/layout";
import { createApplicationPackage } from "../../app-builder/application-package";
import { serializeApplicationSource } from "../../app-builder/source-codec";
import {
  createMarketPackage, marketArtifactChecksum, marketArtifactKey, parseMarketIndex, projectMarketIndexEntry, readMarketPackage,
  verifyMarketArtifact, type MarketIndex, type MarketSource,
} from "../manifest";
import { buildMarketIndex, resolveMarketPlatformVersion, stageMarketSource } from "../publishing";

const sdk = { version: "1.1", executionContext: 1, hostTransport: 1, messageBridge: 1 };
vi.mock("../../app-builder/sdk", () => ({
  readCurrentAppSdkRelease: async () => ({ manifest: { ...sdk, entries: {} } }),
}));

const id = "example:skill:demo";
const version = "1.2.3-rc.1+build.7";
const publicIndex: MarketIndex = { source: "public", entries: [] };
const privateIndex: MarketIndex = { source: "private", entries: [] };
const maintainers = { name: "Example", contact: "https://example.com/contact" };
const noChanges = { maintainers: [], archive: [] };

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

function publication(source: MarketSource, publishedVersion = version, packageId = id) {
  const bytes = createMarketPackage(new Map([["SKILL.md", Buffer.from("# Demo")]]), {
    id: packageId, kind: "skill", version: publishedVersion, platformRange: "^5.0.0", title: "Demo", description: "Demo skill",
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

function exportedAppZip(manifest: Record<string, unknown>, payloadZip: Buffer, exportedSource: MarketSource = "private"): Buffer {
  const payload = new Map<string, Uint8Array>(
    new AdmZip(payloadZip).getEntries().filter(entry => !entry.isDirectory).map(entry => [entry.entryName, entry.getData()]),
  );
  return createMarketPackage(payload, manifest, exportedSource);
}

async function writeApplicationPackage(
  root: string,
  relDir: string,
  manifest: Record<string, unknown>,
  payloadZip: Buffer,
  exportedSource: MarketSource = "private",
) {
  const dir = join(root, relDir);
  await mkdir(dir, { recursive: true });
  await writeFile(join(dir, "package.zip"), exportedAppZip(manifest, payloadZip, exportedSource));
}

function componentPackagePayloadZip(packageName = "@example/charts", releaseVersion = "1.0.0"): Buffer {
  const zip = new AdmZip();
  zip.addFile("package.json", Buffer.from(JSON.stringify({
    name: packageName,
    version: releaseVersion,
    author: "Example",
    ontomato: {
      components: "components.json",
      entries: { [packageName]: "entry.js" },
    },
  }, null, 2)));
  zip.addFile("components.json", Buffer.from(JSON.stringify([{
    componentId: `${packageName}:Chart`,
    module: packageName,
    exportName: "Chart",
    role: "presentation",
    meaning: "Chart",
    data: {},
    inputs: {},
    ports: { props: [], events: [], slots: [] },
  }], null, 2)));
  zip.addFile("entry.js", Buffer.from("export const Chart = {};\n"));
  return zip.toBuffer();
}

function componentPackageManifest(publisher = "example", releaseVersion = "1.0.0") {
  return {
    id: `${publisher}:component-package:charts`,
    kind: "component-package",
    version: releaseVersion,
    platformRange: "^5.0.0",
    title: "Charts Component Package",
    description: "Reusable charts",
    provides: ["@example/charts:Chart"],
    inputs: [],
    maintainer: maintainers,
  };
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
    provides: ["provider-main"],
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
    provides: ["consumer-main"],
    inputs: [{
      key: "provider-panel",
      title: "Provider panel",
      type: "package",
      id: `${providerPublisher}:application:provider`,
      versionRange: "^1.0.0",
      scopes: ["domain"],
      uses: ["provider-main"],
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

  it("takes the source from CI and checks the source on projection, index read and artifact download", async () => {
    const { bytes, package: { manifest } } = publication("public");
    expect(manifest.sourceLevel).toBe("public");
    expect(() => projectMarketIndexEntry(manifest, "private", bytes)).toThrow(/expected private/u);
    expect(() => parseMarketIndex(publicIndex, "private")).toThrow(/Expected the private market index/u);
    const [release] = projectMarketIndexEntry(manifest, "public", bytes).versions;
    expect((await verifyMarketArtifact(bytes, "public", id, release)).manifest).toEqual(manifest);
    await expect(verifyMarketArtifact(bytes, "private", id, release)).rejects.toThrow(/expected private/u);
    await expect(verifyMarketArtifact(Buffer.concat([bytes, Buffer.from("tampered")]), "public", id, release))
      .rejects.toThrow(/download checksum/u);
  });
});

describe("market publication", () => {
  it("keeps published versions immutable after archiving and changing maintainer", () => {
    const previous = buildMarketIndex(publicIndex, [publication("public")], noChanges);
    const maintainer = { name: "Next", contact: "https://example.com/next" };
    const next = buildMarketIndex(previous, [], { archive: [{ id, version }], maintainers: [{ id, maintainer }] });
    expect(next.entries[0]).toEqual({
      ...previous.entries[0], maintainer, versions: [{ ...previous.entries[0].versions[0], archived: true }],
    });
    expect(() => buildMarketIndex(next, [publication("public")], noChanges)).toThrow(/already published/u);
    expect(() => buildMarketIndex(privateIndex, [publication("private")], noChanges, next))
      .toThrow(/already published/u);
  });

  it("allows the same publisher across sources and rejects only full-ID active conflicts or coordinate collisions", () => {
    const publicPublished = buildMarketIndex(publicIndex, [publication("public", "1.0.0", "example:skill:public-only")], noChanges);
    // Same publisher may publish a different package ID in the private source.
    const privateOther = buildMarketIndex(
      privateIndex,
      [publication("private", "1.0.0", "example:skill:private-only")],
      noChanges,
      publicPublished,
    );
    expect(privateOther.entries[0].id).toBe("example:skill:private-only");

    // Same full ID unarchived in public blocks publishing a new version in private.
    expect(() => buildMarketIndex(
      privateIndex,
      [publication("private", "2.0.0", "example:skill:public-only")],
      noChanges,
      publicPublished,
    )).toThrow(/Market package example:skill:public-only has unarchived versions in both market sources/u);

    // Once all public versions of that ID are archived, private may publish a newer unused version.
    const publicArchived = buildMarketIndex(
      publicPublished,
      [],
      { maintainers: [], archive: [{ id: "example:skill:public-only", version: "1.0.0" }] },
    );
    expect(buildMarketIndex(
      privateIndex,
      [publication("private", "2.0.0", "example:skill:public-only")],
      noChanges,
      publicArchived,
    ).entries[0].versions[0].version).toBe("2.0.0");

    // Reusing the archived coordinate id@version is still rejected.
    expect(() => buildMarketIndex(
      privateIndex,
      [publication("private", "1.0.0", "example:skill:public-only")],
      noChanges,
      publicArchived,
    )).toThrow(/already published/u);
  });
});

describe("market staging", () => {
  it.each([
    ["consumer before provider", "01-consumer", "02-provider"],
    ["provider before consumer", "02-consumer", "01-provider"],
  ] as const)("stages exported application ZIPs directly in any directory order (%s)", async (_label, consumerDir, providerDir) => {
    const packagesDir = await makeTempDir();
    await writeFile(join(packagesDir, ".gitkeep"), "");
    await writeApplicationPackage(packagesDir, consumerDir, consumerManifest(), appPayloadZip("consumer", { externalPanelId: "provider-main" }), "private");
    await writeApplicationPackage(packagesDir, providerDir, providerManifest(), appPayloadZip("provider"), "private");

    const staged = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: publicIndex,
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
      // Exported with sourceLevel=private, stamped to sourceLevel=public by CI staging.
      expect((await verifyMarketArtifact(artifact.bytes, "public", artifact.id, release)).manifest.sourceLevel).toBe("public");
    }
  });

  it("stages component-package via market.json + payload.zip or payload/", async () => {
    const packagesDir = await makeTempDir();
    await writeSourcePackage(packagesDir, "charts-zip", componentPackageManifest("example", "1.0.0"), componentPackagePayloadZip("@example/charts", "1.0.0"), "zip");
    await writeSourcePackage(packagesDir, "charts-dir", componentPackageManifest("example", "1.1.0"), componentPackagePayloadZip("@example/charts", "1.1.0"), "dir");

    const staged = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: publicIndex,
      changes: noChanges,
    });

    expect(staged.hasChanges).toBe(true);
    expect(staged.artifacts).toHaveLength(2);
    expect(staged.index.entries[0].versions.map(item => item.version)).toEqual(["1.1.0", "1.0.0"]);
  });

  it("skips coordinates already in the formal index and detects idempotent vs effective changes.json", async () => {
    const packagesDir = await makeTempDir();
    await writeApplicationPackage(packagesDir, "provider/1.0.0", providerManifest(), appPayloadZip("provider"));
    await writeApplicationPackage(packagesDir, "consumer/1.0.0", consumerManifest(), appPayloadZip("consumer", { externalPanelId: "provider-main" }));

    const first = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: publicIndex,
      changes: noChanges,
    });
    expect(first.artifacts).toHaveLength(2);

    const repeat = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: first.index,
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
      changes,
    });
    expect(alreadyApplied.hasChanges).toBe(false);
    expect(alreadyApplied.artifacts).toEqual([]);
  });

  it("lets a private staged package depend on a public index entry, including under the same publisher", async () => {
    const publicDir = await makeTempDir();
    await writeApplicationPackage(publicDir, "provider", providerManifest("shared-org"), appPayloadZip("provider"));
    const stagedPublic = await stageMarketSource({
      source: "public",
      packagesDir: publicDir,
      previous: publicIndex,
      changes: noChanges,
    });

    const privateDir = await makeTempDir();
    await writeApplicationPackage(
      privateDir,
      "consumer",
      consumerManifest("shared-org", "shared-org"),
      appPayloadZip("consumer", { externalPanelId: "provider-main" }),
    );
    const stagedPrivate = await stageMarketSource({
      source: "private",
      packagesDir: privateDir,
      previous: privateIndex,
      changes: noChanges,
      publicIndex: stagedPublic.index,
    });

    expect(stagedPrivate.hasChanges).toBe(true);
    expect(stagedPrivate.artifacts).toHaveLength(1);
    expect(stagedPrivate.artifacts[0].path).toMatch(/^market-[a-f0-9]{64}\/1\.0\.0\/package\.zip$/u);
  });

  it("enforces one submission shape per kind and rejects invalid layouts, embedded manifests, and duplicate coordinates", async () => {
    // Applications cannot use market.json + payload.zip.
    const appWithMarketJson = await makeTempDir();
    await writeSourcePackage(appWithMarketJson, "provider", providerManifest(), appPayloadZip("provider"), "zip");
    await expect(stageMarketSource({
      source: "public", packagesDir: appWithMarketJson, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/must be submitted as package\.zip without market\.json/u);

    // Component packages cannot use package.zip directly.
    const componentAsArchive = await makeTempDir();
    const componentArchive = createMarketPackage(
      new Map(new AdmZip(componentPackagePayloadZip()).getEntries().filter(entry => !entry.isDirectory).map(entry => [entry.entryName, entry.getData()])),
      componentPackageManifest(),
      "public",
    );
    await mkdir(join(componentAsArchive, "charts"), { recursive: true });
    await writeFile(join(componentAsArchive, "charts", "package.zip"), componentArchive);
    await expect(stageMarketSource({
      source: "public", packagesDir: componentAsArchive, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/must use market\.json with payload\.zip or payload\//u);

    // market.json payloads must not contain an embedded ontoplato-market.json.
    const embeddedManifest = await makeTempDir();
    await writeSourcePackage(embeddedManifest, "charts", componentPackageManifest(), componentArchive, "zip");
    await expect(stageMarketSource({
      source: "public", packagesDir: embeddedManifest, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/must not contain ontoplato-market\.json/u);

    // package.zip directory cannot contain extra files.
    const extraInAppDir = await makeTempDir();
    await writeApplicationPackage(extraInAppDir, "extra", providerManifest(), appPayloadZip("provider"));
    await writeFile(join(extraInAppDir, "extra", "README.md"), "extra");
    await expect(stageMarketSource({
      source: "public", packagesDir: extraInAppDir, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/must contain only package\.zip/u);

    const bothPayloads = await makeTempDir();
    await writeSourcePackage(bothPayloads, "dup-payload", componentPackageManifest(), componentPackagePayloadZip(), "zip");
    await mkdir(join(bothPayloads, "dup-payload", "payload"));
    await expect(stageMarketSource({
      source: "public", packagesDir: bothPayloads, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/only market\.json and either payload\.zip or payload\//u);

    const strayFile = await makeTempDir();
    await writeFile(join(strayFile, "stray.txt"), "oops");
    await expect(stageMarketSource({
      source: "public", packagesDir: strayFile, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/Unexpected entry outside a market package directory/u);

    const invalidCoord = await makeTempDir();
    await writeSourcePackage(invalidCoord, "bad-coord", { ...componentPackageManifest(), id: "INVALID" }, componentPackagePayloadZip(), "zip");
    await expect(stageMarketSource({
      source: "public", packagesDir: invalidCoord, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow();

    const duplicateCoord = await makeTempDir();
    await writeApplicationPackage(duplicateCoord, "a", providerManifest(), appPayloadZip("provider"));
    await writeApplicationPackage(duplicateCoord, "b", providerManifest(), appPayloadZip("provider"));
    await expect(stageMarketSource({
      source: "public", packagesDir: duplicateCoord, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/Duplicate market coordinate/u);
  });

  it("rejects mismatched application provides and dependency member declarations during staging", async () => {
    const unknownProvides = await makeTempDir();
    await writeApplicationPackage(
      unknownProvides,
      "provider",
      { ...providerManifest(), provides: ["nonexistent-panel"] },
      appPayloadZip("provider"),
    );
    await expect(stageMarketSource({
      source: "public", packagesDir: unknownProvides, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/Provided application member does not exist in package: nonexistent-panel/u);

    const mismatchedUses = await makeTempDir();
    await writeApplicationPackage(mismatchedUses, "provider", providerManifest(), appPayloadZip("provider"));
    const badConsumer = consumerManifest();
    badConsumer.inputs[0].uses = ["other-panel"];
    await writeApplicationPackage(
      mismatchedUses,
      "consumer",
      badConsumer,
      appPayloadZip("consumer", { externalPanelId: "provider-main" }),
    );
    await expect(stageMarketSource({
      source: "public", packagesDir: mismatchedUses, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/must declare member 'provider-main' in uses/u);
  });

  it("resolves platform version from pom.xml <revision> via build-support readRevision", async () => {
    const root = await makeTempDir();
    await writeFile(join(root, "pom.xml"), "<project><properties><revision>5.2.0-dev</revision></properties></project>");
    overrideContentPaths({ runtimeRoot: root });
    expect(await resolveMarketPlatformVersion()).toBe("5.2.0-dev");

    await writeFile(join(root, "pom.xml"), "<project><properties></properties></project>");
    await expect(resolveMarketPlatformVersion()).rejects.toThrow(/POM must contain one concrete revision/u);
  });

  it("stages skill packages from root ZIP, nested-directory ZIP, and payload/ directory, and rejects invalid skill payloads", async () => {
    function skillPayloadZip(skillName: string, prefix = "", extraConfig?: Record<string, unknown>): Buffer {
      const zip = new AdmZip();
      zip.addFile(`${prefix}SKILL.md`, Buffer.from(
        `---\nname: ${skillName}\ndescription: Inspect financial reports\n---\n\n# Financial Review\n\nCheck totals.\n`,
      ));
      if (extraConfig) {
        zip.addFile(`${prefix}ontoplato.json`, Buffer.from(JSON.stringify(extraConfig)));
      }
      return zip.toBuffer();
    }

    function skillManifest(releaseVersion: string, skillName = "fin-review", provides = [skillName]) {
      return {
        id: `example:skill:${skillName}`,
        kind: "skill",
        version: releaseVersion,
        platformRange: "^5.0.0",
        title: "Financial Review",
        description: "Inspect financial reports",
        provides,
        inputs: [],
        maintainer: maintainers,
      };
    }

    const packagesDir = await makeTempDir();
    await writeSourcePackage(packagesDir, "skill-root", skillManifest("1.0.0"), skillPayloadZip("fin-review"), "zip");
    await writeSourcePackage(packagesDir, "skill-nested", skillManifest("1.1.0"), skillPayloadZip("fin-review", "fin-review/"), "zip");
    await writeSourcePackage(packagesDir, "skill-dir", skillManifest("1.2.0"), skillPayloadZip("fin-review"), "dir");

    const staged = await stageMarketSource({
      source: "public",
      packagesDir,
      previous: publicIndex,
      changes: noChanges,
    });
    expect(staged.hasChanges).toBe(true);
    expect(staged.artifacts).toHaveLength(3);
    expect(staged.index.entries[0]!.versions.map(v => v.version)).toEqual(["1.2.0", "1.1.0", "1.0.0"]);

    // Verify nested-directory ZIP placed ontoplato-market.json alongside fin-review/SKILL.md.
    const nestedArtifact = staged.artifacts.find(item => item.version === "1.1.0")!;
    const nestedEntries = new AdmZip(nestedArtifact.bytes).getEntries().map(entry => entry.entryName).sort();
    expect(nestedEntries).toEqual(["fin-review/SKILL.md", "fin-review/ontoplato-market.json"]);

    // Rejects system-only skill packages during staging.
    const sysOnlyDir = await makeTempDir();
    await writeSourcePackage(
      sysOnlyDir,
      "sys-skill",
      skillManifest("1.0.0"),
      skillPayloadZip("fin-review", "", { selectionScope: "system-only" }),
      "zip",
    );
    await expect(stageMarketSource({
      source: "public", packagesDir: sysOnlyDir, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/system-only/u);

    // Rejects mismatched skill provides.
    const badProvidesDir = await makeTempDir();
    await writeSourcePackage(
      badProvidesDir,
      "bad-provides",
      skillManifest("1.0.0", "fin-review", ["other-skill"]),
      skillPayloadZip("fin-review"),
      "zip",
    );
    await expect(stageMarketSource({
      source: "public", packagesDir: badProvidesDir, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/does not match skill/u);

    // Rejects mismatched component-package version and unknown provides.
    const badCompDir = await makeTempDir();
    await writeSourcePackage(
      badCompDir,
      "bad-comp-version",
      componentPackageManifest("example", "2.0.0"),
      componentPackagePayloadZip("@example/charts", "1.0.0"),
      "zip",
    );
    await expect(stageMarketSource({
      source: "public", packagesDir: badCompDir, previous: publicIndex, changes: noChanges,
    })).rejects.toThrow(/does not match market version/u);
  });

  it("produces byte-identical ZIPs and sha256 across calls, insertion orders, wall times, and TZ settings", async () => {
    const declaration = {
      id: "example:skill:deterministic",
      kind: "skill",
      version: "1.0.0",
      platformRange: "^5.0.0",
      title: "Deterministic Skill",
      description: "Reproducible archive bytes",
      provides: ["deterministic"],
      inputs: [],
      maintainer: maintainers,
    };
    const fileA = Buffer.from("---\nname: deterministic\ndescription: Test\n---\n# Skill\n");
    const fileB = Buffer.from("export const value = 42;\n");

    vi.useFakeTimers();
    let firstBytes: Buffer;
    let secondBytes: Buffer;
    try {
      vi.setSystemTime(new Date("2025-01-15T01:02:03Z"));
      firstBytes = createMarketPackage(new Map([["SKILL.md", fileA], ["scripts/run.mjs", fileB]]), declaration, "public");
      vi.setSystemTime(new Date("2027-08-20T14:25:36Z"));
      secondBytes = createMarketPackage(new Map([["scripts/run.mjs", fileB], ["SKILL.md", fileA]]), declaration, "public");
    } finally {
      vi.useRealTimers();
    }
    expect(firstBytes.equals(secondBytes)).toBe(true);
    expect(marketArtifactChecksum(firstBytes)).toBe(marketArtifactChecksum(secondBytes));

    // Verify stageMarketSource produces identical bytes and sha256 across two separate runs at different times.
    const packagesDir = await makeTempDir();
    await writeSourcePackage(
      packagesDir,
      "charts",
      componentPackageManifest("example", "1.0.0"),
      componentPackagePayloadZip("@example/charts", "1.0.0"),
      "dir",
    );
    vi.useFakeTimers();
    let stagedOne: Awaited<ReturnType<typeof stageMarketSource>>;
    let stagedTwo: Awaited<ReturnType<typeof stageMarketSource>>;
    try {
      vi.setSystemTime(new Date("2025-03-01T00:00:00Z"));
      stagedOne = await stageMarketSource({
        source: "public", packagesDir, previous: publicIndex, changes: noChanges, platformVersion: "5.1.0",
      });
      vi.setSystemTime(new Date("2026-11-30T23:59:58Z"));
      stagedTwo = await stageMarketSource({
        source: "public", packagesDir, previous: publicIndex, changes: noChanges, platformVersion: "5.1.0",
      });
    } finally {
      vi.useRealTimers();
    }
    expect(stagedOne.artifacts).toHaveLength(1);
    expect(stagedTwo.artifacts).toHaveLength(1);
    expect(stagedOne.artifacts[0]!.sha256).toBe(stagedTwo.artifacts[0]!.sha256);
    expect(stagedOne.artifacts[0]!.bytes.equals(stagedTwo.artifacts[0]!.bytes)).toBe(true);

    // Cross-timezone verification: TZ=UTC and TZ=Asia/Shanghai must yield byte-identical archives and sha256.
    const testDir = dirname(fileURLToPath(import.meta.url));
    const repoRoot = resolve(testDir, "../../../../../..");
    const manifestModule = resolve(testDir, "../manifest.ts");
    const tsxLoader = resolve(repoRoot, "packages/contracts/node_modules/tsx/dist/loader.mjs");
    const script = `
      import { createMarketPackage, marketArtifactChecksum } from ${JSON.stringify(manifestModule)};
      const bytes = createMarketPackage(
        new Map([["z.txt", Buffer.from("z")], ["a.txt", Buffer.from("a")]]),
        ${JSON.stringify(declaration)},
        "public",
      );
      process.stdout.write(marketArtifactChecksum(bytes) + ":" + bytes.toString("base64"));
    `;
    const runInTz = (tz: string) => execFileSync(
      process.execPath,
      ["--import", tsxLoader, "--input-type=module", "-e", script],
      { env: { ...process.env, TZ: tz }, encoding: "utf8" },
    );
    const utcResult = runInTz("UTC");
    const shanghaiResult = runInTz("Asia/Shanghai");
    const nyResult = runInTz("America/New_York");
    expect(shanghaiResult).toBe(utcResult);
    expect(nyResult).toBe(utcResult);
  });
});
