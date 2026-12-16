import { randomUUID } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import type { PanelOperationRef } from "@ontomato/contracts/panel-agent";
import {
  PANEL_UPLOAD_TTL_MINUTES, panelUploadAccepted, panelUploadExtensions, panelUploadFileSchema,
  type PanelFileInput, type PanelUploadDeclaration, type PanelUploadFile, type PanelUploadReceipt,
} from "@ontomato/contracts/panel-upload";
import { getPostgresPool, qualifiedTable as t } from "../../infrastructure/postgres";
import { transaction } from "../../infrastructure/postgres-transaction";
import { HttpError } from "../../utils/errors";
import { tForLocale } from "../../i18n";
import type { AssistantOwner } from "../assistant/store";

/** A staged file as its owner receives it. */
export type PanelUploadedFile = PanelUploadFile & { bytes: Buffer };

const db = () => getPostgresPool();
const table = () => t("panel_operation_uploads");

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

async function readStaged(
  owner: AssistantOwner, operation: PanelOperationRef, uploadId: string, loadBytes: boolean, locale?: string, input?: string, group?: string,
) {
  const fields = loadBytes ? "operation,name,mime,size,bytes" : "operation";
  const row = (await db().query(
    `SELECT ${fields} FROM ${table()} WHERE domain_id=$1 AND owner_id=$2 AND id=$3 AND expires_at > now()`,
    [owner.domainId, owner.userId, uploadId],
  )).rows[0];
  if (!row || !isDeepStrictEqual(row.operation, operationKey(operation, input, group)))
    throw new HttpError(409, tForLocale(locale, "panels.upload.notFound"), "UPLOAD_NOT_FOUND");
  return row;
}

/** Files a person staged for one operation or its declared group, within the same placement and input slot. */
export const panelUploadStore = {
  async stage(
    owner: AssistantOwner,
    operation: PanelOperationRef,
    file: PanelUploadedFile,
    input?: string,
  ): Promise<PanelUploadReceipt> {
    const [receipt] = await this.stageMany(owner, operation, [file], input);
    return receipt!;
  },
  async stageMany(owner: AssistantOwner, operation: PanelOperationRef, files: readonly PanelUploadedFile[],
    input?: string, group?: string): Promise<PanelUploadReceipt[]> {
    const key = operationKey(operation, input, group);
    return transaction(async client => {
      await client.query(`DELETE FROM ${table()} WHERE expires_at <= now() OR (domain_id=$1 AND owner_id=$2 AND operation=$3::jsonb)`,
        [owner.domainId, owner.userId, key]);
      const receipts: PanelUploadReceipt[] = [];
      for (const { bytes, name, mime, size } of files) {
        const uploadId = randomUUID();
        await client.query(
          `INSERT INTO ${table()} (domain_id,id,owner_id,operation,name,mime,size,bytes,expires_at)
           VALUES($1,$2,$3,$4,$5,$6,$7,$8,now() + make_interval(mins => $9))`,
          [owner.domainId, uploadId, owner.userId, key, name, mime, size, bytes, PANEL_UPLOAD_TTL_MINUTES],
        );
        receipts.push({ uploadId, name, size, mime });
      }
      return receipts;
    });
  },
  /** Checks the reference when a confirmation does not need the file itself. */
  async check(owner: AssistantOwner, operation: PanelOperationRef, uploadId: string, locale?: string, input?: string, group?: string) {
    await readStaged(owner, operation, uploadId, false, locale, input, group);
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
    return { name: row.name, mime: row.mime, size: row.size, bytes: row.bytes };
  },
  async remove(owner: AssistantOwner, uploadId: string) {
    await db().query(`DELETE FROM ${table()} WHERE domain_id=$1 AND owner_id=$2 AND id=$3`, [owner.domainId, owner.userId, uploadId]);
  },
};

export function validateUploadSelection(picked: readonly { name: string; bytes: Buffer }[], declared: PanelUploadDeclaration, locale?: string) {
  if (!picked.length) throw new HttpError(400, tForLocale(locale, "panels.upload.fileRequired"), "UPLOAD_FILE_REQUIRED");
  if (picked.length > (declared.maxFiles ?? 1))
    throw new HttpError(400, "Too many files for this operation", "UPLOAD_FILE_COUNT", { maxFiles: declared.maxFiles ?? 1 });
  if (picked.reduce((total, file) => total + file.bytes.length, 0) > declared.maxBytes)
    throw new HttpError(413, tForLocale(locale, "panels.upload.tooLarge", { megabytes: declared.maxBytes / 1024 / 1024 }),
      "UPLOAD_TOO_LARGE", { maxBytes: declared.maxBytes });
  return picked.map(file => {
    if (!file.bytes.length) throw new HttpError(400, tForLocale(locale, "panels.upload.fileEmpty"), "UPLOAD_FILE_EMPTY");
    const accepted = panelUploadAccepted(declared, file.name);
    if (!accepted) {
      const extensions = panelUploadExtensions(declared);
      throw new HttpError(400, tForLocale(locale, "panels.upload.typeUnsupported", { extensions: extensions.join(", ") }),
        "UPLOAD_TYPE_UNSUPPORTED", { extensions });
    }
    const parsed = panelUploadFileSchema.safeParse({ name: file.name, size: file.bytes.length, mime: accepted.mime });
    if (!parsed.success) throw new HttpError(400, tForLocale(locale, "panels.upload.fileInvalid"), "UPLOAD_FILE_INVALID");
    return parsed.data;
  });
}

/** Resolve a staged selection using the same store scope for an operation and a parameterized read. */
export async function resolveStagedUploads(
  owner: AssistantOwner, operation: PanelOperationRef, declaration: PanelUploadDeclaration,
  refs: readonly PanelFileInput[], locale?: string, loadBytes = true,
) {
  if (!loadBytes) {
    for (const { uploadId } of refs)
      await panelUploadStore.check(owner, operation, uploadId, locale, declaration.input, declaration.group);
    return [];
  }
  const staged = await Promise.all(refs.map(async ({ uploadId }) => {
    const staged = await panelUploadStore.read(owner, operation, uploadId, locale, declaration.input, declaration.group);
    const { bytes: _bytes, ...file } = staged;
    return { uploadId, file, staged };
  }));
  validateUploadSelection(staged.map(item => item.staged), declaration, locale);
  return staged;
}
