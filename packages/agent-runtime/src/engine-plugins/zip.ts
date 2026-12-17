import { createHash } from "node:crypto";
import { createReadStream, createWriteStream, type WriteStream } from "node:fs";
import { chmod, mkdir, open, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { crc32, createInflateRaw } from "node:zlib";
import { z } from "zod";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import {
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  enginePluginChecksumSchema,
  executionEngineAdapterDeclarationSchema,
  type ExecutionEngineAdapterDeclaration,
} from "@ontomato/contracts/execution-engine-plugins";
import {
  MARKET_MANIFEST_NAME,
  marketIdSchema,
  marketSourceLevelSchema,
} from "@ontomato/contracts/market";
import { RuntimeError } from "../errors";

const EOCD_SIGNATURE = 0x06054b50;
const CENTRAL_DIR_SIGNATURE = 0x02014b50;
const LOCAL_HEADER_SIGNATURE = 0x04034b50;
const MAX_JSON_ENTRY_BYTES = 1024 * 1024;
const UNIX_FILE_TYPE_MASK = 0o170000;
const UNIX_SYMLINK_TYPE = 0o120000;
const UNIX_DIR_TYPE = 0o040000;

const CANONICAL_SEMVER_RE =
  /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$/u;
const PART_NUM = "(?:0|[1-9]\\d*)";
const WILDCARD = "(?:x|X|\\*)";
const PRERELEASE = "(?:-(?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\\.(?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*))*)";
const BUILD = "(?:\\+[0-9a-zA-Z-]+(?:\\.[0-9a-zA-Z-]+)*)";
const PARTIAL_VERSION_RE = new RegExp(
  `^v?(?:${WILDCARD}|${PART_NUM}(?:\\.(?:${WILDCARD}|${PART_NUM}(?:\\.(?:${WILDCARD}|${PART_NUM}${PRERELEASE}?${BUILD}?))?))?)$`,
  "u",
);
const COMPARATOR_OP_RE = /^(<=|>=|<|>|=|\^|~>|~)?(.+)$/u;

export function isCanonicalSemver(value: string): boolean {
  return CANONICAL_SEMVER_RE.test(value);
}

export function isValidSemverRange(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed || trimmed !== value) return false;
  const clauses = trimmed.split("||");
  for (const rawClause of clauses) {
    const clause = rawClause.trim();
    if (!clause) return false;
    const hyphenParts = clause.split(/\s+-\s+/u);
    if (hyphenParts.length > 2) return false;
    if (hyphenParts.length === 2) {
      if (!PARTIAL_VERSION_RE.test(hyphenParts[0]!.trim()) || !PARTIAL_VERSION_RE.test(hyphenParts[1]!.trim())) {
        return false;
      }
      continue;
    }
    const normalized = clause.replace(/(<=|>=|<|>|=|\^|~>|~)\s+/gu, "$1");
    for (const token of normalized.split(/\s+/u)) {
      const match = COMPARATOR_OP_RE.exec(token);
      if (!match || !PARTIAL_VERSION_RE.test(match[2]!)) return false;
    }
  }
  return true;
}

const trimmedText = z.string().min(1).refine((value) => value.trim() === value && value.length > 0);

export const enginePluginManifestSchema = z
  .object({
    id: marketIdSchema,
    kind: z.literal("execution-engine-adapter"),
    version: trimmedText.refine(isCanonicalSemver, "Expected a canonical SemVer version"),
    platformRange: trimmedText.refine(isValidSemverRange, "Expected a valid SemVer range"),
    title: trimmedText,
    description: trimmedText,
    provides: z.array(trimmedText),
    inputs: z.array(z.unknown()),
    maintainer: z.object({ name: trimmedText, contact: trimmedText }).strict(),
    checksum: enginePluginChecksumSchema,
    sourceLevel: marketSourceLevelSchema,
  })
  .strict()
  .superRefine((manifest, context) => {
    if (manifest.id.split(":")[1] !== manifest.kind) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["kind"],
        message: "Manifest kind must match the market identifier",
      });
    }
    if (manifest.inputs.length !== 0) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["inputs"],
        message: "Execution engine adapter packages must not declare inputs",
      });
    }
  });

