import { createHash } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import AdmZip from "adm-zip";
import semver from "semver";
import { z } from "zod";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import {
  MARKET_MANIFEST_NAME,
  MARKET_PACKAGE_BYTE_LIMIT,
  marketIdSchema,
  marketKindSchema,
  marketScopeKindSchema,
  marketSemverRangeSchema,
  marketSemverSchema,
  marketSourceLevelSchema,
} from "@ontomato/contracts/market";

export { MARKET_MANIFEST_NAME, MARKET_PACKAGE_BYTE_LIMIT, marketSourceLevelSchema } from "@ontomato/contracts/market";

const slug = "[a-z0-9]+(?:[-_.][a-z0-9]+)*";
const marketId = marketIdSchema;
const text = z.string().min(1).refine(value => value.trim() === value && value.length > 0);
const textList = z.array(text).min(1);
const version = marketSemverSchema;
const versionRange = marketSemverRangeSchema;
const checksum = z.string().regex(/^sha256:[a-f0-9]{64}$/u);

const input = z.object({
  key: text,
  title: text.refine(value => value.length <= 200, "Input title must contain at most 200 characters"),
  names: z.record(text, z.string().trim().min(1).max(200)).optional(),
  required: z.boolean(),
  usePoints: textList,
  disableWhenMissing: textList.optional(),
});
const inputs = z.array(z.discriminatedUnion("type", [
  input.extend({
    type: z.literal("package"),
    id: marketId,
    versionRange,
    scopes: z.array(marketScopeKindSchema).min(1),
    uses: textList,
  }).strict(),
  input.extend({
    type: z.literal("site"),
    inputType: text,
    constraints: z.record(z.unknown()),
    dependsOn: z.array(text).optional(),
  }).strict(),
])).superRefine((items, context) => {
  const issue = (path: (string | number)[], message: string) =>
    context.addIssue({ code: z.ZodIssueCode.custom, path, message });
  const keys = new Set<string>();
  items.forEach((item, index) => {
    if (keys.has(item.key)) issue([index, "key"], "Duplicate input key");
    if (!item.required && !item.disableWhenMissing) {
      issue([index, "disableWhenMissing"], "Optional inputs must declare what to disable");
    }
    if (item.disableWhenMissing?.some(point => !item.usePoints.includes(point))) {
      issue([index, "disableWhenMissing"], "Disabled points must be declared in usePoints");
    }
    if (item.type === "site" && item.dependsOn?.some(key => !keys.has(key))) {
      issue([index, "dependsOn"], "Input prerequisites must be declared earlier");
    }
    keys.add(item.key);
  });
});

const identityFields = { id: marketId, kind: marketKindSchema };
const releaseFields = {
  version,
  platformRange: versionRange,
  title: text,
  description: text,
  provides: z.array(text),
  inputs,
};
const maintainer = z.object({ name: text, contact: text }).strict();
export const marketCoordinateSchema = z.object({ id: marketId, version }).strict();

function checkKind(value: { id: string; kind: z.infer<typeof marketKindSchema> }, context: z.RefinementCtx) {
  if (marketKindOf(value.id) !== value.kind) {
    context.addIssue({ code: z.ZodIssueCode.custom, path: ["kind"], message: "Kind must match the market identifier" });
  }
}

const manifestDeclaration = z.object({
  ...identityFields,
  ...releaseFields,
  maintainer,
  checksum,
  sourceLevel: marketSourceLevelSchema,
}).strict();
const manifestSchema = manifestDeclaration.superRefine(checkKind);
const indexVersionSchema = z.object({
  ...releaseFields,
  artifact: z.object({ path: text, sha256: checksum }).strict(),
  archived: z.boolean(),
}).strict();
const indexEntrySchema = z.object({
  ...identityFields,
  maintainer,
  versions: z.array(indexVersionSchema).min(1),
}).strict().superRefine(checkKind);

