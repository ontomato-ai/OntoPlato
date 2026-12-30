import { createHash, randomUUID } from "node:crypto";
import { openAsBlob } from "node:fs";
import { copyFile, mkdir, readdir, readFile, rename, rm, stat, unlink, writeFile } from "node:fs/promises";
import path from "node:path";
import { isDeepStrictEqual } from "node:util";
import type { PanelOperationRef } from "@ontomato/contracts/panel-agent";
import {
  PANEL_UPLOAD_TTL_MINUTES, panelUploadAccepted, panelUploadExtensions, panelUploadFileSchema,
  type PanelFileInput, type PanelUploadDeclaration, type PanelUploadFile, type PanelUploadReceipt,
} from "@ontomato/contracts/panel-upload";
import { runtimeDataDir } from "../../content/layout";
import { getPostgresPool, qualifiedTable as t } from "../../infrastructure/postgres";
import { transaction } from "../../infrastructure/postgres-transaction";
import { createLogger } from "../../logging/logger";
import { HttpError } from "../../utils/errors";
import { tForLocale } from "../../i18n";
import type { AssistantOwner } from "../assistant/store";

const logger = createLogger("panel-upload-store");

/** A staged file as its owner receives it: backed by local disk, with optional in-memory bytes for tests. */
export type PanelUploadedFile = PanelUploadFile & {
  readonly path?: string;
  readonly bytes?: Buffer;
};

/** Input accepted by staging: either an already-streamed temp file on disk or an in-memory Buffer. */
export type StagedUploadSource =
  | { readonly name: string; readonly tempPath: string; readonly size: number }
  | { readonly name: string; readonly bytes: Buffer };

const db = () => getPostgresPool();
const table = () => t("panel_operation_uploads");
const CLEANUP_INTERVAL_MS = 5 * 60 * 1000;
const TMP_STALE_MS = PANEL_UPLOAD_TTL_MINUTES * 60 * 1000;

function uploadsRootDir(): string {
  return runtimeDataDir("panel-uploads");
}

export function panelUploadsTempDir(): string {
  return path.join(uploadsRootDir(), ".tmp");
}

function domainSegment(domainId: string): string {
  return createHash("sha256").update(domainId).digest("hex").slice(0, 32);
}

function domainUploadDir(domainId: string): string {
  return path.join(uploadsRootDir(), domainSegment(domainId));
}

export function stagedUploadPath(domainId: string, uploadId: string): string {
  return path.join(domainUploadDir(domainId), uploadId);
}

/** Shared disk cleanup primitive used by delete, overwrite, expiry, failure, and domain deletion. */
async function removeStagedFiles(entries: readonly { readonly domainId: string; readonly id: string }[]): Promise<void> {
  await Promise.all(
    entries.map(({ domainId, id }) => unlink(stagedUploadPath(domainId, id)).catch((error: NodeJS.ErrnoException) => {
      if (error.code !== "ENOENT") logger.warn(`Failed to remove staged upload file ${id}: ${error.message}`);
    })),
  );
}

async function moveIntoPlace(tempPath: string, destination: string): Promise<void> {
  try {
    await rename(tempPath, destination);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "EXDEV") throw error;
    await copyFile(tempPath, destination);
    await unlink(tempPath).catch(() => undefined);
  }
}

function sourceSize(source: StagedUploadSource): number {
  return "tempPath" in source ? source.size : source.bytes.length;
}

/** Reads the full bytes of a staged file (used by small-file owners such as skills, app assets, sessions, and market). */
export async function readPanelUploadedBytes(file: PanelUploadedFile, locale?: string): Promise<Buffer> {
  if (file.bytes) return file.bytes;
  if (!file.path) throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
  try {
    return await readFile(file.path);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") {
      throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
    }
    throw error;
  }
}

/** Creates a file-backed streaming Blob when staged on disk, avoiding loading large payloads into Node heap. */
export async function panelUploadedBlob(file: PanelUploadedFile, locale?: string): Promise<Blob> {
  if (file.path) {
    try {
      await stat(file.path);
      return await openAsBlob(file.path, { type: file.mime });
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") {
        throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
      }
      throw error;
    }
  }
  if (file.bytes) return new Blob([new Uint8Array(file.bytes)], { type: file.mime });
  throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
}

