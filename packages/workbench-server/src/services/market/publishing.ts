import { existsSync } from "node:fs";
import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { readBuildInfo } from "../../content/build-info";
import { runtimeRoot } from "../../content/layout";
import { planMarketCatalog } from "./catalog-plan";
import {
  compareMarketVersions, createMarketPackage, marketManifestEntries, MarketPackageError,
  parseMarketIndex, projectMarketIndexEntry, readMarketArchive, readMarketPackage,
  type MarketIndex, type MarketIndexChanges, type MarketPackage, type MarketSource,
} from "./manifest";
import { inspectPendingMarketWork, type ScannedMarketPackage } from "./market-cli";
import { inspectMarketPublication } from "./publication-owners";

export interface MarketPublication {
  package: MarketPackage;
  bytes: Buffer;
}

export interface MarketPublishers {
  own: readonly string[];
  public: readonly string[];
}

export interface StagedMarketArtifact {
  id: string;
  version: string;
  path: string;
  sha256: string;
  bytes: Buffer;
}

export interface StageMarketOptions {
  source: MarketSource;
  packagesDir: string;
  previous: MarketIndex;
  publishers: MarketPublishers;
  changes: MarketIndexChanges;
  publicIndex?: MarketIndex;
  platformVersion?: string;
}

export interface StageMarketResult {
  hasChanges: boolean;
  platformVersion: string;
  index: MarketIndex;
  artifacts: StagedMarketArtifact[];
}

/** Prefer build-info.json when present; fall back to the root POM <revision> in a source checkout. */
export async function resolveMarketPlatformVersion(): Promise<string> {
  const root = runtimeRoot();
  if (existsSync(join(root, "build-info.json"))) return readBuildInfo().version;
  const pom = await readFile(join(root, "pom.xml"), "utf8");
  const found = [...pom.matchAll(/<revision>([^<]*)<\/revision>/gu)].map(match => match[1].trim());
  if (found.length !== 1 || !found[0] || found[0].includes("$")) {
    throw new MarketPackageError("POM must contain one concrete <revision>");
  }
  return found[0];
}

export function buildMarketIndex(
  previous: MarketIndex, publications: readonly MarketPublication[], publishers: MarketPublishers,
  changes: MarketIndexChanges, publicIndex?: MarketIndex,
): MarketIndex {
  const { source } = previous;
  const entries = new Map(previous.entries.map(entry => [entry.id, { ...entry, versions: [...entry.versions] }]));
  const ownPublishers = new Set(publishers.own);
  const publicPublishers = new Set(publishers.public);
  if (source === "private") {
    for (const publisher of ownPublishers) {
      if (publicPublishers.has(publisher)) {
        throw new MarketPackageError(`Publisher ${publisher} is registered in the public publisher list`);
      }
    }
  }
  const publicEntries = new Map(publicIndex?.entries.map(entry => [entry.id, entry.versions]));
  for (const publication of publications) {
    const { manifest } = publication.package;
    const { id, version } = manifest;
    const existing = entries.get(id);
    if (existing?.versions.some(item => item.version === version) ||
        publicEntries.get(id)?.some(item => item.version === version)) {
      throw new MarketPackageError(`Market version is already published: ${id}@${version}`);
    }
    const [publisher] = id.split(":");
    if (!ownPublishers.has(publisher)) {
      throw new MarketPackageError(`Publisher ${publisher} is not registered in the ${source} publisher list`);
    }
    const projected = projectMarketIndexEntry(manifest, source, publication.bytes);
    if (existing) {
      existing.versions.push(...projected.versions);
      existing.versions.sort((left, right) => compareMarketVersions(right.version, left.version));
    } else {
      entries.set(id, projected);
    }
  }
  for (const { id, maintainer } of changes.maintainers) {
    const entry = entries.get(id);
    if (!entry) throw new MarketPackageError(`Cannot change maintainer for unknown market identifier: ${id}`);
    entry.maintainer = maintainer;
  }
  for (const { id, version } of changes.archive) {
    const entry = entries.get(id);
    const position = entry?.versions.findIndex(item => item.version === version) ?? -1;
    if (!entry || position === -1) throw new MarketPackageError(`Cannot archive unknown market version: ${id}@${version}`);
    entry.versions[position] = { ...entry.versions[position], archived: true };
  }
  return parseMarketIndex({ source, entries: [...entries.values()] }, source);
}

