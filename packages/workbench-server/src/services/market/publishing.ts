import { readdir, readFile, stat } from "node:fs/promises";
import { join, relative } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { z } from "zod";
import {
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_PAYLOAD_PREFIX,
} from "@ontomato/contracts/execution-engine-plugins";
import { readRevision } from "../../../../../scripts/build-support.mjs";
import { runtimeRoot } from "../../content/layout";
import { conflictingMarketPackageIds, planMarketCatalog } from "./catalog-plan";
import {
  compareMarketVersions, createMarketPackage, MARKET_MANIFEST_NAME, marketCoordinateSchema, marketKindOf,
  marketManifestEntries, MarketPackageError, parseMarketIndex, projectMarketIndexEntry, readMarketArchiveWithModes,
  readMarketPackage,
  type MarketIndex, type MarketIndexChanges, type MarketKind, type MarketPackage, type MarketSource,
} from "./manifest";
import { inspectMarketPublication } from "./publication-owners";

export interface MarketPublication {
  package: MarketPackage;
  bytes: Buffer;
}

/** Package kinds whose native export archive already carries ontoplato-market.json. */
const SELF_DECLARING_KINDS = new Set<MarketKind>(["application"]);

export type ScannedMarketPackage =
  | {
    shape: "archive";
    dir: string;
    relativeDir: string;
    id: string;
    version: string;
    package: MarketPackage;
  }
  | {
    shape: "declaration";
    dir: string;
    relativeDir: string;
    id: string;
    version: string;
    declaration: Record<string, unknown>;
    payloadPath: string;
    payloadIsDirectory: boolean;
  };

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
 * Scan a source repository's packages directory.
 * Self-declaring kinds (application) contain only package.zip (carrying ontoplato-market.json).
 * Other kinds contain only market.json and either payload.zip or payload/.
 */
