import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import {
  panelUploadAccepted,
  panelUploadExtensions,
  panelUploadSize,
  readPanelUploadInput,
  PANEL_UPLOAD_RECEIPTS,
  writePanelUploadInput,
  type PanelUploadDeclaration,
  type PanelUploadReceipt,
  type PanelUploadResponse,
} from "@ontomato/contracts/panel-upload";
import type { PanelInstance } from "./instance";

export type UploadTranslator = (key: string, params?: Record<string, unknown>) => string;

export interface PanelUploadOptions {
  readonly input?: string;
  readonly target?: PanelOperationCall["target"];
}

export interface PanelUploadStager {
  uploadFile(operationId: string, file: File | readonly File[], options?: PanelUploadOptions): Promise<PanelUploadResponse>;
}

/** True when `value` is a browser `File` object (safe across DOM and Node test runtimes). */
export function isBrowserFile(value: unknown): value is File {
  return typeof File !== "undefined" && value instanceof File;
}

/** True when `value` is already a staged upload input reference (`{ kind: "upload", uploadId }`). */
export function isPanelFileInput(value: unknown): value is { readonly kind: "upload"; readonly uploadId: string } {
  return value !== null
    && typeof value === "object"
    && !Array.isArray(value)
    && (value as { kind?: unknown }).kind === "upload"
    && typeof (value as { uploadId?: unknown }).uploadId === "string";
}

/** Validates one picked `File` against the owner's upload declaration before staging. */
export function validatePickedFile(
  upload: PanelUploadDeclaration,
  file: File,
  locale: string | undefined,
  t: UploadTranslator,
): string | null {
  if (!panelUploadAccepted(upload, file.name)) {
    return t("platform.uploadInvalidType", { accept: panelUploadExtensions(upload).join(",") });
  }
  if (upload.maxBytes !== undefined && file.size > upload.maxBytes) {
    return t("platform.uploadTooLarge", { size: panelUploadSize(upload.maxBytes, locale) });
  }
  return null;
}

/** Validates one or more picked `File` objects against the owner's upload declaration before staging. */
export function validatePickedFiles(
  upload: PanelUploadDeclaration,
  files: readonly File[],
  locale: string | undefined,
  t: UploadTranslator,
): string | null {
  const maxFiles = upload.maxFiles ?? 1;
  if (files.length > maxFiles) {
    return t("platform.uploadTooMany", { count: maxFiles });
  }
  let totalBytes = 0;
  for (const file of files) {
    if (!panelUploadAccepted(upload, file.name)) {
      return t("platform.uploadInvalidType", { accept: panelUploadExtensions(upload).join(",") });
    }
    totalBytes += file.size;
  }
  if (upload.maxBytes !== undefined && totalBytes > upload.maxBytes) {
    return t("platform.uploadTooLarge", { size: panelUploadSize(upload.maxBytes, locale) });
  }
  return null;
}

/** Validates combined byte size across multiple upload inputs against the owner's total limit. */
export function validateTotalUploadSize(
  files: readonly { readonly size: number }[],
  maxTotalBytes: number | undefined,
  locale: string | undefined,
  t: UploadTranslator,
): string | null {
  if (maxTotalBytes === undefined || files.length === 0) return null;
  const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
  if (totalBytes > maxTotalBytes) {
    return t("platform.uploadTotalTooLarge", { size: panelUploadSize(maxTotalBytes, locale) });
  }
  return null;
}

/**
 * Shared internal upload step used by `usePanelOperation`, `OperationButton`/`OperationInputDialog`, and
 * `FileUploadControl`. Validates every browser `File` (or file list for `maxFiles` declarations) present at a declared
 * upload JSON Pointer, stages it via `POST /api/panel-operations/uploads` with its pointer and target, and replaces the
 * slot with `{ kind: "upload", uploadId }` (or an ordered array of references when `maxFiles` is declared).
 */
export async function stageOperationUploads(options: {
  readonly stager: PanelUploadStager;
  readonly operationId: string;
  readonly descriptor: Pick<PanelOwnerOperationDescriptor, "uploads" | "uploadMaxTotalBytes">;
  readonly input: Readonly<Record<string, unknown>>;
  readonly target: PanelOperationCall["target"];
  readonly locale?: string;
  readonly t: UploadTranslator;
}): Promise<{ readonly input: Record<string, RuntimeJsonValue>; readonly receipts: readonly PanelUploadReceipt[] }> {
  const uploads = options.descriptor.uploads;
  if (!uploads?.length) {
    return { input: options.input as Record<string, RuntimeJsonValue>, receipts: [] };
  }
  const pending: Array<{ readonly declared: PanelUploadDeclaration; readonly files: readonly File[]; readonly multi: boolean }> = [];
  for (const declared of uploads) {
    const raw = readPanelUploadInput(options.input as Record<string, unknown>, declared.input);
    if (declared.maxFiles !== undefined) {
      const picked = isBrowserFile(raw)
        ? [raw]
        : Array.isArray(raw) && raw.length > 0 && raw.every(isBrowserFile)
          ? raw
          : null;
      if (!picked) continue;
      const problem = validatePickedFiles(declared, picked, options.locale, options.t);
      if (problem) throw new Error(problem);
      pending.push({ declared, files: picked, multi: true });
      continue;
    }
    if (!isBrowserFile(raw)) continue;
    const problem = validatePickedFile(declared, raw, options.locale, options.t);
    if (problem) throw new Error(problem);
    pending.push({ declared, files: [raw], multi: false });
  }
  const totalProblem = validateTotalUploadSize(
    pending.flatMap(item => item.files),
    options.descriptor.uploadMaxTotalBytes,
    options.locale,
    options.t,
  );
  if (totalProblem) throw new Error(totalProblem);

  let nextInput: Record<string, unknown> = { ...options.input };
  const receipts: PanelUploadReceipt[] = [];
  for (const { declared, files, multi } of pending) {
    const response = await options.stager.uploadFile(
      options.operationId,
      multi ? files : files[0]!,
      { input: declared.input, target: options.target },
    );
    const staged = "files" in response ? response.files : [response];
    nextInput = writePanelUploadInput(
      nextInput,
      declared.input,
      multi
        ? staged.map(item => ({ kind: "upload", uploadId: item.uploadId }))
        : { kind: "upload", uploadId: staged[0]!.uploadId },
    );
    receipts.push(...staged);
  }
  return { input: nextInput as Record<string, RuntimeJsonValue>, receipts };
}


/** Stage for the uploader's declared sibling operation and publish its typed output without dispatching it. */
export async function stageMemberUploads(
  instance: Pick<PanelInstance, "manifest" | "operationIdOf" | "uploadFile" | "setMemberOutput">,
  member: string, declared: PanelUploadDeclaration, picked: readonly File[],
  translate: UploadTranslator, locale?: string,
): Promise<readonly PanelUploadReceipt[]> {
  const { member: anchor, operation, input } = instance.manifest.members[member].upload!;
  const { receipts } = await stageOperationUploads({
    stager: instance,
    operationId: instance.operationIdOf(anchor, operation),
    descriptor: { uploads: [declared] },
    input: writePanelUploadInput({}, input, declared.maxFiles === undefined ? picked[0] : picked),
    target: null, locale, t: translate,
  });
  instance.setMemberOutput(member, PANEL_UPLOAD_RECEIPTS, receipts.map(({ uploadId }) => ({ kind: "upload", uploadId })));
  return receipts;
}