/** The operation (and upload input slot) a file was staged for, without the optional fields a request may leave out. */
function operationKey({ applicationId, useId, root, operationId, memberPath }: PanelOperationRef, input?: string, group?: string) {
  return {
    applicationId, useId,
    ...(group ? { group, placement: operationId.slice(0, operationId.lastIndexOf(".")) } : { operationId }),
    ...(root && { root }),
    ...(memberPath && { memberPath }),
    ...(input && { input }),
  };
}

function parseExactSize(raw: unknown, locale?: string): number {
  const size = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isSafeInteger(size) || size <= 0) {
    throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
  }
  return size;
}

async function readStaged(
  owner: AssistantOwner, operation: PanelOperationRef, uploadId: string, loadFile: boolean, locale?: string, input?: string, group?: string,
): Promise<{ operation: unknown; name: string; mime: string; size: number; path?: string }> {
  const row = (await db().query(
    `SELECT operation,name,mime,size FROM ${table()} WHERE domain_id=$1 AND owner_id=$2 AND id=$3 AND expires_at > now()`,
    [owner.domainId, owner.userId, uploadId],
  )).rows[0];
  if (!row || !isDeepStrictEqual(row.operation, operationKey(operation, input, group)))
    throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
  const size = parseExactSize(row.size, locale);
  if (!loadFile) return { operation: row.operation, name: row.name, mime: row.mime, size };
  const filePath = stagedUploadPath(owner.domainId, uploadId);
  try {
    const info = await stat(filePath);
    if (!info.isFile() || info.size !== size) {
      throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
    }
  } catch (error) {
    if (error instanceof HttpError) throw error;
    throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
  }
  return { operation: row.operation, name: row.name, mime: row.mime, size, path: filePath };
}