export const marketIndexSchema = z.object({
  source: marketSourceLevelSchema,
  entries: z.array(indexEntrySchema),
}).strict().transform((index, context) => {
  const { source, entries } = index;
  const ids = new Set<string>();
  entries.forEach((entry, entryIndex) => {
    const path = ["entries", entryIndex];
    const issue = (suffix: (string | number)[], message: string) =>
      context.addIssue({ code: z.ZodIssueCode.custom, path: [...path, ...suffix], message });
    if (ids.has(entry.id)) issue(["id"], "Duplicate market identifier");
    ids.add(entry.id);
    const versions = new Set<string>();
    entry.versions.forEach((release, position) => {
      if (versions.has(release.version)) issue(["versions", position, "version"], "Duplicate market version");
      versions.add(release.version);
      if (position > 0 && compareMarketVersions(entry.versions[position - 1].version, release.version) < 0) {
        issue(["versions", position, "version"], "Versions must be in descending SemVer order");
      }
      if (release.artifact.path !== marketArtifactPath(source, { id: entry.id, version: release.version })) {
        issue(["versions", position, "artifact", "path"], "Artifact path must match its market coordinate and source");
      }
    });
  });
  return index;
});

export const marketIndexChangesSchema = z.object({
  maintainers: z.array(z.object({ id: marketId, maintainer }).strict()).default([]),
  archive: z.array(marketCoordinateSchema).default([]),
}).strict();

export type MarketCoordinate = z.infer<typeof marketCoordinateSchema>;
export type MarketIndex = z.infer<typeof marketIndexSchema>;
export type MarketIndexEntry = MarketIndex["entries"][number];
export type MarketIndexVersion = MarketIndexEntry["versions"][number];
export type MarketSource = MarketIndex["source"];
export type MarketIndexChanges = z.infer<typeof marketIndexChangesSchema>;

export type MarketManifest = z.infer<typeof manifestSchema>;
export type MarketKind = MarketManifest["kind"];
export type MarketPackageInput = Extract<MarketManifest["inputs"][number], { type: "package" }>;

export interface MarketPackage {
  manifest: MarketManifest;
  files: ReadonlyMap<string, Uint8Array>;
  archiveBytes?: Buffer;
}

export class MarketPackageError extends Error {}
export class MarketPlatformVersionError extends Error {}

/** Suggest a manifest segment using the same grammar the manifest validates. */
export function marketSlug(text: string): string {
  return text.normalize("NFKD").toLowerCase().replace(/\p{Mark}/gu, "").match(new RegExp(slug, "gu"))?.join("-") ?? "";
}

export function marketKindOf(id: string): MarketKind {
  return id.split(":")[1] as MarketKind;
}

export function parseMarketManifest(value: unknown): MarketManifest {
  const parsed = manifestSchema.safeParse(value);
  if (!parsed.success) throw new MarketPackageError(parsed.error.issues.map(issue =>
    `${issue.path.join(".") || MARKET_MANIFEST_NAME}: ${issue.message}`).join("\n"));
  return parsed.data;
}

export function parseMarketIndex(value: unknown, source: MarketSource): MarketIndex {
  const index = marketIndexSchema.parse(value);
  if (index.source !== source) {
    throw new MarketPackageError(`Expected the ${source} market index, got ${index.source}`);
  }
  return index;
}

export function marketArtifactKey({ id, version }: MarketCoordinate): string {
  return createHash("sha256").update(JSON.stringify([id, version]), "utf8").digest("hex");
}

export function marketArtifactPath(source: MarketSource, coordinate: MarketCoordinate): string {
  const directory = `market-${marketArtifactKey(coordinate)}`;
  return source === "public" ? `${directory}/package.zip` : `${directory}/1.0.0/package.zip`;
}

export function marketArtifactChecksum(bytes: Uint8Array): string {
  return `sha256:${createHash("sha256").update(bytes).digest("hex")}`;
}

function indexDeclaration({ version, platformRange, title, description, provides, inputs }: MarketManifest) {
  return { version, platformRange, title, description, provides, inputs };
}

