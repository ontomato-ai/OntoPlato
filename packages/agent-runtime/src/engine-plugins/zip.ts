import { createHash } from "node:crypto";
import { createWriteStream, type WriteStream } from "node:fs";
import { chmod, mkdir, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { crc32 } from "node:zlib";
import yauzl, { type Entry as YauzlEntry, type ZipFile } from "yauzl";
import { z } from "zod";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import {
  ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES,
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  ENGINE_PLUGIN_MAX_EXTRACTED_BYTES,
  ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  enginePluginChecksumSchema,
  executionEngineAdapterDeclarationSchema,
  type ExecutionEngineAdapterDeclaration,
} from "@ontomato/contracts/execution-engine-plugins";
import {
  MARKET_MANIFEST_NAME,
  marketIdSchema,
  marketSemverRangeSchema,
  marketSemverSchema,
  marketSourceLevelSchema,
} from "@ontomato/contracts/market";
import { RuntimeError } from "../errors";

const UNIX_FILE_TYPE_MASK = 0o170000;
const UNIX_SYMLINK_TYPE = 0o120000;
const UNIX_DIR_TYPE = 0o040000;

const trimmedText = z.string().min(1).refine((value) => value.trim() === value && value.length > 0);

export const enginePluginManifestSchema = z
  .object({
    id: marketIdSchema,
    kind: z.literal("execution-engine-adapter"),
    version: marketSemverSchema,
    platformRange: marketSemverRangeSchema,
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

interface ScannedEntry {
  readonly entry: YauzlEntry;
  readonly archivePath: string;
  readonly relativePath: string;
  readonly isDirectory: boolean;
  readonly executable: boolean;
}

function invalidPackage(message: string): never {
  throw new RuntimeError(400, "INVALID_ENGINE_PLUGIN_PACKAGE", message);
}

function tooLargePackage(message: string): never {
  throw new RuntimeError(413, "ENGINE_PLUGIN_TOO_LARGE", message);
}

function isAppleDoublePath(archivePath: string): boolean {
  return archivePath.split("/").some((segment) => segment === "__MACOSX" || segment.startsWith("._"));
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

async function scanArchiveEntries(
  zipfile: ZipFile,
  maxExtractedBytes: number,
): Promise<{
  manifestEntry: ScannedEntry;
  declarationEntry: ScannedEntry;
  payloadFiles: ScannedEntry[];
  directories: ScannedEntry[];
}> {
  const rawEntries: Omit<ScannedEntry, "relativePath">[] = [];
  const seenPaths = new Set<string>();
  const filePaths = new Set<string>();
  let declaredExpandedBytes = 0;

  try {
    for await (const entry of zipfile.eachEntry()) {
      if (entry.isEncrypted()) invalidPackage("Encrypted ZIP entries are not supported");
      if (!entry.canDecodeFileData()) {
        invalidPackage(`Unsupported ZIP compression method: ${entry.compressionMethod}`);
      }
      const unixMode = (entry.externalFileAttributes >>> 16) & 0o177777;
      if ((unixMode & UNIX_FILE_TYPE_MASK) === UNIX_SYMLINK_TYPE) {
        invalidPackage(`Symbolic link entry is not allowed in package: ${entry.fileName}`);
      }
      const isDirectory = entry.fileName.endsWith("/") || (unixMode & UNIX_FILE_TYPE_MASK) === UNIX_DIR_TYPE;
      const archivePath = isDirectory ? entry.fileName.replace(/\/+$/u, "") : entry.fileName;
      if (!runtimeRelativePathSchema.safeParse(archivePath).success || isAppleDoublePath(archivePath)) {
        invalidPackage(`Invalid ZIP entry path: ${entry.fileName}`);
      }
      if (seenPaths.has(archivePath)) invalidPackage(`Duplicate ZIP entry: ${archivePath}`);
      seenPaths.add(archivePath);

      if (!isDirectory) {
        filePaths.add(archivePath);
        declaredExpandedBytes += entry.uncompressedSize;
        if (declaredExpandedBytes > maxExtractedBytes) {
          tooLargePackage("Expanded engine plugin ZIP exceeds the maximum extracted size");
        }
      }

      rawEntries.push({
        entry,
        archivePath,
        isDirectory,
        executable: (unixMode & 0o111) !== 0,
      });
    }
  } catch (error) {
    if (error instanceof RuntimeError) throw error;
    invalidPackage(`Cannot read engine plugin ZIP: ${error instanceof Error ? error.message : String(error)}`);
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
    (item) => !item.isDirectory && item.archivePath.split("/").at(-1) === MARKET_MANIFEST_NAME,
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

  const entries: ScannedEntry[] = [];
  for (const item of rawEntries) {
    if (wrapperDir && item.isDirectory && item.archivePath === wrapperDir) continue;
    if (!item.archivePath.startsWith(prefix)) {
      invalidPackage(`ZIP entry is outside the package root: ${item.archivePath}`);
    }
    entries.push({ ...item, relativePath: item.archivePath.slice(prefix.length) });
  }

  const manifestEntry = entries.find((item) => !item.isDirectory && item.relativePath === MARKET_MANIFEST_NAME)!;
  const declarationEntry = entries.find(
    (item) => !item.isDirectory && item.relativePath === ENGINE_PLUGIN_DECLARATION_PATH,
  );
  if (!declarationEntry) invalidPackage(`Missing required ${ENGINE_PLUGIN_DECLARATION_PATH}`);
  if (!entries.some((item) => !item.isDirectory && item.relativePath === ENGINE_PLUGIN_ENTRY_PATH)) {
    invalidPackage(`Missing required ${ENGINE_PLUGIN_ENTRY_PATH}`);
  }

  const payloadFiles = entries
    .filter((item) => !item.isDirectory && item.relativePath !== MARKET_MANIFEST_NAME)
    .sort((a, b) => Buffer.compare(Buffer.from(a.relativePath, "utf8"), Buffer.from(b.relativePath, "utf8")));
  const directories = entries.filter((item) => item.isDirectory && item.relativePath.length > 0);
  return { manifestEntry, declarationEntry, payloadFiles, directories };
}

async function streamEntry(
  zipfile: ZipFile,
  scanned: ScannedEntry,
  onChunk: (chunk: Buffer) => Promise<void> | void,
): Promise<void> {
  const { entry } = scanned;
  let stream;
  try {
    stream = await zipfile.openReadStreamPromise(entry);
  } catch (error) {
    invalidPackage(`Failed to open ZIP entry ${scanned.archivePath}: ${error instanceof Error ? error.message : String(error)}`);
  }

  let crc = 0;
  let actualBytes = 0;
  try {
    for await (const part of stream) {
      const chunk = Buffer.isBuffer(part) ? part : Buffer.from(part as Uint8Array);
      actualBytes += chunk.byteLength;
      if (actualBytes > entry.uncompressedSize) {
        invalidPackage(`ZIP entry expanded past declared size: ${scanned.archivePath}`);
      }
      crc = crc32(chunk, crc);
      await onChunk(chunk);
    }
  } catch (error) {
    stream.destroy();
    if (error instanceof RuntimeError) throw error;
    invalidPackage(`Failed to decompress ZIP entry ${scanned.archivePath}`);
  }

  if (actualBytes !== entry.uncompressedSize) {
    invalidPackage(`ZIP entry size mismatch for ${scanned.archivePath}`);
  }
  if ((crc >>> 0) !== (entry.crc32 >>> 0)) {
    invalidPackage(`ZIP CRC32 mismatch for ${scanned.archivePath}`);
  }
}

async function readEntryBuffer(zipfile: ZipFile, scanned: ScannedEntry, maxBytes?: number): Promise<Buffer> {
  if (maxBytes !== undefined && scanned.entry.uncompressedSize > maxBytes) {
    invalidPackage(`Metadata entry exceeds ${maxBytes}-byte limit: ${scanned.relativePath}`);
  }
  const chunks: Buffer[] = [];
  await streamEntry(zipfile, scanned, (chunk) => {
    chunks.push(chunk);
  });
  return Buffer.concat(chunks);
}

async function processEnginePluginZip(
  zipPath: string,
  extractDir?: string,
  maxPackageBytes = ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  maxExtractedBytes = ENGINE_PLUGIN_MAX_EXTRACTED_BYTES,
): Promise<VerifiedEnginePluginPackage> {
  const fileStat = await stat(zipPath);
  if (!fileStat.isFile()) invalidPackage("Engine plugin package must be a regular ZIP file");
  if (fileStat.size > maxPackageBytes) tooLargePackage("Engine plugin ZIP exceeds the maximum package size");

  let zipfile: ZipFile;
  try {
    zipfile = await yauzl.openPromise(zipPath, {
      autoClose: false,
      lazyEntries: true,
      decodeStrings: true,
      validateEntrySizes: true,
      strictFileNames: true,
    });
  } catch (error) {
    invalidPackage(`Not a valid ZIP archive: ${error instanceof Error ? error.message : String(error)}`);
  }

  try {
    const { manifestEntry, declarationEntry, payloadFiles, directories } = await scanArchiveEntries(
      zipfile,
      maxExtractedBytes,
    );

    const manifestBytes = await readEntryBuffer(zipfile, manifestEntry, maxExtractedBytes);
    const manifestParsed = enginePluginManifestSchema.safeParse(parseUtf8Json(manifestBytes, MARKET_MANIFEST_NAME));
    if (!manifestParsed.success) {
      const detail = manifestParsed.error.issues
        .map((issue) => `${issue.path.join(".") || MARKET_MANIFEST_NAME}: ${issue.message}`)
        .join("; ");
      invalidPackage(`Invalid ${MARKET_MANIFEST_NAME}: ${detail}`);
    }
    const manifest = manifestParsed.data;

    const declarationBytes = await readEntryBuffer(zipfile, declarationEntry, ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES);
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
    if (totalExpandedBytes > maxExtractedBytes) {
      tooLargePackage("Expanded engine plugin ZIP exceeds the maximum extracted size");
    }

    for (const item of payloadFiles) {
      const pathBytes = Buffer.from(item.relativePath, "utf8");
      lengthPrefix.writeBigUInt64BE(BigInt(pathBytes.byteLength));
      payloadHash.update(lengthPrefix).update(pathBytes);
      lengthPrefix.writeBigUInt64BE(BigInt(item.entry.uncompressedSize));
      payloadHash.update(lengthPrefix);

      if (!extractDir) {
        await streamEntry(zipfile, item, (chunk) => {
          totalExpandedBytes += chunk.byteLength;
          if (totalExpandedBytes > maxExtractedBytes) {
            tooLargePackage("Expanded engine plugin ZIP exceeds the maximum extracted size");
          }
          payloadHash.update(chunk);
        });
        continue;
      }

      const destination = path.join(extractDir, item.relativePath);
      await mkdir(path.dirname(destination), { recursive: true, mode: 0o755 });
      const mode = item.executable ? 0o755 : 0o644;
      const writer = createWriteStream(destination, { flags: "wx", mode });
      let writeError: Error | null = null;
      writer.on("error", (error) => {
        writeError = error;
      });
      try {
        await streamEntry(zipfile, item, async (chunk) => {
          if (writeError) throw writeError;
          totalExpandedBytes += chunk.byteLength;
          if (totalExpandedBytes > maxExtractedBytes) {
            tooLargePackage("Expanded engine plugin ZIP exceeds the maximum extracted size");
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
      const canonicalManifest: EnginePluginManifest = {
        ...manifest,
        checksum: computedChecksum,
        sourceLevel: manifest.sourceLevel,
      };
      await writeFile(manifestDest, `${JSON.stringify(canonicalManifest, null, 2)}\n`, {
        flag: "wx",
        mode: 0o644,
      });
      await chmod(manifestDest, 0o644);
    }

    return { manifest, declaration, totalExpandedBytes };
  } finally {
    zipfile.close();
  }
}

/** Stream-verify an external execution engine plugin ZIP without extracting or executing any code. */
export async function inspectEnginePluginZip(
  zipPath: string,
  maxPackageBytes = ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  maxExtractedBytes = ENGINE_PLUGIN_MAX_EXTRACTED_BYTES,
): Promise<VerifiedEnginePluginPackage> {
  return processEnginePluginZip(zipPath, undefined, maxPackageBytes, maxExtractedBytes);
}

/** Stream-verify and extract an external execution engine plugin ZIP into `extractDir`, preserving `+x` bits. */
export async function extractEnginePluginZip(
  zipPath: string,
  extractDir: string,
  maxPackageBytes = ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  maxExtractedBytes = ENGINE_PLUGIN_MAX_EXTRACTED_BYTES,
): Promise<VerifiedEnginePluginPackage> {
  return processEnginePluginZip(zipPath, extractDir, maxPackageBytes, maxExtractedBytes);
}
