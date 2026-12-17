import { createHash } from "node:crypto";
import { Readable } from "node:stream";
import { isDeepStrictEqual } from "node:util";
import { crc32, createInflateRaw, inflateRawSync } from "node:zlib";
import AdmZip from "adm-zip";
import semver from "semver";
import { z } from "zod";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import { ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES } from "@ontomato/contracts/execution-engine-plugins";
import {
  MARKET_MANIFEST_NAME,
  MARKET_PACKAGE_BYTE_LIMIT,
  MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT,
  marketIdSchema,
  marketKindSchema,
  marketScopeKindSchema,
  marketSemverRangeSchema,
  marketSemverSchema,
  marketSourceLevelSchema,
} from "@ontomato/contracts/market";

export {
  MARKET_MANIFEST_NAME,
  MARKET_PACKAGE_BYTE_LIMIT,
  MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT,
  marketSourceLevelSchema,
} from "@ontomato/contracts/market";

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
  fileSizes?: ReadonlyMap<string, number>;
  archiveBytes?: Buffer;
}

export interface MarketZipLimits {
  maxPackageBytes?: number;
  maxExtractedBytes?: number;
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

/** Streaming-verify a downloaded market artifact so large execution engine payloads never inflate whole into RAM. */
export async function verifyMarketArtifact(
  bytes: Buffer, source: MarketSource, id: string, release: MarketIndexVersion,
): Promise<MarketPackage> {
  if (marketArtifactChecksum(bytes) !== release.artifact.sha256) {
    throw new MarketPackageError(`Market artifact download checksum does not match for ${id}@${release.version}`);
  }
  const pack = await readMarketPackageAsync(bytes);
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

const ZIP_METHOD_STORED = 0;
const ZIP_METHOD_DEFLATED = 8;
const ZIP_FLAG_ENCRYPTED = 0x01;
const MARKET_RETAINED_BINARY_BYTE_LIMIT = ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES;
const EMPTY_FILE_PLACEHOLDER = new Uint8Array(0);

interface ScannedMarketZipEntry {
  path: string;
  entry: AdmZip.IZipEntry;
}

function resolveZipLimits(limits?: MarketZipLimits): { maxPackageBytes: number; maxExtractedBytes: number } {
  return {
    maxPackageBytes: limits?.maxPackageBytes ?? MARKET_PACKAGE_BYTE_LIMIT,
    maxExtractedBytes: limits?.maxExtractedBytes ?? MARKET_PACKAGE_EXTRACTED_BYTE_LIMIT,
  };
}

function scanMarketZipEntries(bytes: Buffer, limits?: MarketZipLimits): {
  fileEntries: ScannedMarketZipEntry[];
  directoryPaths: string[];
  executablePaths: Set<string>;
  maxExtractedBytes: number;
} {
  const { maxPackageBytes, maxExtractedBytes } = resolveZipLimits(limits);
  if (bytes.length > maxPackageBytes) throw new MarketPackageError("Market ZIP exceeds the size limit");
  const fileEntries: ScannedMarketZipEntry[] = [];
  const directoryPaths: string[] = [];
  const filePaths = new Set<string>();
  const executablePaths = new Set<string>();
  const paths = new Set<string>();
  let declaredExpandedBytes = 0;
  try {
    for (const entry of new AdmZip(bytes).getEntries()) {
      const unixMode = (entry.attr >>> 16) & 0xffff;
      const fileType = unixMode & 0o170000;
      const isDirectory = entry.isDirectory || fileType === 0o040000;
      const path = isDirectory ? entry.entryName.replace(/\/+$/u, "") : entry.entryName;
      if (
        !runtimeRelativePathSchema.safeParse(path).success
        || fileType === 0o120000
        || (fileType !== 0 && fileType !== 0o100000 && fileType !== 0o040000)
      ) {
        throw new MarketPackageError(`Invalid ZIP entry: ${path}`);
      }
      if ((entry.header.flags & ZIP_FLAG_ENCRYPTED) !== 0) {
        throw new MarketPackageError(`Encrypted ZIP entry is not supported: ${path}`);
      }
      if (entry.header.method !== ZIP_METHOD_STORED && entry.header.method !== ZIP_METHOD_DEFLATED) {
        throw new MarketPackageError(`Unsupported ZIP compression method: ${entry.header.method}`);
      }
      if (paths.has(path)) throw new MarketPackageError(`Duplicate ZIP entry: ${path}`);
      paths.add(path);
      if (isDirectory) {
        directoryPaths.push(path);
      } else {
        declaredExpandedBytes += entry.header.size;
        if (declaredExpandedBytes > maxExtractedBytes) {
          throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
        }
        filePaths.add(path);
        fileEntries.push({ path, entry });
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
      if (filePaths.has(path.slice(0, parent))) throw new MarketPackageError("ZIP path is both a file and a directory");
      parent = path.lastIndexOf("/", parent - 1);
    }
  }
  return { fileEntries, directoryPaths, executablePaths, maxExtractedBytes };
}

function readCheckedCompressedEntry(entry: AdmZip.IZipEntry, remainingBudget: number): {
  expectedSize: number;
  compressed: Buffer;
} {
  const expectedSize = entry.header.size;
  if (expectedSize > remainingBudget) {
    throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
  }
  let compressed: Buffer;
  try {
    compressed = entry.getCompressedData();
  } catch (error) {
    throw new MarketPackageError("Cannot read market package ZIP", { cause: error });
  }
  if (compressed.byteLength !== entry.header.compressedSize) {
    throw new MarketPackageError("Cannot read market package ZIP");
  }
  return { expectedSize, compressed };
}

/**
 * Decompress a single ZIP entry using a zero-copy compressed slice and native zlib inflate/CRC32,
 * avoiding AdmZip's double full-entry allocation and pure-JS CRC loop on large engine binaries.
 */
function decompressMarketZipEntry(entry: AdmZip.IZipEntry, remainingBudget: number): Buffer {
  const { expectedSize, compressed } = readCheckedCompressedEntry(entry, remainingBudget);
  let payload: Buffer;
  if (entry.header.method === ZIP_METHOD_STORED) {
    if (compressed.byteLength !== expectedSize) {
      throw new MarketPackageError("Cannot read market package ZIP");
    }
    payload = compressed;
  } else if (entry.header.method === ZIP_METHOD_DEFLATED) {
    if (expectedSize === 0 && compressed.byteLength === 0) {
      payload = Buffer.alloc(0);
    } else {
      try {
        payload = inflateRawSync(compressed, { maxOutputLength: Math.max(1, Math.min(expectedSize, remainingBudget)) });
      } catch (error) {
        if ((error as NodeJS.ErrnoException | null)?.code === "ERR_BUFFER_TOO_LARGE" && expectedSize >= remainingBudget) {
          throw new MarketPackageError("Expanded market ZIP exceeds the size limit", { cause: error });
        }
        throw new MarketPackageError("Cannot read market package ZIP", { cause: error });
      }
      if (payload.byteLength > remainingBudget) {
        throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
      }
      if (payload.byteLength !== expectedSize) {
        throw new MarketPackageError("Cannot read market package ZIP");
      }
    }
  } else {
    throw new MarketPackageError("Cannot read market package ZIP");
  }
  if ((crc32(payload) >>> 0) !== (entry.header.crc >>> 0)) {
    throw new MarketPackageError("Cannot read market package ZIP");
  }
  return payload;
}

const STREAM_INFLATE_CHUNK_BYTES = 256 * 1024;

/**
 * Stream-decompress a single ZIP entry in 256 KiB chunks with native CRC32 verification so large
 * multi-architecture execution engine binaries are verified in constant memory.
 */
async function streamMarketZipEntry(
  entry: AdmZip.IZipEntry,
  remainingBudget: number,
  onChunk: (chunk: Buffer) => void,
): Promise<number> {
  const { expectedSize, compressed } = readCheckedCompressedEntry(entry, remainingBudget);
  if (entry.header.method === ZIP_METHOD_STORED) {
    if (compressed.byteLength !== expectedSize || (crc32(compressed) >>> 0) !== (entry.header.crc >>> 0)) {
      throw new MarketPackageError("Cannot read market package ZIP");
    }
    if (compressed.byteLength > 0) onChunk(compressed);
    return compressed.byteLength;
  }
  if (entry.header.method !== ZIP_METHOD_DEFLATED) {
    throw new MarketPackageError("Cannot read market package ZIP");
  }
  if (expectedSize === 0 && compressed.byteLength === 0) {
    if ((entry.header.crc >>> 0) !== 0) {
      throw new MarketPackageError("Cannot read market package ZIP");
    }
    return 0;
  }

  const maxAllowed = Math.min(expectedSize, remainingBudget);
  const source = Readable.from((function* () {
    for (let offset = 0; offset < compressed.byteLength; offset += STREAM_INFLATE_CHUNK_BYTES) {
      yield compressed.subarray(offset, Math.min(offset + STREAM_INFLATE_CHUNK_BYTES, compressed.byteLength));
    }
  })());
  const inflater = createInflateRaw({ chunkSize: STREAM_INFLATE_CHUNK_BYTES });
  source.pipe(inflater);

  let actualBytes = 0;
  let crc = 0;
  try {
    for await (const part of inflater) {
      const chunk = Buffer.isBuffer(part) ? part : Buffer.from(part as Uint8Array);
      actualBytes += chunk.byteLength;
      if (actualBytes > maxAllowed) {
        throw new MarketPackageError(
          expectedSize >= remainingBudget ? "Expanded market ZIP exceeds the size limit" : "Cannot read market package ZIP",
        );
      }
      crc = crc32(chunk, crc);
      onChunk(chunk);
    }
  } catch (error) {
    if (error instanceof MarketPackageError) throw error;
    throw new MarketPackageError("Cannot read market package ZIP", { cause: error });
  } finally {
    source.unpipe(inflater);
    if (!source.destroyed) source.destroy();
    if (!inflater.destroyed) inflater.destroy();
  }
  if (actualBytes !== expectedSize || (crc >>> 0) !== (entry.header.crc >>> 0)) {
    throw new MarketPackageError("Cannot read market package ZIP");
  }
  return actualBytes;
}

export function readMarketArchiveWithModes(bytes: Buffer, limits?: MarketZipLimits): {
  files: Map<string, Uint8Array>;
  executablePaths: Set<string>;
} {
  const { fileEntries, executablePaths, maxExtractedBytes } = scanMarketZipEntries(bytes, limits);
  const files = new Map<string, Uint8Array>();
  let expandedBytes = 0;
  for (const { path, entry } of fileEntries) {
    const payload = decompressMarketZipEntry(entry, maxExtractedBytes - expandedBytes);
    expandedBytes += payload.byteLength;
    if (expandedBytes > maxExtractedBytes) {
      throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
    }
    files.set(path, payload);
  }
  return { files, executablePaths };
}

export function readMarketArchive(bytes: Buffer, limits?: MarketZipLimits): Map<string, Uint8Array> {
  return readMarketArchiveWithModes(bytes, limits).files;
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
    const buffer = Buffer.isBuffer(bytes)
      ? bytes
      : Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const entry = zip.addFile(path, buffer, "", mode ?? 0o644);
    const header = entry.header as AdmZip.EntryHeader & { timeval: number };
    header.timeval = DETERMINISTIC_ZIP_DOS_TIME;
    header.made = DETERMINISTIC_ZIP_MADE;
  }
  return zip.toBuffer();
}

function buildMarketPackageArchive(
  payload: ReadonlyMap<string, Uint8Array>,
  declaration: unknown,
  source: MarketSource,
  prefix = "",
  executablePaths?: ReadonlySet<string>,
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
  return createDeterministicZip(entries);
}

export function createMarketPackage(payload: ReadonlyMap<string, Uint8Array>, declaration: unknown, source: MarketSource,
  prefix = "", executablePaths?: ReadonlySet<string>,
): Buffer<ArrayBuffer> {
  const bytes = buildMarketPackageArchive(payload, declaration, source, prefix, executablePaths);
  readMarketPackage(bytes);
  return bytes;
}

/** Pack and stream-verify a market package in one pass without inflating large binaries back into memory. */
export async function createMarketPackageAsync(
  payload: ReadonlyMap<string, Uint8Array>,
  declaration: unknown,
  source: MarketSource,
  prefix = "",
  executablePaths?: ReadonlySet<string>,
): Promise<{ bytes: Buffer<ArrayBuffer>; package: MarketPackage }> {
  const bytes = buildMarketPackageArchive(payload, declaration, source, prefix, executablePaths);
  const pack = await readMarketPackageAsync(bytes);
  return { bytes, package: pack };
}

function isMarketBundlePaths(paths: readonly string[]): boolean {
  return paths.length > 0
    && paths.every(path => path.split("/").at(-1) !== MARKET_MANIFEST_NAME && /^[^/]+\.zip$/iu.test(path));
}

export function isMarketBundleArchive(archive: ReadonlyMap<string, Uint8Array>): boolean {
  return isMarketBundlePaths([...archive.keys()]);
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

function prepareScannedMarketPackage(
  fileEntries: readonly ScannedMarketZipEntry[],
  directoryPaths: readonly string[],
  maxExtractedBytes: number,
): {
  manifest: MarketManifest;
  manifestBytesLength: number;
  payloadEntries: Array<{ relativePath: string; pathBytes: Buffer; entry: AdmZip.IZipEntry }>;
  omitLargeBinaries: boolean;
} {
  const manifests = fileEntries.filter(({ path }) => path.split("/").at(-1) === MARKET_MANIFEST_NAME);
  if (manifests.length !== 1) throw new MarketPackageError(`Expected one ${MARKET_MANIFEST_NAME} in the ZIP`);
  const manifestItem = manifests[0]!;
  const manifestBytes = decompressMarketZipEntry(manifestItem.entry, maxExtractedBytes);
  const manifest = parseMarketManifest(readManifestJson(manifestBytes));
  const prefix = manifestItem.path.slice(0, manifestItem.path.lastIndexOf("/") + 1);
  if (prefix && (prefix.split("/").length !== 2 || manifest.kind === "component-package" || manifest.kind === "application")) {
    throw new MarketPackageError(`Unexpected location for ${MARKET_MANIFEST_NAME}: ${manifestItem.path}`);
  }
  const wrapperDir = prefix ? prefix.slice(0, -1) : null;
  for (const dirPath of directoryPaths) {
    if (wrapperDir && dirPath === wrapperDir) continue;
    if (!dirPath.startsWith(prefix)) {
      throw new MarketPackageError(`Directory is outside the package root: ${dirPath}`);
    }
  }

  const payloadEntries: Array<{ relativePath: string; pathBytes: Buffer; entry: AdmZip.IZipEntry }> = [];
  for (const item of fileEntries) {
    if (!item.path.startsWith(prefix)) throw new MarketPackageError(`File is outside the package root: ${item.path}`);
    if (item.path === manifestItem.path) continue;
    const relativePath = item.path.slice(prefix.length);
    payloadEntries.push({ relativePath, pathBytes: Buffer.from(relativePath, "utf8"), entry: item.entry });
  }
  if (!payloadEntries.length) {
    throw new MarketPackageError("Market package payload checksum does not match");
  }
  payloadEntries.sort((left, right) => Buffer.compare(left.pathBytes, right.pathBytes));
  return {
    manifest,
    manifestBytesLength: manifestBytes.byteLength,
    payloadEntries,
    // Execution engine adapters can bundle large multi-architecture binaries; keep only metadata/small
    // files in `files` while preserving `archiveBytes` for zero-copy forwarding to agent-runtime.
    omitLargeBinaries: manifest.kind === "execution-engine-adapter",
  };
}

function readMarketPackageFromScanned(
  bytes: Buffer,
  fileEntries: readonly ScannedMarketZipEntry[],
  directoryPaths: readonly string[],
  maxExtractedBytes: number,
): MarketPackage {
  const { manifest, manifestBytesLength, payloadEntries, omitLargeBinaries } =
    prepareScannedMarketPackage(fileEntries, directoryPaths, maxExtractedBytes);
  let expandedBytes = manifestBytesLength;
  const hash = createHash("sha256");
  const length = Buffer.alloc(8);
  const files = new Map<string, Uint8Array>();
  const fileSizes = new Map<string, number>();
  for (const { relativePath, pathBytes, entry } of payloadEntries) {
    const payload = decompressMarketZipEntry(entry, maxExtractedBytes - expandedBytes);
    expandedBytes += payload.byteLength;
    if (expandedBytes > maxExtractedBytes) {
      throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
    }
    length.writeBigUInt64BE(BigInt(pathBytes.byteLength));
    hash.update(length).update(pathBytes);
    length.writeBigUInt64BE(BigInt(payload.byteLength));
    hash.update(length).update(payload);
    fileSizes.set(relativePath, payload.byteLength);
    files.set(
      relativePath,
      omitLargeBinaries && payload.byteLength > MARKET_RETAINED_BINARY_BYTE_LIMIT
        ? EMPTY_FILE_PLACEHOLDER
        : payload,
    );
  }
  if (`sha256:${hash.digest("hex")}` !== manifest.checksum) {
    throw new MarketPackageError("Market package payload checksum does not match");
  }
  return { manifest, files, fileSizes, archiveBytes: bytes };
}

async function readMarketPackageFromScannedAsync(
  bytes: Buffer,
  fileEntries: readonly ScannedMarketZipEntry[],
  directoryPaths: readonly string[],
  maxExtractedBytes: number,
): Promise<MarketPackage> {
  const { manifest, manifestBytesLength, payloadEntries, omitLargeBinaries } =
    prepareScannedMarketPackage(fileEntries, directoryPaths, maxExtractedBytes);
  let expandedBytes = manifestBytesLength;
  const hash = createHash("sha256");
  const length = Buffer.alloc(8);
  const files = new Map<string, Uint8Array>();
  const fileSizes = new Map<string, number>();
  for (const { relativePath, pathBytes, entry } of payloadEntries) {
    if (omitLargeBinaries && entry.header.size > MARKET_RETAINED_BINARY_BYTE_LIMIT) {
      length.writeBigUInt64BE(BigInt(pathBytes.byteLength));
      hash.update(length).update(pathBytes);
      length.writeBigUInt64BE(BigInt(entry.header.size));
      hash.update(length);
      const actualBytes = await streamMarketZipEntry(entry, maxExtractedBytes - expandedBytes, chunk => {
        hash.update(chunk);
      });
      expandedBytes += actualBytes;
      if (expandedBytes > maxExtractedBytes) {
        throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
      }
      fileSizes.set(relativePath, actualBytes);
      files.set(relativePath, EMPTY_FILE_PLACEHOLDER);
      continue;
    }

    const payload = decompressMarketZipEntry(entry, maxExtractedBytes - expandedBytes);
    expandedBytes += payload.byteLength;
    if (expandedBytes > maxExtractedBytes) {
      throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
    }
    length.writeBigUInt64BE(BigInt(pathBytes.byteLength));
    hash.update(length).update(pathBytes);
    length.writeBigUInt64BE(BigInt(payload.byteLength));
    hash.update(length).update(payload);
    fileSizes.set(relativePath, payload.byteLength);
    files.set(
      relativePath,
      omitLargeBinaries && payload.byteLength > MARKET_RETAINED_BINARY_BYTE_LIMIT
        ? EMPTY_FILE_PLACEHOLDER
        : payload,
    );
  }
  if (`sha256:${hash.digest("hex")}` !== manifest.checksum) {
    throw new MarketPackageError("Market package payload checksum does not match");
  }
  return { manifest, files, fileSizes, archiveBytes: bytes };
}

export function readMarketPackage(bytes: Buffer, limits?: MarketZipLimits): MarketPackage {
  const { fileEntries, directoryPaths, maxExtractedBytes } = scanMarketZipEntries(bytes, limits);
  return readMarketPackageFromScanned(bytes, fileEntries, directoryPaths, maxExtractedBytes);
}

/** Constant-memory streaming variant of `readMarketPackage` for async Workbench and CLI paths. */
export async function readMarketPackageAsync(bytes: Buffer, limits?: MarketZipLimits): Promise<MarketPackage> {
  const { fileEntries, directoryPaths, maxExtractedBytes } = scanMarketZipEntries(bytes, limits);
  return readMarketPackageFromScannedAsync(bytes, fileEntries, directoryPaths, maxExtractedBytes);
}

/**
 * Inspect an uploaded market ZIP by central-directory metadata first so single large packages
 * bypass full-archive decompression and flow directly through streaming `readMarketPackageAsync`.
 */
export function inspectMarketUploadArchive(bytes: Buffer, limits?: MarketZipLimits):
  | { kind: "bundle"; entryCount: number; readInnerPackages: () => Generator<Buffer> }
  | { kind: "package"; readPackage: () => Promise<MarketPackage> } {
  const { fileEntries, directoryPaths, maxExtractedBytes } = scanMarketZipEntries(bytes, limits);
  if (isMarketBundlePaths(fileEntries.map(item => item.path))) {
    const sorted = [...fileEntries].sort((left, right) => left.path.localeCompare(right.path));
    return {
      kind: "bundle",
      entryCount: sorted.length,
      *readInnerPackages() {
        let expandedBytes = 0;
        for (const { entry } of sorted) {
          const innerBytes = decompressMarketZipEntry(entry, maxExtractedBytes - expandedBytes);
          expandedBytes += innerBytes.byteLength;
          if (expandedBytes > maxExtractedBytes) {
            throw new MarketPackageError("Expanded market ZIP exceeds the size limit");
          }
          yield innerBytes;
        }
      },
    };
  }
  return {
    kind: "package",
    readPackage: () => readMarketPackageFromScannedAsync(bytes, fileEntries, directoryPaths, maxExtractedBytes),
  };
}