function checkSource(manifest: MarketManifest, source: MarketSource): void {
  if (manifest.sourceLevel !== source) {
    throw new MarketPackageError(`Market package ${manifest.id}@${manifest.version} declares ${manifest.sourceLevel}, expected ${source}`);
  }
}

export function projectMarketIndexEntry(
  manifest: MarketManifest, source: MarketSource, bytes: Uint8Array,
): MarketIndexEntry {
  checkSource(manifest, source);
  return {
    id: manifest.id,
    kind: manifest.kind,
    maintainer: manifest.maintainer,
    versions: [{
      ...indexDeclaration(manifest),
      artifact: { path: marketArtifactPath(source, manifest), sha256: marketArtifactChecksum(bytes) },
      archived: false,
    }],
  };
}

export function verifyMarketArtifact(
  bytes: Buffer, source: MarketSource, id: string, release: MarketIndexVersion,
): MarketPackage {
  if (marketArtifactChecksum(bytes) !== release.artifact.sha256) {
    throw new MarketPackageError(`Market artifact download checksum does not match for ${id}@${release.version}`);
  }
  const pack = readMarketPackage(bytes);
  checkSource(pack.manifest, source);
  const { artifact: _artifact, archived: _archived, ...declaration } = release;
  if (pack.manifest.id !== id || !isDeepStrictEqual(indexDeclaration(pack.manifest), declaration)) {
    throw new MarketPackageError(`Market package does not match the index declaration for ${id}@${release.version}`);
  }
  return pack;
}

function platformComparators(range: string) {
  return new semver.Range(range).set.map(group => group.map(comparator => {
    const { operator, semver: version } = comparator;
    return comparator.value ? `${operator}${version.major}.${version.minor}.${version.patch}` : "";
  }).filter(Boolean));
}

export function marketPlatformCore(buildVersion: string): string {
  const parsed = semver.parse(buildVersion);
  if (!parsed) throw new MarketPlatformVersionError("Platform build metadata does not contain a SemVer version");
  return `${parsed.major}.${parsed.minor}.${parsed.patch}`;
}

export function supportsMarketPlatform(range: string, buildVersion: string): boolean {
  const core = marketPlatformCore(buildVersion);
  return platformComparators(range).some(group => group.every(comparator => semver.satisfies(core, comparator)));
}

export function satisfiesMarketVersion(candidate: string, range: string): boolean {
  return semver.satisfies(candidate, range);
}

export function compareMarketVersions(a: string, b: string): number {
  return semver.compare(a, b) || semver.compareBuild(a, b);
}

/** Hash UTF-8 path order with each path and payload prefixed by its unsigned 64-bit big-endian byte length. */
export function marketPayloadChecksum(files: ReadonlyMap<string, Uint8Array>): string {
  const entries = [...files].filter(([name]) => name !== MARKET_MANIFEST_NAME)
    .map(([name, bytes]) => ({ path: Buffer.from(name, "utf8"), bytes }));
  entries.sort((a, b) => Buffer.compare(a.path, b.path));
  const hash = createHash("sha256");
  const length = Buffer.alloc(8);
  for (const { path, bytes } of entries) {
    for (const part of [path, bytes]) {
      length.writeBigUInt64BE(BigInt(part.byteLength));
      hash.update(length).update(part);
    }
  }
  return `sha256:${hash.digest("hex")}`;
}