export async function scanMarketPackages(packagesDir: string): Promise<ScannedMarketPackage[]> {
  const discovered: ScannedMarketPackage[] = [];
  const coordinates = new Map<string, string>();

  function recordCoordinate(id: string, version: string, rel: string): void {
    const key = `${id}\0${version}`;
    const existing = coordinates.get(key);
    if (existing !== undefined) {
      throw new MarketPackageError(`Duplicate market coordinate ${id}@${version} in ${existing} and ${rel}`);
    }
    coordinates.set(key, rel);
  }

  async function visit(directory: string): Promise<void> {
    const entries = (await readdir(directory, { withFileTypes: true })).sort(compareNames);
    const packageEntry = entries.find(entry => entry.name === "package.zip");
    const manifestEntry = entries.find(entry => entry.name === "market.json");

    if (packageEntry) {
      const rel = relative(packagesDir, directory) || ".";
      if (!packageEntry.isFile()) {
        throw new MarketPackageError(`Expected regular file package.zip in ${rel}`);
      }
      if (entries.length !== 1) {
        throw new MarketPackageError(`Package directory ${rel} must contain only package.zip`);
      }
      const pack = readMarketPackage(await readFile(join(directory, "package.zip")));
      if (!SELF_DECLARING_KINDS.has(pack.manifest.kind)) {
        throw new MarketPackageError(
          `Package kind ${pack.manifest.kind} in ${rel} must use market.json with payload.zip or payload/`,
        );
      }
      recordCoordinate(pack.manifest.id, pack.manifest.version, rel);
      discovered.push({
        shape: "archive",
        dir: directory,
        relativeDir: rel,
        id: pack.manifest.id,
        version: pack.manifest.version,
        package: pack,
      });
      return;
    }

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
      const kind = marketKindOf(id);
      if (SELF_DECLARING_KINDS.has(kind)) {
        throw new MarketPackageError(
          `Package kind ${kind} in ${rel} must be submitted as package.zip without market.json`,
        );
      }
      recordCoordinate(id, version, rel);
      discovered.push({
        shape: "declaration",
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
  previous: MarketIndex, publications: readonly MarketPublication[],
  changes: MarketIndexChanges, publicIndex?: MarketIndex,
): MarketIndex {
  const { source } = previous;
  const entries = new Map(previous.entries.map(entry => [entry.id, { ...entry, versions: [...entry.versions] }]));
  const publicEntries = new Map(publicIndex?.entries.map(entry => [entry.id, entry.versions]));
  for (const publication of publications) {
    const { manifest } = publication.package;
    const { id, version } = manifest;
    const existing = entries.get(id);
    if (existing?.versions.some(item => item.version === version) ||
        publicEntries.get(id)?.some(item => item.version === version)) {
      throw new MarketPackageError(`Market version is already published: ${id}@${version}`);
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
  const next = parseMarketIndex({ source, entries: [...entries.values()] }, source);
  if (publicIndex) {
    const conflicting = conflictingMarketPackageIds([next, publicIndex]);
    for (const { package: { manifest: { id } } } of publications) {
      if (conflicting.has(id)) {
        throw new MarketPackageError(`Market package ${id} has unarchived versions in both market sources`);
      }
    }
  }
  return next;
}

async function readDirectory(
  directory: string,
  prefix = "",
  files = new Map<string, Uint8Array>(),
  executablePaths = new Set<string>(),
): Promise<{ files: Map<string, Uint8Array>; executablePaths: Set<string> }> {
  const entries = (await readdir(directory, { withFileTypes: true })).sort(compareNames);
  for (const entry of entries) {
    const path = join(directory, entry.name);
    const relativePath = prefix + entry.name;
    if (entry.isDirectory()) {
      await readDirectory(path, relativePath + "/", files, executablePaths);
    } else if (entry.isFile()) {
      const [content, info] = await Promise.all([readFile(path), stat(path)]);
      files.set(relativePath, content);
      if ((info.mode & 0o111) !== 0) executablePaths.add(relativePath);
    } else {
      throw new MarketPackageError(`Expected a regular package file: ${relativePath}`);
    }
  }
  return { files, executablePaths };
}

async function packSourcePackage(pkg: ScannedMarketPackage, source: MarketSource): Promise<MarketPublication> {
  if (pkg.shape === "archive") {
    const bytes = createMarketPackage(pkg.package.files, pkg.package.manifest, source);
    return { package: readMarketPackage(bytes), bytes };
  }
  const loaded = pkg.payloadIsDirectory
    ? await readDirectory(pkg.payloadPath)
    : readMarketArchiveWithModes(await readFile(pkg.payloadPath));
  const { files } = loaded;
  let executablePaths = loaded.executablePaths;
  if (marketManifestEntries(files).length > 0) {
    throw new MarketPackageError(`Payload in ${pkg.relativeDir} must not contain ${MARKET_MANIFEST_NAME}`);
  }
  let payload = files;
  let prefix = "";
  const kind = marketKindOf(pkg.id);
  if (kind === "skill" && !files.has("SKILL.md")) {
    const nestedSkillMd = [...files.keys()].filter(entry => /^[^/]+\/SKILL\.md$/u.test(entry));
    if (nestedSkillMd.length === 1) {
      const candidatePrefix = nestedSkillMd[0]!.slice(0, -"SKILL.md".length);
      if ([...files.keys()].every(entry => entry.startsWith(candidatePrefix))) {
        prefix = candidatePrefix;
        payload = new Map([...files].map(([entry, bytes]) => [entry.slice(prefix.length), bytes]));
        executablePaths = new Set([...executablePaths].map(entry => entry.slice(prefix.length)));
      }
    }
  } else if (kind === "identity-plugin" || kind === "data-adapter") {
    const hasTopLevelJar = [...files.keys()].some(entry => !entry.includes("/") && entry.toLowerCase().endsWith(".jar"));
    if (!hasTopLevelJar) {
      const firstEntry = [...files.keys()][0];
      const slash = firstEntry?.indexOf("/") ?? -1;
      if (slash > 0) {
        const candidatePrefix = firstEntry!.slice(0, slash + 1);
        const allInside = [...files.keys()].every(entry => entry.startsWith(candidatePrefix));
        const hasChildJar = [...files.keys()].some(entry => {
          const rest = entry.slice(candidatePrefix.length);
          return !rest.includes("/") && rest.toLowerCase().endsWith(".jar");
        });
        if (allInside && hasChildJar) {
          prefix = candidatePrefix;
          payload = new Map([...files].map(([entry, bytes]) => [entry.slice(prefix.length), bytes]));
          executablePaths = new Set([...executablePaths].map(entry => entry.slice(prefix.length)));
        }
      }
    }
  } else if (kind === "execution-engine-adapter" && !files.has(ENGINE_PLUGIN_DECLARATION_PATH)) {
    if (files.has("adapter.json")) {
      payload = new Map([...files].map(([entry, bytes]) => [`${ENGINE_PLUGIN_PAYLOAD_PREFIX}${entry}`, bytes]));
      executablePaths = new Set([...executablePaths].map(entry => `${ENGINE_PLUGIN_PAYLOAD_PREFIX}${entry}`));
    } else {
      const nestedDeclaration = [...files.keys()].filter(entry =>
        entry.endsWith(`/${ENGINE_PLUGIN_DECLARATION_PATH}`) && entry.split("/").length === 3,
      );
      if (nestedDeclaration.length === 1) {
        const candidatePrefix = nestedDeclaration[0]!.slice(0, -ENGINE_PLUGIN_DECLARATION_PATH.length);
        if ([...files.keys()].every(entry => entry.startsWith(candidatePrefix))) {
          prefix = candidatePrefix;
          payload = new Map([...files].map(([entry, bytes]) => [entry.slice(prefix.length), bytes]));
          executablePaths = new Set([...executablePaths].map(entry => entry.slice(prefix.length)));
        }
      }
    }
  }
  const bytes = createMarketPackage(payload, pkg.declaration, source, prefix, executablePaths);
  return { package: readMarketPackage(bytes), bytes };
}

/**
 * Stage all unpublished coordinates from a source repository in one pass:
 * pack and verify each new package, merge them with catalog changes into the next index,
 * then plan dependencies for every staged package on the complete new index.
 */
export async function stageMarketSource(options: StageMarketOptions): Promise<StageMarketResult> {
  const { source, packagesDir, previous, changes, publicIndex } = options;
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
  const index = buildMarketIndex(previous, publications, changes, publicIndex);
  const platformVersion = options.platformVersion ?? await resolveMarketPlatformVersion();
  const indexes = publicIndex ? [index, publicIndex] : [index];
  for (const { package: pack } of publications) {
    const kind = pack.manifest.kind;
    const scope = kind === "identity-plugin" || kind === "data-adapter" || kind === "execution-engine-adapter"
      ? "deployment"
      : "domain";
    await planMarketCatalog(indexes, {
      root: { id: pack.manifest.id, version: pack.manifest.version, source },
      platformVersion,
      scope,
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
