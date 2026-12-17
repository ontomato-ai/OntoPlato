import { panelUsePath } from "@ontomato/contracts/panel-host";
import { applicationRootPath, opensAtApplicationRoot } from "@ontomato/contracts/platform-identity";
import type { ApplicationOpenResponse } from "@ontomato/contracts/product-panels";
import type { PlatformAccess } from "@ontomato/platform-admin";
import { ApiRequestError } from "@ontomato/platform-core";
import { computed } from "vue";
import { useApplicationCatalog } from "./catalog";
import { routeEntryPath, routeOpenedEntry } from "./panel-entries";
import { resolveApplicationEntry } from "@ontomato/panel-runtime";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import type { Router } from "vue-router";

/** One-shot handoff carrying the active navigation's `verifyEntry` response into `to.meta.openedPanelEntry`. */
let verifiedForNavigation: { path: string; entry: ApplicationOpenResponse } | null = null;

function claimVerifiedEntry(path: string): ApplicationOpenResponse | null {
  const current = verifiedForNavigation;
  verifiedForNavigation = null;
  return current && current.path === panelUsePath(path) ? current.entry : null;
}

export function installCatalogueEntryGuard(router: Router, access = catalogueEntryAccess()) {
  router.beforeEach(async (to, from) => {
    const path = to.meta.entryPath;
    if (typeof path !== "string") return true;
    if (routeOpenedEntry(to, path)) return true;
    const sameEntry = from.path === to.path ? routeOpenedEntry(from, path) : null;
    if (sameEntry) {
      to.meta.openedPanelEntry = sameEntry;
      return true;
    }
    const admission = await access.verifyEntry(path);
    if (admission !== "allowed") return { name: platformRoutes.ontology.name };
    const opened = claimVerifiedEntry(path);
    if (opened) to.meta.openedPanelEntry = opened;
    return true;
  });
  // Attach responses produced by upstream page guards (such as `installPageGuard`) onto the committed route.
  router.beforeResolve(to => {
    const opened = claimVerifiedEntry(routeEntryPath(to));
    if (opened && !to.meta.openedPanelEntry) to.meta.openedPanelEntry = opened;
  });
  router.afterEach(() => {
    verifiedForNavigation = null;
  });
}

/**
 * Normalize a platform address to its bare entry path (without query, fragment, or trailing slash).
 * Returns `null` for blank or non-local addresses.
 */
export function normalizeEntryAddress(address: string): string | null {
  const trimmed = address.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//")) return null;
  const withoutHash = trimmed.split("#", 1)[0] ?? "";
  const bare = withoutHash.split("?", 1)[0] ?? "";
  if (!bare.startsWith("/")) return null;
  const normalized = bare.length > 1 && bare.endsWith("/") ? bare.slice(0, -1) : bare;
  return panelUsePath(normalized);
}

function collectOpenableEntryPaths(): Set<string> {
  const catalogue = useApplicationCatalog();
  const paths = new Set<string>();
  for (const app of catalogue.applications.value) {
    for (const entryPath of app.entryPaths ?? []) {
      const normalized = normalizeEntryAddress(entryPath);
      if (normalized) paths.add(normalized);
    }
    for (const use of app.panelUses ?? []) {
      const normalized = normalizeEntryAddress(use.path);
      if (normalized) paths.add(normalized);
    }
    const rootPath = normalizeEntryAddress(app.entry.path);
    if (rootPath) paths.add(rootPath);
    // An application opened at its platform entry lands on its first page the reader may open, so that entry opens
    // whenever one of its pages does; pages that lead to the application (the gallery, favorites) link there.
    if (opensAtApplicationRoot(app) && (app.entryPaths?.length || app.panelUses?.length)) {
      const platformEntry = normalizeEntryAddress(applicationRootPath(app.id));
      if (platformEntry) paths.add(platformEntry);
    }
    if (app.entry.home) {
      const homePath = normalizeEntryAddress(app.entry.home);
      if (homePath) paths.add(homePath);
    }
  }
  return paths;
}

const openableEntryPaths = computed<ReadonlySet<string>>(collectOpenableEntryPaths);

/**
 * Synchronous, reactive check of whether the current reader can open a platform entry address,
 * backed directly by the loaded navigation catalogue (`entryPaths`). When a router is supplied,
 * legacy redirect routes (such as `/browser/data/:className`) are resolved to their target entry path first.
 */
export function canOpenEntry(address: string, router?: Router): boolean {
  const normalized = normalizeEntryAddress(address);
  if (!normalized) return false;
  const paths = openableEntryPaths.value;
  if (paths.has(normalized)) return true;
  if (router) {
    const resolved = router.resolve(address);
    const redirected = resolved.path ? normalizeEntryAddress(resolved.path) : null;
    if (redirected && redirected !== normalized && paths.has(redirected)) return true;
    const leaf = resolved.matched[resolved.matched.length - 1];
    if (leaf?.redirect) {
      const target = typeof leaf.redirect === "function" ? leaf.redirect(resolved, router.currentRoute.value) : leaf.redirect;
      const targetPath = typeof target === "string"
        ? target
        : target && typeof target === "object" && "path" in target && typeof target.path === "string"
          ? target.path
          : null;
      const targetNormalized = targetPath ? normalizeEntryAddress(targetPath) : null;
      if (targetNormalized && paths.has(targetNormalized)) return true;
    }
  }
  return false;
}

export function catalogueEntryAccess(): PlatformAccess {
  const catalogue = useApplicationCatalog();
  return {
    get ready() { return !catalogue.loading.value; },
    get error() { return catalogue.error.value; },
    canEnter: path => {
      const normalized = normalizeEntryAddress(path);
      return normalized !== null && openableEntryPaths.value.has(normalized);
    },
    async verifyEntry(path) {
      verifiedForNavigation = null;
      const normalized = panelUsePath(path);
      try {
        const opened = await resolveApplicationEntry({ path: normalized });
        verifiedForNavigation = { path: normalized, entry: opened };
        return "allowed";
      } catch (error) {
        if (error instanceof ApiRequestError) {
          if (error.status === 403 || error.status === 404) return "denied";
        }
        throw error;
      }
    },
    load: catalogue.ensureCatalog,
  };
}
