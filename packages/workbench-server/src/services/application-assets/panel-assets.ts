import {
  scanPanelContentAssetReferences,
  type ApplicationAssetManifest,
} from "@ontomato/contracts/application-assets";
import type { ProductPanel } from "@ontomato/contracts/product-panels";
import { findCurrentProduct } from "../../infrastructure/product-current";
import { applicationAssetsStore } from "./store";

export interface ResolvedPanelAssetContext {
  assetApplicationId: string;
  applicationAssets?: ApplicationAssetManifest;
}

/** Valid `assets/<path>` paths referenced statically in a panel's HTML/CSS. */
export function panelReferencedAssetPaths(content: Pick<ProductPanel["content"], "html" | "style">): Set<string> {
  const scanned = scanPanelContentAssetReferences(content);
  return new Set(scanned.all.flatMap(ref => (ref.valid ? [ref.assetPath] : [])));
}

/**
 * Resolves which application serves `app-asset:` static files for a panel rendered inside `entryApplicationId`.
 *
 * - Normal domain application entries (including cross-application panel reuse) always read from `entryApplicationId`,
 *   preserving `requirement-36539652` (a consuming application must provide matching assets itself).
 * - When a platform or dynamic host renders a domain panel outside its owning application (`useOwningApplication: true`,
 *   such as personal home `"home"` or a dynamic nested placement), resolution reads from the panel's own application
 *   (`ownerAppId`), scoped strictly to paths referenced by that panel.
 */
export async function resolvePanelAssetContext(
  domainId: string | null,
  entryApplicationId: string,
  panel: Pick<ProductPanel, "id" | "content">,
  options: { useOwningApplication?: boolean } = {},
): Promise<ResolvedPanelAssetContext | null> {
  if (domainId === null) return null;
  const scanned = scanPanelContentAssetReferences(panel.content);
  if (scanned.all.length === 0) return null;

  if (options.useOwningApplication) {
    const row = await findCurrentProduct(domainId, "panel", panel.id);
    const ownerAppId = row?.ownerAppId ?? undefined;
    if (ownerAppId && ownerAppId !== entryApplicationId) {
      const referencedPaths = new Set(scanned.all.flatMap(ref => (ref.valid ? [ref.assetPath] : [])));
      const fullManifest = await applicationAssetsStore.listManifest(domainId, ownerAppId);
      const scoped: ApplicationAssetManifest = {};
      for (const assetPath of referencedPaths) {
        const entry = fullManifest[assetPath];
        if (entry) scoped[assetPath] = entry;
      }
      return {
        assetApplicationId: ownerAppId,
        ...(Object.keys(scoped).length > 0 && { applicationAssets: scoped }),
      };
    }
  }

  const manifest = await applicationAssetsStore.listManifest(domainId, entryApplicationId);
  return {
    assetApplicationId: entryApplicationId,
    ...(Object.keys(manifest).length > 0 && { applicationAssets: manifest }),
  };
}