export type EnginePluginManifest = z.infer<typeof enginePluginManifestSchema>;

export interface VerifiedEnginePluginPackage {
  readonly manifest: EnginePluginManifest;
  readonly declaration: ExecutionEngineAdapterDeclaration;
  readonly totalExpandedBytes: number;
}

interface ZipEntry {
  readonly archivePath: string;
  readonly relativePath: string;
  readonly isDirectory: boolean;
  readonly executable: boolean;
  readonly method: number;
  readonly expectedCrc: number;
  readonly compressedSize: number;
  readonly uncompressedSize: number;
  readonly localHeaderOffset: number;
}

function invalidPackage(message: string): never {
  throw new RuntimeError(400, "INVALID_ENGINE_PLUGIN_PACKAGE", message);
}

function tooLargePackage(message: string): never {
  throw new RuntimeError(413, "ENGINE_PLUGIN_TOO_LARGE", message);
}

function parseUtf8Json(bytes: Buffer, label: string): unknown {
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    invalidPackage(`Invalid UTF-8 JSON in ${label}`);
  }
}

async function writeChunk(writer: WriteStream, chunk: Buffer): Promise<void> {
  if (writer.write(chunk)) return;
  await new Promise<void>((resolve, reject) => {
    const onDrain = () => {
      writer.off("error", onError);
      resolve();
    };
    const onError = (error: Error) => {
      writer.off("drain", onDrain);
      reject(error);
    };
    writer.once("drain", onDrain);
    writer.once("error", onError);
  });
}

async function closeWriter(writer: WriteStream): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const onFinish = () => {
      writer.off("error", onError);
      resolve();
    };
    const onError = (error: Error) => {
      writer.off("finish", onFinish);
      reject(error);
    };
    writer.once("finish", onFinish);
    writer.once("error", onError);
    writer.end();
  });
}

