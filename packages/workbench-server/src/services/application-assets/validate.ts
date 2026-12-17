import { createHash } from "node:crypto";
import {
  isApplicationAssetSourcePath,
  scanPanelContentAssetReferences,
  validateApplicationAssetBytes,
  validateApplicationSourceTotalSize,
  type ApplicationAssetManifest,
  type ApplicationAssetMime,
} from "@ontomato/contracts/application-assets";
import type { WorkspaceFile } from "@ontomato/contracts/workspaces";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import type { ApplicationAssetRecord } from "./store";

export function decodeWorkspaceFileBytes(file: WorkspaceFile): Buffer {
  return file.encoding === "base64" ? Buffer.from(file.content, "base64") : Buffer.from(file.content, "utf8");
}

export function sha256Hex(bytes: Uint8Array): string {
  return createHash("sha256").update(bytes).digest("hex");
}

const ASSET_BYTES_ERROR_KEY = {
  INVALID_ASSET_PATH: "panels.appBuilder.assetPathInvalid",
  UNSUPPORTED_ASSET_TYPE: "panels.appBuilder.assetTypeUnsupported",
  EMPTY_ASSET_FILE: "panels.appBuilder.assetFileEmpty",
  ASSET_FILE_TOO_LARGE: "panels.appBuilder.assetFileTooLarge",
  ASSET_CONTENT_MISMATCH: "panels.appBuilder.assetContentMismatch",
} as const;

/** Validates one static asset file against the single contract authority and throws a localized refusal on violation. */
export function assertValidApplicationAssetBytes(
  filePath: string,
  bytes: Uint8Array,
  declaredMime?: string,
  locale?: string,
): { path: string; mime: ApplicationAssetMime; size: number } {
  const checked = validateApplicationAssetBytes(filePath, bytes, declaredMime);
  if (checked.ok) return checked;
  const status = checked.code === "ASSET_FILE_TOO_LARGE" ? 413 : 400;
  const params = { path: filePath };
  throw new HttpError(
    status,
    locale ? tForLocale(locale, ASSET_BYTES_ERROR_KEY[checked.code], params) : checked.message,
    checked.code,
    { path: filePath },
    locale ? { localized: true, params, technicalDetail: checked.message } : { technicalDetail: checked.message },
  );
}

/** Validates single-file (8 MiB) and total-source (20 MiB) byte limits via the single contract authority. */
export function assertValidApplicationSourceTotalSize(
  files: readonly { path: string; size: number }[],
  locale?: string,
): number {
  const sizeCheck = validateApplicationSourceTotalSize(files);
  if (sizeCheck.ok) return sizeCheck.totalBytes;
  const key = sizeCheck.code === "SOURCE_FILE_TOO_LARGE"
    ? "panels.appBuilder.assetFileTooLarge"
    : "panels.appBuilder.assetTotalTooLarge";
  const params = sizeCheck.path ? { path: sizeCheck.path } : undefined;
  throw new HttpError(
    413,
    locale ? tForLocale(locale, key, params) : sizeCheck.message,
    sizeCheck.code,
    sizeCheck.path ? { path: sizeCheck.path } : undefined,
    locale ? { localized: true, ...(params ? { params } : {}), technicalDetail: sizeCheck.message } : { technicalDetail: sizeCheck.message },
  );
}

/**
 * Extracts and validates every `assets/**` file from a workspace source tree while enforcing
 * workspace single-file (8 MiB) and total-source (20 MiB) byte limits, allowed types, magic bytes,
 * and duplicate-path rejection.
 */
export function extractApplicationAssets(files: readonly WorkspaceFile[], locale?: string): ApplicationAssetRecord[] {
  const decodedFiles: Array<{ file: WorkspaceFile; bytes: Buffer }> = [];
  const seenPaths = new Set<string>();
  for (const file of files) {
    if (seenPaths.has(file.path)) {
      throw new HttpError(400, `Duplicate file path '${file.path}' in application source`, "DUPLICATE_SOURCE_PATH", { path: file.path });
    }
    seenPaths.add(file.path);
    decodedFiles.push({ file, bytes: decodeWorkspaceFileBytes(file) });
  }

  assertValidApplicationSourceTotalSize(
    decodedFiles.map(({ file, bytes }) => ({ path: file.path, size: bytes.byteLength })),
    locale,
  );

  const assets: ApplicationAssetRecord[] = [];
  for (const { file, bytes } of decodedFiles) {
    if (!isApplicationAssetSourcePath(file.path)) continue;
    const checked = assertValidApplicationAssetBytes(file.path, bytes, undefined, locale);
    assets.push({
      path: checked.path,
      digest: sha256Hex(bytes),
      mime: checked.mime,
      size: checked.size,
      bytes,
    });
  }
  return assets.sort((a, b) => a.path.localeCompare(b.path));
}

export function manifestFromApplicationAssets(
  assets: readonly Pick<ApplicationAssetRecord, "path" | "digest" | "mime" | "size">[],
): ApplicationAssetManifest {
  const manifest: ApplicationAssetManifest = {};
  for (const asset of assets) {
    manifest[asset.path] = { digest: asset.digest, mime: asset.mime, size: asset.size };
  }
  return manifest;
}

export interface PanelAssetCheckTarget {
  fileLabelHtml: string;
  fileLabelStyle?: string;
  html: string;
  style?: string;
}

/**
 * Validates that every `app-asset:assets/<path>` literal referenced in the given panels' HTML or CSS
 * is syntactically valid, uses an allowed asset type, and exists in `availableAssetPaths`.
 */
export function assertPanelAssetReferencesExist(
  panels: readonly PanelAssetCheckTarget[],
  availableAssetPaths: ReadonlySet<string>,
  locale?: string,
): void {
  for (const panel of panels) {
    const { all } = scanPanelContentAssetReferences(
      { html: panel.html, ...(panel.style !== undefined && { style: panel.style }) },
      { html: panel.fileLabelHtml, ...(panel.fileLabelStyle !== undefined && { style: panel.fileLabelStyle }) },
    );
    for (const ref of all) {
      if (!ref.valid) {
        const detail = `${ref.file}:${ref.line}:${ref.column}: invalid asset reference '${ref.raw}': ${ref.reason}`;
        const params = { file: ref.file, reference: ref.raw };
        throw new HttpError(
          400,
          locale ? tForLocale(locale, "panels.appBuilder.assetReferenceInvalid", params) : detail,
          ref.code,
          { file: ref.file, line: ref.line, column: ref.column, reference: ref.raw },
          locale ? { localized: true, params, technicalDetail: detail } : { technicalDetail: detail },
        );
      }
      if (!availableAssetPaths.has(ref.assetPath)) {
        const detail = `${ref.file}:${ref.line}:${ref.column}: referenced asset '${ref.assetPath}' was not found in this application's assets/`;
        const params = { file: ref.file, assetPath: ref.assetPath };
        throw new HttpError(
          400,
          locale ? tForLocale(locale, "panels.appBuilder.assetMissing", params) : detail,
          "APPLICATION_ASSET_MISSING",
          { file: ref.file, line: ref.line, column: ref.column, assetPath: ref.assetPath },
          locale ? { localized: true, params, technicalDetail: detail } : { technicalDetail: detail },
        );
      }
    }
  }
}
