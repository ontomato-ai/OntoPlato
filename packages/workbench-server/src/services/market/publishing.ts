import { readdir, readFile } from "node:fs/promises";
import { join, relative } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { z } from "zod";
import { readRevision } from "../../../../../scripts/build-support.mjs";
import { runtimeRoot } from "../../content/layout";
import { planMarketCatalog } from "./catalog-plan";
import {
  compareMarketVersions, createMarketPackage, marketCoordinateSchema, marketManifestEntries,
  MarketPackageError, parseMarketIndex, projectMarketIndexEntry, readMarketArchive, readMarketPackage,
  type MarketIndex, type MarketIndexChanges, type MarketPackage, type MarketSource,
} from "./manifest";
import { inspectMarketPublication } from "./publication-owners";

export interface MarketPublication {
  package: MarketPackage;
  bytes: Buffer;
}

export interface MarketPublishers {
  own: readonly string[];
  public: readonly string[];
}

export interface ScannedMarketPackage {
  dir: string;
  relativeDir: string;
  id: string;
  version: string;
  declaration: Record<string, unknown>;
  payloadPath: string;
  payloadIsDirectory: boolean;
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

const compareNames = (left: { name: string }, right: { name: string }) =>
  left.name < right.name ? -1 : left.name > right.name ? 1 : 0;

/** Read the platform version from the repository root pom.xml <revision>. */
export async function resolveMarketPlatformVersion(): Promise<string> {
  return readRevision(await readFile(join(runtimeRoot(), "pom.xml"), "utf8"));
}

/**
 * Scan a source repository's packages directory. Each package directory contains only
 * market.json and either payload.zip or payload/.
 */
export async function scanMarketPackages(packagesDir: string): Promise<ScannedMarketPackage[]> {
  const discovered: ScannedMarketPackage[] = [];
  const coordinates = new Map<string, string>();

  async function visit(directory: string): Promise<void> {
    const entries = (await readdir(directory, { withFileTypes: true })).sort(compareNames);
    const manifestEntry = entries.find(entry => entry.name === "market.json");
    if (manifestEntry) {
      const rel = relative(packagesDir, directory) || ".";
      if (!manifestEntry.isFile()) {
        throw new MarketPackageError(`Expected regular file market.json in ${rel}`);
      }
      const others = entries.filter(entry => entry.name !== "market.json");
      const [payload] = others;
      const validPayload = others.length === 1 && (
        (payload.name === "payload.zip" && payload.isFile()) ||
        (payload.name === "payload" && payload.isDirectory())
      );
      if (!validPayload) {
        throw new MarketPackageError(
          `Package directory ${rel} must contain only market.json and either payload.zip or payload/`,
        );
      }
      const raw = JSON.parse(
        new TextDecoder("utf-8", { fatal: true }).decode(await readFile(join(directory, "market.json"))),
      );
      const declaration = z.record(z.unknown()).parse(raw);
      const { id, version } = marketCoordinateSchema.parse({ id: declaration.id, version: declaration.version });
      const key = `${id}\0${version}`;
      const existing = coordinates.get(key);
      if (existing !== undefined) {
        throw new MarketPackageError(`Duplicate market coordinate ${id}@${version} in ${existing} and ${rel}`);
      }
      coordinates.set(key, rel);
      discovered.push({
        dir: directory,
        relativeDir: rel,
        id,
        version,
        declaration,
        payloadPath: join(directory, payload.name),
        payloadIsDirectory: payload.isDirectory(),
      });
      return;
    }

    for (const entry of entries) {
      const fullPath = join(directory, entry.name);
      if (entry.isDirectory()) {
        await visit(fullPath);
      } else if (entry.isFile() && entry.name === ".gitkeep") {
        continue;
      } else {
        throw new MarketPackageError(
          `Unexpected entry outside a market package directory: ${relative(packagesDir, fullPath)}`,
        );
      }
    }
  }

  await visit(packagesDir);
  return discovered;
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
  const entries = (await readdir(directory, { withFileTypes: true })).sort(compareNames);
  for (const entry of entries) {
    const path = join(directory, entry.name);
    const relativePath = prefix + entry.name;
    if (entry.isDirectory()) await readDirectory(path, relativePath + "/", files);
    else if (entry.isFile()) files.set(relativePath, await readFile(path));
    else throw new MarketPackageError(`Expected a regular package file: ${relativePath}`);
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
  const published = new Set(
    previous.entries.flatMap(entry => entry.versions.map(release => `${entry.id}\0${release.version}`)),
  );
  const pending = (await scanMarketPackages(packagesDir))
    .filter(pkg => !published.has(`${pkg.id}\0${pkg.version}`));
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
