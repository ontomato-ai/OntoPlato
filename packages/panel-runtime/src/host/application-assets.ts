import {
  APPLICATION_ASSETS_API_PATH,
  applicationAssetManifestResponseSchema,
  rewritePanelAssetReferences,
  scanPanelContentAssetReferences,
  type ApplicationAssetManifest,
  type ApplicationAssetManifestResponse,
} from "@ontomato/contracts/application-assets";
import type { PanelMemberPath } from "@ontomato/contracts/panel-manifest";
import { nodeApiRequest } from "@ontomato/platform-core";

export interface NestedPanelAssetMount {
  sourceKind: "registered" | "frame";
  memberPath: PanelMemberPath;
}

export type PanelAssetLocator =
  | {
      kind: "registered";
      applicationId: string;
      useId: string;
      assetApplicationId?: string;
      manifest?: ApplicationAssetManifest;
      nested?: NestedPanelAssetMount;
      /** Optional custom asset byte loader (used by the share channel's POST /api/shared/assets). */
      fetchAsset?: (assetPath: string, entry: { digest: string }) => Promise<Blob>;
    }
  | {
      kind: "app-candidate";
      appId: string;
      ref: string;
    }
  | {
      kind: "candidate";
      workspaceId: string;
      ref: string;
    };

export interface PreparedPanelAssets {
  html: string;
  style?: string;
  dispose(): void;
}

function encodeAssetPathSegments(assetPath: string): string {
  return assetPath.split("/").map(segment => encodeURIComponent(segment)).join("/");
}

function appendNestedAssetParams(params: URLSearchParams, nested?: NestedPanelAssetMount) {
  if (!nested) return;
  if (nested.sourceKind === "frame") params.set("sourceKind", "frame");
  params.set("memberPath", JSON.stringify(nested.memberPath));
}

export async function fetchRegisteredAssetManifest(
  applicationId: string,
  useId: string,
  options: { nested?: NestedPanelAssetMount } = {},
): Promise<ApplicationAssetManifestResponse> {
  const params = new URLSearchParams({ use: useId });
  appendNestedAssetParams(params, options.nested);
  const url = `${APPLICATION_ASSETS_API_PATH}/${encodeURIComponent(applicationId)}?${params}`;
  const response = await nodeApiRequest(url, { headers: { "Cache-Control": "no-store" } });
  return applicationAssetManifestResponseSchema.parse(await response.json());
}

function assetByteUrl(
  locator: PanelAssetLocator,
  assetPath: string,
  manifest?: ApplicationAssetManifest,
  resolvedApplicationId?: string,
): string {
  const encodedPath = encodeAssetPathSegments(assetPath);
  if (locator.kind === "registered") {
    const assetAppId = resolvedApplicationId ?? locator.assetApplicationId ?? locator.applicationId;
    const entry = manifest?.[assetPath];
    if (!entry) {
      throw new Error(`Application '${assetAppId}' does not provide asset '${assetPath}'`);
    }
    const params = new URLSearchParams({ use: locator.useId });
    if (assetAppId !== locator.applicationId) {
      params.set("entryApp", locator.applicationId);
    }
    appendNestedAssetParams(params, locator.nested);
    return `${APPLICATION_ASSETS_API_PATH}/${encodeURIComponent(assetAppId)}/${encodeURIComponent(entry.digest)}/${encodedPath}?${params}`;
  }
  if (locator.kind === "app-candidate") {
    return `${APPLICATION_ASSETS_API_PATH}/preview/app/${encodeURIComponent(locator.appId)}/${encodedPath}?${new URLSearchParams({ ref: locator.ref })}`;
  }
  return `${APPLICATION_ASSETS_API_PATH}/preview/workspace/${encodeURIComponent(locator.workspaceId)}/${encodedPath}?${new URLSearchParams({ ref: locator.ref })}`;
}

/**
 * Scans a panel's HTML and optional CSS for static `app-asset:assets/<path>` literals, fetches each unique
 * asset through the authenticated platform API with `no-store`, creates in-memory `blob:` URLs, and returns
 * rewritten HTML/CSS plus a `dispose()` callback that revokes every created `blob:` URL on panel unmount.
 */
export async function resolvePanelAssets(
  content: { html: string; style?: string },
  locator: PanelAssetLocator,
): Promise<PreparedPanelAssets> {
  const scanned = scanPanelContentAssetReferences(content);
  if (scanned.all.length === 0) {
    return {
      html: content.html,
      ...(content.style !== undefined && { style: content.style }),
      dispose() {},
    };
  }

  const uniquePaths = new Set<string>();
  for (const ref of scanned.all) {
    if (!ref.valid) {
      throw new Error(`${ref.file}:${ref.line}:${ref.column}: invalid asset reference '${ref.raw}': ${ref.reason}`);
    }
    uniquePaths.add(ref.assetPath);
  }

  let manifest: ApplicationAssetManifest | undefined;
  let resolvedApplicationId: string | undefined;
  if (locator.kind === "registered") {
    if (locator.manifest) {
      manifest = locator.manifest;
      resolvedApplicationId = locator.assetApplicationId ?? locator.applicationId;
    } else {
      const fetched = await fetchRegisteredAssetManifest(locator.applicationId, locator.useId, {
        ...(locator.nested && { nested: locator.nested }),
      });
      manifest = fetched.assets;
      resolvedApplicationId = fetched.applicationId;
    }
  }

  const blobUrls = new Map<string, string>();
  const revokeAll = () => {
    for (const url of blobUrls.values()) {
      URL.revokeObjectURL(url);
    }
    blobUrls.clear();
  };

  try {
    await Promise.all([...uniquePaths].map(async assetPath => {
      let blob: Blob;
      if (locator.kind === "registered" && locator.fetchAsset) {
        const assetAppId = resolvedApplicationId ?? locator.assetApplicationId ?? locator.applicationId;
        const entry = manifest?.[assetPath];
        if (!entry) {
          throw new Error(`Application '${assetAppId}' does not provide asset '${assetPath}'`);
        }
        blob = await locator.fetchAsset(assetPath, entry);
      } else {
        const url = assetByteUrl(locator, assetPath, manifest, resolvedApplicationId);
        const response = await nodeApiRequest(url, { headers: { "Cache-Control": "no-store" } });
        blob = await response.blob();
      }
      blobUrls.set(assetPath, URL.createObjectURL(blob));
    }));
  } catch (error) {
    revokeAll();
    throw error;
  }

  const lookupUrl = (assetPath: string) => {
    const resolved = blobUrls.get(assetPath);
    if (!resolved) throw new Error(`Missing resolved blob URL for '${assetPath}'`);
    return resolved;
  };

  return {
    html: rewritePanelAssetReferences(content.html, scanned.htmlReferences, lookupUrl),
    ...(content.style !== undefined && {
      style: rewritePanelAssetReferences(content.style, scanned.styleReferences, lookupUrl),
    }),
    dispose: revokeAll,
  };
}