async function readCentralDirectory(
  zipPath: string,
  maxBytes: number,
): Promise<{
  fileSize: number;
  manifestEntry: ZipEntry;
  declarationEntry: ZipEntry;
  payloadFiles: ZipEntry[];
  directories: ZipEntry[];
}> {
  const fileStat = await stat(zipPath);
  if (!fileStat.isFile()) invalidPackage("Engine plugin package must be a regular ZIP file");
  if (fileStat.size > maxBytes) tooLargePackage("Engine plugin ZIP exceeds the maximum package size");
  if (fileStat.size < 22) invalidPackage("Engine plugin ZIP archive is truncated");

  const handle = await open(zipPath, "r");
  try {
    const tailLength = Math.min(fileStat.size, 65557);
    const tail = Buffer.allocUnsafe(tailLength);
    await handle.read(tail, 0, tailLength, fileStat.size - tailLength);

    let eocdOffset = -1;
    for (let pos = tailLength - 22; pos >= 0; pos--) {
      if (tail.readUInt32LE(pos) === EOCD_SIGNATURE && pos + 22 + tail.readUInt16LE(pos + 20) === tailLength) {
        eocdOffset = pos;
        break;
      }
    }
    if (eocdOffset < 0) invalidPackage("Not a valid ZIP archive (missing end of central directory)");

    const diskNumber = tail.readUInt16LE(eocdOffset + 4);
    const cdDisk = tail.readUInt16LE(eocdOffset + 6);
    const entriesOnDisk = tail.readUInt16LE(eocdOffset + 8);
    const totalEntries = tail.readUInt16LE(eocdOffset + 10);
    const cdSize = tail.readUInt32LE(eocdOffset + 12);
    const cdOffset = tail.readUInt32LE(eocdOffset + 16);

    if (
      diskNumber !== 0 ||
      cdDisk !== 0 ||
      entriesOnDisk !== totalEntries ||
      totalEntries === 0xffff ||
      cdSize === 0xffffffff ||
      cdOffset === 0xffffffff
    ) {
      invalidPackage("Unsupported multi-disk or ZIP64 archive format");
    }
    if (cdOffset + cdSize > fileStat.size) {
      invalidPackage("ZIP central directory extends past end of file");
    }

    const cd = Buffer.allocUnsafe(cdSize);
    await handle.read(cd, 0, cdSize, cdOffset);

    const rawEntries: Omit<ZipEntry, "relativePath">[] = [];
    const seenPaths = new Set<string>();
    const filePaths = new Set<string>();
    let declaredExpandedBytes = 0;
    let cursor = 0;

    for (let i = 0; i < totalEntries; i++) {
      if (cursor + 46 > cd.length || cd.readUInt32LE(cursor) !== CENTRAL_DIR_SIGNATURE) {
        invalidPackage("Corrupt ZIP central directory entry");
      }
      const flags = cd.readUInt16LE(cursor + 8);
      const method = cd.readUInt16LE(cursor + 10);
      const expectedCrc = cd.readUInt32LE(cursor + 16);
      const compressedSize = cd.readUInt32LE(cursor + 20);
      const uncompressedSize = cd.readUInt32LE(cursor + 24);
      const nameLength = cd.readUInt16LE(cursor + 28);
      const extraLength = cd.readUInt16LE(cursor + 30);
      const commentLength = cd.readUInt16LE(cursor + 32);
      const externalAttrs = cd.readUInt32LE(cursor + 38);
      const localHeaderOffset = cd.readUInt32LE(cursor + 42);
      const entryEnd = cursor + 46 + nameLength + extraLength + commentLength;
      if (entryEnd > cd.length) invalidPackage("Truncated ZIP central directory entry");

      if ((flags & 0x0001) !== 0) invalidPackage("Encrypted ZIP entries are not supported");
      if (method !== 0 && method !== 8) invalidPackage(`Unsupported ZIP compression method: ${method}`);
      if (compressedSize === 0xffffffff || uncompressedSize === 0xffffffff || localHeaderOffset === 0xffffffff) {
        invalidPackage("ZIP64 entries are not supported");
      }

      const rawName = cd.subarray(cursor + 46, cursor + 46 + nameLength).toString("utf8");
      const unixMode = (externalAttrs >>> 16) & 0o177777;
      if ((unixMode & UNIX_FILE_TYPE_MASK) === UNIX_SYMLINK_TYPE) {
        invalidPackage(`Symbolic link entry is not allowed in package: ${rawName}`);
      }
      const isDirectory = rawName.endsWith("/") || (unixMode & UNIX_FILE_TYPE_MASK) === UNIX_DIR_TYPE;
      const archivePath = isDirectory ? rawName.replace(/\/+$/u, "") : rawName;
      if (!runtimeRelativePathSchema.safeParse(archivePath).success) {
        invalidPackage(`Invalid ZIP entry path: ${rawName}`);
      }
      if (seenPaths.has(archivePath)) invalidPackage(`Duplicate ZIP entry: ${archivePath}`);
      seenPaths.add(archivePath);

      if (!isDirectory) {
        filePaths.add(archivePath);
        declaredExpandedBytes += uncompressedSize;
        if (declaredExpandedBytes > maxBytes) {
          tooLargePackage("Expanded engine plugin ZIP exceeds the maximum package size");
        }
      }

      rawEntries.push({
        archivePath,
        isDirectory,
        executable: (unixMode & 0o111) !== 0,
        method,
        expectedCrc,
        compressedSize,
        uncompressedSize,
        localHeaderOffset,
      });
      cursor = entryEnd;
    }

    for (const entryPath of seenPaths) {
      let slash = entryPath.lastIndexOf("/");
      while (slash !== -1) {
        if (filePaths.has(entryPath.slice(0, slash))) {
          invalidPackage(`ZIP path is both a file and a directory: ${entryPath.slice(0, slash)}`);
        }
        slash = entryPath.lastIndexOf("/", slash - 1);
      }
    }

    const manifests = rawEntries.filter(
      (entry) => !entry.isDirectory && entry.archivePath.split("/").at(-1) === MARKET_MANIFEST_NAME,
    );
    if (manifests.length !== 1) {
      invalidPackage(`Expected exactly one top-level ${MARKET_MANIFEST_NAME} in the ZIP`);
    }
    const rawManifest = manifests[0]!;
    const prefix = rawManifest.archivePath.slice(0, rawManifest.archivePath.lastIndexOf("/") + 1);
    if (prefix && prefix.split("/").length !== 2) {
      invalidPackage(`Unexpected location for ${MARKET_MANIFEST_NAME}: ${rawManifest.archivePath}`);
    }
    const wrapperDir = prefix ? prefix.slice(0, -1) : null;

    const entries: ZipEntry[] = [];
    for (const entry of rawEntries) {
      if (wrapperDir && entry.isDirectory && entry.archivePath === wrapperDir) continue;
      if (!entry.archivePath.startsWith(prefix)) {
        invalidPackage(`ZIP entry is outside the package root: ${entry.archivePath}`);
      }
      entries.push({ ...entry, relativePath: entry.archivePath.slice(prefix.length) });
    }

    const manifestEntry = entries.find((entry) => !entry.isDirectory && entry.relativePath === MARKET_MANIFEST_NAME)!;
    const declarationEntry = entries.find(
      (entry) => !entry.isDirectory && entry.relativePath === ENGINE_PLUGIN_DECLARATION_PATH,
    );
    if (!declarationEntry) invalidPackage(`Missing required ${ENGINE_PLUGIN_DECLARATION_PATH}`);
    const hasEntrypoint = entries.some((entry) => !entry.isDirectory && entry.relativePath === ENGINE_PLUGIN_ENTRY_PATH);
    if (!hasEntrypoint) invalidPackage(`Missing required ${ENGINE_PLUGIN_ENTRY_PATH}`);

    const payloadFiles = entries
      .filter((entry) => !entry.isDirectory && entry.relativePath !== MARKET_MANIFEST_NAME)
      .sort((a, b) => Buffer.compare(Buffer.from(a.relativePath, "utf8"), Buffer.from(b.relativePath, "utf8")));
    const directories = entries.filter((entry) => entry.isDirectory && entry.relativePath.length > 0);

    return { fileSize: fileStat.size, manifestEntry, declarationEntry, payloadFiles, directories };
  } finally {
    await handle.close();
  }
}