/** Files a person staged for one operation or its declared group, within the same placement and input slot. */
export const panelUploadStore = {
  async stage(
    owner: AssistantOwner,
    operation: PanelOperationRef,
    file: PanelUploadFile & StagedUploadSource,
    input?: string,
  ): Promise<PanelUploadReceipt> {
    const [receipt] = await this.stageMany(owner, operation, [file], input);
    return receipt!;
  },
  async stageMany(
    owner: AssistantOwner,
    operation: PanelOperationRef,
    files: readonly (PanelUploadFile & StagedUploadSource)[],
    input?: string,
    group?: string,
  ): Promise<PanelUploadReceipt[]> {
    const key = operationKey(operation, input, group);
    const dir = domainUploadDir(owner.domainId);
    await mkdir(dir, { recursive: true, mode: 0o700 });
    const stagedEntries = files.map(file => {
      const uploadId = randomUUID();
      return {
        uploadId,
        file,
        destination: stagedUploadPath(owner.domainId, uploadId),
      };
    });
    const written: { domainId: string; id: string }[] = [];
    try {
      for (const entry of stagedEntries) {
        if ("tempPath" in entry.file) {
          await moveIntoPlace(entry.file.tempPath, entry.destination);
        } else {
          await writeFile(entry.destination, entry.file.bytes, { mode: 0o600 });
        }
        written.push({ domainId: owner.domainId, id: entry.uploadId });
      }
      const { receipts, removed } = await transaction(async client => {
        const deleted = await client.query<{ domain_id: string; id: string }>(
          `DELETE FROM ${table()}
           WHERE expires_at <= now() OR (domain_id=$1 AND owner_id=$2 AND operation=$3::jsonb)
           RETURNING domain_id, id`,
          [owner.domainId, owner.userId, key],
        );
        const nextReceipts: PanelUploadReceipt[] = [];
        for (const { uploadId, file: { name, mime, size } } of stagedEntries) {
          await client.query(
            `INSERT INTO ${table()} (domain_id,id,owner_id,operation,name,mime,size,bytes,expires_at)
             VALUES($1,$2,$3,$4,$5,$6,$7,NULL,now() + make_interval(mins => $8))`,
            [owner.domainId, uploadId, owner.userId, key, name, mime, size, PANEL_UPLOAD_TTL_MINUTES],
          );
          nextReceipts.push({ uploadId, name, size, mime });
        }
        return {
          receipts: nextReceipts,
          removed: deleted.rows.map(row => ({ domainId: row.domain_id, id: row.id })),
        };
      });
      if (removed.length > 0) await removeStagedFiles(removed);
      return receipts;
    } catch (error) {
      await removeStagedFiles(written);
      throw error;
    }
  },
  /** Checks the reference when a confirmation does not need the file itself, returning stored metadata. */
  async check(
    owner: AssistantOwner,
    operation: PanelOperationRef,
    uploadId: string,
    locale?: string,
    input?: string,
    group?: string,
  ): Promise<PanelUploadFile | undefined> {
    const row = await readStaged(owner, operation, uploadId, false, locale, input, group);
    return { name: row.name, mime: row.mime, size: row.size };
  },
  /** The staged file, or a refusal the reader can act on when it expired or was staged for something else. */
  async read(
    owner: AssistantOwner,
    operation: PanelOperationRef,
    uploadId: string,
    locale?: string,
    input?: string,
    group?: string,
  ): Promise<PanelUploadedFile> {
    const row = await readStaged(owner, operation, uploadId, true, locale, input, group);
    return { name: row.name, mime: row.mime, size: row.size, path: row.path };
  },
  async remove(owner: AssistantOwner, uploadId: string) {
    const deleted = await db().query<{ domain_id: string; id: string }>(
      `DELETE FROM ${table()} WHERE domain_id=$1 AND owner_id=$2 AND id=$3 RETURNING domain_id, id`,
      [owner.domainId, owner.userId, uploadId],
    );
    const entries = deleted.rows.length > 0
      ? deleted.rows.map(row => ({ domainId: row.domain_id, id: row.id }))
      : [{ domainId: owner.domainId, id: uploadId }];
    await removeStagedFiles(entries);
  },
  /** Removes all disk files staged for a deleted domain. */
  async cleanupDomain(domainId: string): Promise<void> {
    await rm(domainUploadDir(domainId), { recursive: true, force: true });
  },
  /** Shared sweep: removes expired rows, stale temp files, and orphaned disk files with no live DB row. */
  async purgeExpired(): Promise<void> {
    const expired = await db().query<{ domain_id: string; id: string }>(
      `DELETE FROM ${table()} WHERE expires_at <= now() RETURNING domain_id, id`,
    );
    if (expired.rows.length > 0) {
      await removeStagedFiles(expired.rows.map(row => ({ domainId: row.domain_id, id: row.id })));
    }
    const root = uploadsRootDir();
    let entries;
    try {
      entries = await readdir(root, { withFileTypes: true });
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return;
      throw error;
    }
    const now = Date.now();
    const tmpDir = panelUploadsTempDir();
    const tmpFiles = await readdir(tmpDir).catch(() => [] as string[]);
    for (const fileName of tmpFiles) {
      const target = path.join(tmpDir, fileName);
      const info = await stat(target).catch(() => null);
      if (info && now - info.mtimeMs >= TMP_STALE_MS) {
        await unlink(target).catch(() => undefined);
      }
    }
    const activeRows = await db().query<{ domain_id: string; id: string }>(
      `SELECT domain_id, id FROM ${table()}`,
    );
    const activeByDir = new Map<string, Set<string>>();
    for (const row of activeRows.rows) {
      const dir = domainSegment(row.domain_id);
      let set = activeByDir.get(dir);
      if (!set) {
        set = new Set<string>();
        activeByDir.set(dir, set);
      }
      set.add(row.id);
    }
    for (const entry of entries) {
      if (!entry.isDirectory() || entry.name === ".tmp") continue;
      const dirPath = path.join(root, entry.name);
      const activeIds = activeByDir.get(entry.name);
      const files = await readdir(dirPath).catch(() => [] as string[]);
      for (const fileName of files) {
        if (activeIds?.has(fileName)) continue;
        const target = path.join(dirPath, fileName);
        const info = await stat(target).catch(() => null);
        // Only sweep orphans older than a short grace window so in-flight stage commits are never raced.
        if (info && now - info.mtimeMs >= 60_000) {
          await unlink(target).catch(() => undefined);
        }
      }
    }
  },
};

export function startPanelUploadCleanup(): () => void {
  const sweep = () => {
    void panelUploadStore.purgeExpired().catch(error => {
      logger.warn(`Panel upload cleanup sweep failed: ${error instanceof Error ? error.message : String(error)}`);
    });
  };
  sweep();
  const timer = setInterval(sweep, CLEANUP_INTERVAL_MS);
  timer.unref();
  return () => clearInterval(timer);
}