export function readMarketArchiveWithModes(bytes: Buffer): {
  files: Map<string, Uint8Array>;
  executablePaths: Set<string>;
} {
  if (bytes.length > MARKET_PACKAGE_BYTE_LIMIT) throw new MarketPackageError("Market ZIP exceeds the size limit");
  const files = new Map<string, Uint8Array>();
  const executablePaths = new Set<string>();
  let expandedBytes = 0;
  const paths = new Set<string>();
  try {
    for (const entry of new AdmZip(bytes).getEntries()) {
      const path = entry.isDirectory ? entry.entryName.replace(/\/$/u, "") : entry.entryName;
      const unixMode = (entry.attr >>> 16) & 0xffff;
      const fileType = unixMode & 0o170000;
      if (
        !runtimeRelativePathSchema.safeParse(path).success
        || fileType === 0o120000
        || (fileType !== 0 && fileType !== 0o100000 && fileType !== 0o040000)
      ) {
        throw new MarketPackageError(`Invalid ZIP entry: ${path}`);
      }
      if (paths.has(path)) throw new MarketPackageError(`Duplicate ZIP entry: ${path}`);
      paths.add(path);
      if (!entry.isDirectory) {
        if (expandedBytes + entry.header.size > MARKET_PACKAGE_BYTE_LIMIT) {
          throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
        }
        const payload = entry.getData();
        expandedBytes += payload.byteLength;
        if (expandedBytes > MARKET_PACKAGE_BYTE_LIMIT) throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
        files.set(path, payload);
        if ((fileType === 0 || fileType === 0o100000) && (unixMode & 0o111) !== 0) {
          executablePaths.add(path);
        }
      }
    }
  } catch (error) {
    if (error instanceof MarketPackageError) throw error;
    throw new MarketPackageError("Cannot read market package ZIP", { cause: error });
  }
  for (const path of paths) {
    let parent = path.lastIndexOf("/");
    while (parent !== -1) {
      if (files.has(path.slice(0, parent))) throw new MarketPackageError("ZIP path is both a file and a directory");
      parent = path.lastIndexOf("/", parent - 1);
    }
  }
  return { files, executablePaths };
}

export function readMarketArchive(bytes: Buffer): Map<string, Uint8Array> {
  return readMarketArchiveWithModes(bytes).files;
}

function readManifestJson(bytes: Uint8Array): unknown {
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch (error) {
    throw new MarketPackageError(`Invalid UTF-8 JSON in ${MARKET_MANIFEST_NAME}`, { cause: error });
  }
}

export function marketManifestEntries(archive: ReadonlyMap<string, Uint8Array>) {
  return [...archive].filter(([path]) => path.split("/").at(-1) === MARKET_MANIFEST_NAME);
}

/**
 * Detects whether a set of non-directory archive or upload paths declares a top-level market manifest:
 * - archive root (`ontoplato-market.json`), or
 * - single wrapping top-level directory (`<dir>/ontoplato-market.json` when `allowTopLevelDirectory` is enabled
 *   and every entry resides under `<dir>/`).
 * Nested resource files such as `assets/ontoplato-market.json` are never treated as market manifests.
 */
export function hasTopLevelMarketManifest(
  entryPaths: Iterable<string>,
  options: { allowTopLevelDirectory?: boolean } = {},
): boolean {
  const allowTopLevelDirectory = options.allowTopLevelDirectory ?? true;
  const normalized: string[] = [];
  for (const rawPath of entryPaths) {
    const cleaned = rawPath.replace(/^\.\/+/u, "").replace(/\/+$/u, "");
    if (cleaned.length > 0) normalized.push(cleaned);
  }
  if (!normalized.length) return false;
  if (normalized.includes(MARKET_MANIFEST_NAME)) return true;
  if (!allowTopLevelDirectory) return false;
  const firstSlash = normalized[0]!.indexOf("/");
  if (firstSlash <= 0) return false;
  const prefix = normalized[0]!.slice(0, firstSlash + 1);
  if (!normalized.every(path => path.startsWith(prefix))) return false;
  return normalized.includes(`${prefix}${MARKET_MANIFEST_NAME}`);
}

/** Fast check used by legacy manual ZIP upload entrypoints to detect market-packaged archives. */
export function hasMarketManifest(
  bytes: Buffer,
  options: { allowTopLevelDirectory?: boolean } = {},
): boolean {
  try {
    const paths = new AdmZip(bytes)
      .getEntries()
      .filter(entry => !entry.isDirectory)
      .map(entry => entry.entryName);
    return hasTopLevelMarketManifest(paths, options);
  } catch {
    return false;
  }
}