async function resolveDataStart(zipPath: string, fileSize: number, entry: ZipEntry): Promise<number> {
  if (entry.localHeaderOffset + 30 > fileSize) {
    invalidPackage(`Truncated local header for ZIP entry: ${entry.archivePath}`);
  }
  const handle = await open(zipPath, "r");
  try {
    const header = Buffer.allocUnsafe(30);
    await handle.read(header, 0, 30, entry.localHeaderOffset);
    if (header.readUInt32LE(0) !== LOCAL_HEADER_SIGNATURE) {
      invalidPackage(`Invalid local header signature for ZIP entry: ${entry.archivePath}`);
    }
    const nameLength = header.readUInt16LE(26);
    const extraLength = header.readUInt16LE(28);
    const dataStart = entry.localHeaderOffset + 30 + nameLength + extraLength;
    if (dataStart + entry.compressedSize > fileSize) {
      invalidPackage(`ZIP entry data extends past end of file: ${entry.archivePath}`);
    }
    return dataStart;
  } finally {
    await handle.close();
  }
}

async function streamZipEntry(
  zipPath: string,
  fileSize: number,
  entry: ZipEntry,
  onChunk: (chunk: Buffer) => Promise<void> | void,
): Promise<void> {
  const dataStart = await resolveDataStart(zipPath, fileSize, entry);
  let crc = 0;
  let actualBytes = 0;

  if (entry.compressedSize === 0) {
    if (entry.method === 8) {
      invalidPackage(`Corrupt deflated ZIP entry: ${entry.archivePath}`);
    }
  } else {
    const rawStream = createReadStream(zipPath, {
      start: dataStart,
      end: dataStart + entry.compressedSize - 1,
    });
    const inflate = entry.method === 8 ? createInflateRaw() : null;
    if (inflate) {
      rawStream.on("error", (error) => inflate.destroy(error));
      rawStream.pipe(inflate);
    }
    const source = inflate ?? rawStream;
    try {
      for await (const part of source) {
        const chunk = Buffer.isBuffer(part) ? part : Buffer.from(part as Uint8Array);
        actualBytes += chunk.byteLength;
        if (actualBytes > entry.uncompressedSize) {
          invalidPackage(`ZIP entry expanded past declared size: ${entry.archivePath}`);
        }
        crc = crc32(chunk, crc);
        await onChunk(chunk);
      }
    } catch (error) {
      rawStream.destroy();
      source.destroy();
      if (error instanceof RuntimeError) throw error;
      invalidPackage(`Failed to decompress ZIP entry ${entry.archivePath}`);
    }
  }

  if (actualBytes !== entry.uncompressedSize) {
    invalidPackage(`ZIP entry size mismatch for ${entry.archivePath}`);
  }
  if ((crc >>> 0) !== (entry.expectedCrc >>> 0)) {
    invalidPackage(`ZIP CRC32 mismatch for ${entry.archivePath}`);
  }
}