export function validateUploadSelection(picked: readonly StagedUploadSource[], declared: PanelUploadDeclaration, locale?: string) {
  if (!picked.length) throw new HttpError(400, tForLocale(locale, "panels.upload.fileRequired"), "UPLOAD_FILE_REQUIRED");
  if (picked.length > (declared.maxFiles ?? 1))
    throw new HttpError(400, "Too many files for this operation", "UPLOAD_FILE_COUNT", { maxFiles: declared.maxFiles ?? 1 });
  if (declared.maxBytes !== undefined && picked.reduce((total, file) => total + sourceSize(file), 0) > declared.maxBytes)
    throw new HttpError(413, tForLocale(locale, "panels.upload.tooLarge", { megabytes: declared.maxBytes / 1024 / 1024 }),
      "UPLOAD_TOO_LARGE", { maxBytes: declared.maxBytes });
  return picked.map(file => {
    const size = sourceSize(file);
    // Limited declarations keep their explicit input contract. Unlimited
    // attachment inputs (maxBytes omitted) also accept an empty file.
    if (!size && declared.maxBytes !== undefined) throw new HttpError(400, tForLocale(locale, "panels.upload.fileEmpty"), "UPLOAD_FILE_EMPTY");
    const accepted = panelUploadAccepted(declared, file.name);
    if (!accepted) {
      const extensions = panelUploadExtensions(declared);
      throw new HttpError(400, tForLocale(locale, "panels.upload.typeUnsupported", { extensions: extensions.join(", ") }),
        "UPLOAD_TYPE_UNSUPPORTED", { extensions });
    }
    const parsed = panelUploadFileSchema.safeParse({ name: file.name, size, mime: accepted.mime });
    if (!parsed.success) throw new HttpError(400, tForLocale(locale, "panels.upload.fileInvalid"), "UPLOAD_FILE_INVALID");
    return parsed.data;
  });
}

/** Validates combined byte size across all upload inputs of one operation call. */
export function validateTotalUploadSelection(
  files: readonly PanelUploadFile[],
  maxTotalBytes: number | undefined,
  locale?: string,
): void {
  if (maxTotalBytes === undefined || files.length === 0) return;
  const total = files.reduce((sum, file) => sum + file.size, 0);
  if (total > maxTotalBytes) {
    throw new HttpError(
      413,
      tForLocale(locale, "panels.upload.totalTooLarge", { megabytes: maxTotalBytes / 1024 / 1024 }),
      "UPLOAD_TOO_LARGE",
      { maxBytes: maxTotalBytes },
    );
  }
}

/** Resolve a staged selection using the same store scope for an operation and a parameterized read. */
export async function resolveStagedUploads(
  owner: AssistantOwner, operation: PanelOperationRef, declaration: PanelUploadDeclaration,
  refs: readonly PanelFileInput[], locale?: string, loadFile = true,
) {
  if (!loadFile) {
    const checked = await Promise.all(refs.map(async ({ uploadId }) => {
      const meta = await panelUploadStore.check(owner, operation, uploadId, locale, declaration.input, declaration.group);
      return meta ? { uploadId, file: meta } : null;
    }));
    const valid = checked.filter((item): item is { uploadId: string; file: PanelUploadFile } => item !== null);
    if (valid.length === refs.length) {
      validateUploadSelection(
        valid.map(({ file }) => ({ name: file.name, tempPath: "", size: file.size })),
        declaration,
        locale,
      );
    }
    return valid.map(({ uploadId, file }) => ({ uploadId, file, staged: file as PanelUploadedFile }));
  }
  const staged = await Promise.all(refs.map(async ({ uploadId }) => {
    const staged = await panelUploadStore.read(owner, operation, uploadId, locale, declaration.input, declaration.group);
    const { path: _path, bytes: _bytes, ...file } = staged;
    return { uploadId, file, staged };
  }));
  validateUploadSelection(
    staged.map(({ staged: item }) => item.bytes
      ? { name: item.name, bytes: item.bytes }
      : { name: item.name, tempPath: item.path ?? "", size: item.size }),
    declaration,
    locale,
  );
  return staged;
}