async function readDirectory(directory: string, prefix = "", files = new Map<string, Uint8Array>()) {
  const entries = (await readdir(directory, { withFileTypes: true }))
    .sort((left, right) => (left.name < right.name ? -1 : left.name > right.name ? 1 : 0));
  for (const entry of entries) {
    const path = join(directory, entry.name);
    const relative = prefix + entry.name;
    if (entry.isDirectory()) await readDirectory(path, relative + "/", files);
    else if (entry.isFile()) files.set(relative, await readFile(path));
    else throw new MarketPackageError(`Expected a regular package file: ${relative}`);
  }
  return files;
}

async function packSourcePackage(pkg: ScannedMarketPackage, source: MarketSource): Promise<MarketPublication> {
  const files = pkg.payloadIsDirectory
    ? await readDirectory(pkg.payloadPath)
    : readMarketArchive(await readFile(pkg.payloadPath));
  const manifests = marketManifestEntries(files);
  if (manifests.length > 1) throw new MarketPackageError("The input contains more than one market manifest");
  const existing = manifests[0]?.[0];
  const prefix = existing?.slice(0, existing.lastIndexOf("/") + 1) ?? "";
  if (existing) files.delete(existing);
  const payload = new Map<string, Uint8Array>();
  for (const [name, bytes] of files) {
    if (!name.startsWith(prefix)) throw new MarketPackageError(`File is outside the package root: ${name}`);
    payload.set(name.slice(prefix.length), bytes);
  }
  const bytes = createMarketPackage(payload, pkg.declaration, source, prefix);
  return { package: readMarketPackage(bytes), bytes };
}

/**
 * Stage all unpublished coordinates from a source repository in one pass:
 * pack and verify each new package, merge them with catalog changes into the next index,
 * then plan dependencies for every staged package on the complete new index.
 */
export async function stageMarketSource(options: StageMarketOptions): Promise<StageMarketResult> {
  const { source, packagesDir, previous, publishers, changes, publicIndex } = options;
  if (source === "private" && !publicIndex) {
    throw new MarketPackageError("Private market staging requires the public index");
  }
  const { pending } = await inspectPendingMarketWork({ packagesDir, previous, changes });
  const publications: MarketPublication[] = [];
  for (const pkg of pending) {
    const publication = await packSourcePackage(pkg, source);
    await inspectMarketPublication(publication.package);
    publications.push(publication);
  }
  const index = buildMarketIndex(previous, publications, publishers, changes, publicIndex);
  const platformVersion = options.platformVersion ?? await resolveMarketPlatformVersion();
  const indexes = publicIndex ? [index, publicIndex] : [index];
  for (const { package: pack } of publications) {
    await planMarketCatalog(indexes, {
      root: { id: pack.manifest.id, version: pack.manifest.version, source },
      platformVersion,
      scope: "domain",
    });
  }
  const artifacts: StagedMarketArtifact[] = publications.map(({ package: { manifest }, bytes }) => {
    const release = index.entries
      .find(entry => entry.id === manifest.id)!
      .versions.find(item => item.version === manifest.version)!;
    return {
      id: manifest.id,
      version: manifest.version,
      path: release.artifact.path,
      sha256: release.artifact.sha256,
      bytes,
    };
  });
  const hasChanges = artifacts.length > 0 || !isDeepStrictEqual(previous, index);
  return { hasChanges, platformVersion, index, artifacts };
}