async function readSmallEntryBuffer(zipPath: string, fileSize: number, entry: ZipEntry): Promise<Buffer> {
  if (entry.uncompressedSize > MAX_JSON_ENTRY_BYTES) {
    invalidPackage(`Metadata entry exceeds 1 MiB limit: ${entry.relativePath}`);
  }
  const chunks: Buffer[] = [];
  await streamZipEntry(zipPath, fileSize, entry, (chunk) => {
    chunks.push(chunk);
  });
  return Buffer.concat(chunks);
}

async function processEnginePluginZip(
  zipPath: string,
  extractDir?: string,
  maxBytes = ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
): Promise<VerifiedEnginePluginPackage> {
  const { fileSize, manifestEntry, declarationEntry, payloadFiles, directories } = await readCentralDirectory(
    zipPath,
    maxBytes,
  );

  const manifestBytes = await readSmallEntryBuffer(zipPath, fileSize, manifestEntry);
  const manifestParsed = enginePluginManifestSchema.safeParse(parseUtf8Json(manifestBytes, MARKET_MANIFEST_NAME));
  if (!manifestParsed.success) {
    const detail = manifestParsed.error.issues
      .map((issue) => `${issue.path.join(".") || MARKET_MANIFEST_NAME}: ${issue.message}`)
      .join("; ");
    invalidPackage(`Invalid ${MARKET_MANIFEST_NAME}: ${detail}`);
  }
  const manifest = manifestParsed.data;

  const declarationBytes = await readSmallEntryBuffer(zipPath, fileSize, declarationEntry);
  const declarationParsed = executionEngineAdapterDeclarationSchema.safeParse(
    parseUtf8Json(declarationBytes, ENGINE_PLUGIN_DECLARATION_PATH),
  );
  if (!declarationParsed.success) {
    const detail = declarationParsed.error.issues
      .map((issue) => `${issue.path.join(".") || ENGINE_PLUGIN_DECLARATION_PATH}: ${issue.message}`)
      .join("; ");
    invalidPackage(`Invalid ${ENGINE_PLUGIN_DECLARATION_PATH}: ${detail}`);
  }
  const declaration = declarationParsed.data;

  if (manifest.provides.length !== 1 || manifest.provides[0] !== declaration.engineId) {
    invalidPackage(
      `Manifest provides must be exactly [${JSON.stringify(declaration.engineId)}], matching ${ENGINE_PLUGIN_DECLARATION_PATH}`,
    );
  }
  if (payloadFiles.length === 0) {
    invalidPackage("Engine plugin package payload is empty");
  }

  if (extractDir) {
    await mkdir(extractDir, { recursive: true, mode: 0o755 });
    for (const dir of directories) {
      await mkdir(path.join(extractDir, dir.relativePath), { recursive: true, mode: 0o755 });
    }
  }

  const payloadHash = createHash("sha256");
  const lengthPrefix = Buffer.alloc(8);
  let totalExpandedBytes = manifestBytes.byteLength;
  if (totalExpandedBytes > maxBytes) {
    tooLargePackage("Expanded engine plugin ZIP exceeds the maximum package size");
  }

  for (const entry of payloadFiles) {
    const pathBytes = Buffer.from(entry.relativePath, "utf8");
    lengthPrefix.writeBigUInt64BE(BigInt(pathBytes.byteLength));
    payloadHash.update(lengthPrefix).update(pathBytes);
    lengthPrefix.writeBigUInt64BE(BigInt(entry.uncompressedSize));
    payloadHash.update(lengthPrefix);

    if (!extractDir) {
      await streamZipEntry(zipPath, fileSize, entry, (chunk) => {
        totalExpandedBytes += chunk.byteLength;
        if (totalExpandedBytes > maxBytes) {
          tooLargePackage("Expanded engine plugin ZIP exceeds the maximum package size");
        }
        payloadHash.update(chunk);
      });
      continue;
    }

    const destination = path.join(extractDir, entry.relativePath);
    await mkdir(path.dirname(destination), { recursive: true, mode: 0o755 });
    const mode = entry.executable ? 0o755 : 0o644;
    const writer = createWriteStream(destination, { flags: "wx", mode });
    let writeError: Error | null = null;
    writer.on("error", (error) => {
      writeError = error;
    });
    try {
      await streamZipEntry(zipPath, fileSize, entry, async (chunk) => {
        if (writeError) throw writeError;
        totalExpandedBytes += chunk.byteLength;
        if (totalExpandedBytes > maxBytes) {
          tooLargePackage("Expanded engine plugin ZIP exceeds the maximum package size");
        }
        payloadHash.update(chunk);
        await writeChunk(writer, chunk);
      });
      if (writeError) throw writeError;
      await closeWriter(writer);
      await chmod(destination, mode);
    } catch (error) {
      writer.destroy();
      throw error;
    }
  }

  const computedChecksum = `sha256:${payloadHash.digest("hex")}`;
  if (computedChecksum !== manifest.checksum) {
    invalidPackage("Engine plugin package payload checksum does not match manifest.checksum");
  }

  if (extractDir) {
    const manifestDest = path.join(extractDir, MARKET_MANIFEST_NAME);
    await writeFile(manifestDest, manifestBytes, { flag: "wx", mode: 0o644 });
    await chmod(manifestDest, 0o644);
  }

  return { manifest, declaration, totalExpandedBytes };
}

/** Stream-verify an external execution engine plugin ZIP without extracting or executing any code. */
export async function inspectEnginePluginZip(
  zipPath: string,
  maxBytes = ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
): Promise<VerifiedEnginePluginPackage> {
  return processEnginePluginZip(zipPath, undefined, maxBytes);
}

/** Stream-verify and extract an external execution engine plugin ZIP into `extractDir`, preserving `+x` bits. */
export async function extractEnginePluginZip(
  zipPath: string,
  extractDir: string,
  maxBytes = ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
): Promise<VerifiedEnginePluginPackage> {
  return processEnginePluginZip(zipPath, extractDir, maxBytes);
}
