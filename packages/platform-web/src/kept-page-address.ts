import type { RouteLocationNormalized, Router } from "vue-router";
import { panelUsePath } from "@ontomato/contracts/panel-host";
import type { ApplicationOpenResponse } from "@ontomato/contracts/product-panels";
import { routeOpenedEntry } from "./panel-entries";

/**
 * Resolves the last reported address for a kept panel page when navigating back to its bare path,
 * or returns null when the target is not a kept page or has no address state to restore.
 */
export type KeptPageAddressResolver = (
  to: RouteLocationNormalized,
  from: RouteLocationNormalized,
) => string | null;

interface KeptPageRouterState {
  installed: boolean;
  resolvers: Set<KeptPageAddressResolver>;
  pendingPopFullPath: string | null;
  carriedOpenedEntry: { path: string; entry: ApplicationOpenResponse } | null;
}

const routerStates = new WeakMap<Router, KeptPageRouterState>();

function stateFor(router: Router): KeptPageRouterState {
  let state = routerStates.get(router);
  if (!state) {
    state = {
      installed: false,
      resolvers: new Set(),
      pendingPopFullPath: null,
      carriedOpenedEntry: null,
    };
    routerStates.set(router, state);
  }
  return state;
}

/**
 * Installs the router-level guard that folds kept-page address restoration into the navigation itself instead of
 * issuing a post-commit `router.replace` from the page component.
 *
 * - Runs synchronously in `beforeEach` so a user navigation immediately after returning to a kept page is never pulled
 *   back by a late `router.replace`.
 * - Preserves `to.meta.openedPanelEntry` across the redirect so pre-opened synchronous entry resolution stays intact.
 * - Replaces in place (`replace: true`) when triggered by browser history traversal (`popstate`) so history is not
 *   duplicated or trapped on Back.
 */
export function installKeptPageAddressGuard(router: Router): void {
  const state = stateFor(router);
  if (state.installed) return;
  state.installed = true;

  router.options.history.listen((to) => {
    state.pendingPopFullPath = router.resolve(to).fullPath;
  });

  router.beforeEach((to, from) => {
    if (state.carriedOpenedEntry) {
      const { path, entry } = state.carriedOpenedEntry;
      state.carriedOpenedEntry = null;
      if (panelUsePath(to.path) === path && !to.meta.openedPanelEntry) {
        to.meta.openedPanelEntry = entry;
      }
    }

    const isPop = state.pendingPopFullPath !== null && state.pendingPopFullPath === to.fullPath;
    state.pendingPopFullPath = null;

    // Explicit query parameters win; only bare addresses restore a kept page's last state.
    if (to.fullPath.includes("?")) return true;

    for (const resolve of state.resolvers) {
      const restored = resolve(to, from);
      if (!restored || !restored.includes("?")) continue;
      const target = router.resolve(restored);
      if (target.fullPath === to.fullPath) continue;
      const openedEntry = routeOpenedEntry(to, to.path);
      if (openedEntry) {
        state.carriedOpenedEntry = { path: panelUsePath(target.path), entry: openedEntry };
      }
      return {
        path: target.path,
        query: target.query,
        hash: to.hash || target.hash,
        ...(isPop ? { replace: true } : {}),
      };
    }

    return true;
  });

  router.afterEach(() => {
    state.pendingPopFullPath = null;
    state.carriedOpenedEntry = null;
  });

  router.onError(() => {
    state.pendingPopFullPath = null;
    state.carriedOpenedEntry = null;
  });
}

/**
 * Registers a kept-page address resolver on `router`, installing the guard automatically when a test or standalone
 * host creates its own router outside `startWorkbenchWeb`.
 */
export function registerKeptPageAddressResolver(router: Router, resolver: KeptPageAddressResolver): () => void {
  installKeptPageAddressGuard(router);
  const state = stateFor(router);
  state.resolvers.add(resolver);
  return () => {
    state.resolvers.delete(resolver);
  };
}