// Fixed DOS timestamp for 2020-01-01 00:00:00 written directly to header.timeval so AdmZip's
// local-timezone fromDate2DOS() never shifts bytes across TZ settings.
const DETERMINISTIC_ZIP_DOS_TIME = ((((2020 - 1980) << 9) | (1 << 5) | 1) << 16) >>> 0;
// Unix v2.0 central-header version made by, matching addFile's 0o100644 Unix file mode across OSes.
const DETERMINISTIC_ZIP_MADE = 0x0314;

export function compareCodePoint(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

/** Build a deterministic ZIP archive with code-point sorted entries and fixed timezone-independent timestamps. */
export function createDeterministicZip(
  entries: Iterable<readonly [string, Uint8Array, number?]>,
): Buffer<ArrayBuffer> {
  const zip = new AdmZip(undefined, { noSort: true });
  const sorted = [...entries].sort(([left], [right]) => compareCodePoint(left, right));
  for (const [path, bytes, mode] of sorted) {
    const entry = zip.addFile(path, Buffer.from(bytes), "", mode ?? 0o644);
    const header = entry.header as AdmZip.EntryHeader & { timeval: number };
    header.timeval = DETERMINISTIC_ZIP_DOS_TIME;
    header.made = DETERMINISTIC_ZIP_MADE;
  }
  return zip.toBuffer();
}

export function createMarketPackage(payload: ReadonlyMap<string, Uint8Array>, declaration: unknown, source: MarketSource,
  prefix = "", executablePaths?: ReadonlySet<string>,
): Buffer<ArrayBuffer> {
  const manifest = {
    ...z.record(z.unknown()).parse(declaration),
    sourceLevel: source,
    checksum: marketPayloadChecksum(payload),
  };
  const entries: Array<readonly [string, Uint8Array, number]> = [
    ...[...payload].map(([path, bytes]) => [
      prefix + path,
      bytes,
      executablePaths?.has(path) ? 0o755 : 0o644,
    ] as const),
    [prefix + MARKET_MANIFEST_NAME, Buffer.from(JSON.stringify(manifest, null, 2)), 0o644],
  ];
  const bytes = createDeterministicZip(entries);
  readMarketPackage(bytes);
  return bytes;
}

export function isMarketBundleArchive(archive: ReadonlyMap<string, Uint8Array>): boolean {
  return archive.size > 0
    && marketManifestEntries(archive).length === 0
    && [...archive.keys()].every(path => /^[^/]+\.zip$/iu.test(path));
}

export function parseMarketPackageArchive(
  archive: ReadonlyMap<string, Uint8Array>,
  archiveBytes?: Buffer,
): MarketPackage {
  const manifests = marketManifestEntries(archive);
  if (manifests.length !== 1) throw new MarketPackageError(`Expected one ${MARKET_MANIFEST_NAME} in the ZIP`);
  const [[path, manifestBytes]] = manifests;
  const manifest = parseMarketManifest(readManifestJson(manifestBytes));
  const prefix = path.slice(0, path.lastIndexOf("/") + 1);
  if (prefix && (prefix.split("/").length !== 2 || manifest.kind === "component-package" || manifest.kind === "application")) {
    throw new MarketPackageError(`Unexpected location for ${MARKET_MANIFEST_NAME}: ${path}`);
  }
  const files = new Map<string, Uint8Array>();
  for (const [name, payload] of archive) {
    if (!name.startsWith(prefix)) throw new MarketPackageError(`File is outside the package root: ${name}`);
    if (name !== path) files.set(name.slice(prefix.length), payload);
  }
  if (!files.size || marketPayloadChecksum(files) !== manifest.checksum) {
    throw new MarketPackageError("Market package payload checksum does not match");
  }
  return { manifest, files, ...(archiveBytes ? { archiveBytes } : {}) };
}

export function readMarketPackage(bytes: Buffer): MarketPackage {
  return parseMarketPackageArchive(readMarketArchive(bytes), bytes);
}
