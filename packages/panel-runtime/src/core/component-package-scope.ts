import type { InjectionKey } from "vue";

/*
 * Ownership of a package member's overlays. The member's own elements sit under its scope root, but Element Plus and
 * the SDK teleport dialogs, drawers, popovers and messages into the panel host's overlay roots (or, when a component
 * does not use the panel context, the document body). Those elements are outside the member's DOM subtree, so the
 * package's scoped stylesheet cannot reach them by ancestry. While at least one package member is mounted, these
 * observers mark newly teleported overlay roots with explicitly forwarded ownership or the package scope of the interaction
 * that opened them. The marker is only a style-ownership fact: it carries no credential, package object or component state, and it is
 * removed when the overlay itself is removed. Programmatic openings without an explicit owner or a recent package-internal
 * trigger stay unscoped rather than borrowing another package's styles.
 */

/** Scope root attribute carrying the runtime token of one installed package release. */
export const COMPONENT_PACKAGE_SCOPE_ATTR = "data-component-package-scope";
/** Boundary attribute of the package member's own display-transparent root. */
export const COMPONENT_PACKAGE_ROOT_ATTR = "data-component-package-root";
/** The token a package component provides to its subtree. Kept for overlay integrations that can use Vue context. */
export const componentPackageScopeKey: InjectionKey<string> = Symbol("component-package-scope");

const overlaySelector = ".el-overlay, [role='dialog'], [class*='el-popper']";
const interactionWindowMs = 500;

interface ScopeInteraction {
  readonly target: Element;
  readonly at: number;
}

const overlayRoots = new Set<HTMLElement>();
const overlayElements = new Set<HTMLElement>();
const activeScopeTokens = new Map<string, number>();
let interactions: ScopeInteraction[] = [];
let watchers = 0;
let observer: MutationObserver | null = null;
let listeners = 0;

function activeTokenIn(element: Element | null): string | undefined {
  const owner = element?.closest(`[${COMPONENT_PACKAGE_SCOPE_ATTR}]`);
  const token = owner?.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR) ?? undefined;
  return token && activeScopeTokens.has(token) ? token : undefined;
}

function rememberInteraction(target: EventTarget | null): void {
  if (!(target instanceof Element)) return;
  const now = Date.now();
  interactions = interactions.filter(({ at }) => now - at <= interactionWindowMs);
  if (!activeTokenIn(target)) {
    interactions = [];
    return;
  }
  interactions.push({ target, at: now });
}

function interactionListener(event: Event): void {
  rememberInteraction(event.target);
}

function attachInteractionListeners(): void {
  if (listeners++ === 0) {
    document.addEventListener("pointerdown", interactionListener, true);
    document.addEventListener("click", interactionListener, true);
    document.addEventListener("keydown", interactionListener, true);
  }
}

function detachInteractionListeners(): void {
  if (--listeners > 0) return;
  listeners = 0;
  document.removeEventListener("pointerdown", interactionListener, true);
  document.removeEventListener("click", interactionListener, true);
  document.removeEventListener("keydown", interactionListener, true);
  interactions = [];
}

function overlayCandidate(element: Element): boolean {
  return element instanceof HTMLElement && element.matches(overlaySelector);
}

function explicitTokensIn(element: HTMLElement): Set<string> {
  const tokens = new Set<string>();
  const collect = (owner: Element) => {
    // A package member embedded in a host overlay is content, not ownership of the host's overlay chrome.
    if (owner.hasAttribute(COMPONENT_PACKAGE_ROOT_ATTR)) return;
    const token = owner.getAttribute(COMPONENT_PACKAGE_SCOPE_ATTR);
    if (token && activeScopeTokens.has(token)) tokens.add(token);
  };
  if (element.hasAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)) collect(element);
  for (const owner of element.querySelectorAll(`[${COMPONENT_PACKAGE_SCOPE_ATTR}]`)) collect(owner);
  return tokens;
}

/** Finds unambiguous explicit ownership inside the overlay or the scope of a package-internal trigger; guesses are left unscoped. */
function ownershipFor(element: HTMLElement): string | undefined {
  const explicit = explicitTokensIn(element);
  if (explicit.size === 1) return [...explicit][0];
  if (explicit.size > 1) return undefined;
  const now = Date.now();
  interactions = interactions.filter(({ at }) => now - at <= interactionWindowMs);
  for (const interaction of [...interactions].reverse()) {
    const token = activeTokenIn(interaction.target);
    if (token) return token;
  }
  return undefined;
}

function markOverlay(element: HTMLElement): void {
  if (!overlayCandidate(element) || element.hasAttribute(COMPONENT_PACKAGE_SCOPE_ATTR)) return;
  const token = ownershipFor(element);
  if (token) element.setAttribute(COMPONENT_PACKAGE_SCOPE_ATTR, token);
}

function observeOverlayElement(element: HTMLElement): void {
  if (!observer || overlayElements.has(element)) return;
  overlayElements.add(element);
  observer.observe(element, { childList: true, subtree: true });
}

function scanOverlay(element: HTMLElement): void {
  markOverlay(element);
  observeOverlayElement(element);
}

function scanOverlays(root: ParentNode): void {
  if (root instanceof HTMLElement && overlayCandidate(root)) scanOverlay(root);
  for (const element of root.querySelectorAll<HTMLElement>(overlaySelector)) scanOverlay(element);
}

function markOverlayAncestry(element: HTMLElement): void {
  let current = element.parentElement;
  while (current) {
    if (overlayCandidate(current)) markOverlay(current);
    current = current.parentElement;
  }
}

function scanAddedNodes(nodes: NodeList): void {
  for (const node of nodes) {
    if (node instanceof HTMLElement) {
      scanOverlays(node);
      markOverlayAncestry(node);
    }
  }
}

function observeOverlayRoot(root: HTMLElement): void {
  observer?.observe(root, { childList: true, subtree: true });
}

/** MutationObserver has no per-target unobserve, so retiring a panel overlay root rebuilds the small target set. */
function refreshOverlayObservations(): void {
  if (!observer) return;
  observer.disconnect();
  observer.observe(document.body, { childList: true });
  for (const root of overlayRoots) observeOverlayRoot(root);
  for (const element of [...overlayElements]) {
    if (element.isConnected) observer.observe(element, { childList: true, subtree: true });
    else overlayElements.delete(element);
  }
}

function startTracking(): void {
  attachInteractionListeners();
  observer = new MutationObserver((records) => {
    let removed = false;
    for (const record of records) {
      scanAddedNodes(record.addedNodes);
      removed ||= record.removedNodes.length > 0;
    }
    if (removed && [...overlayElements].some(element => !element.isConnected)) refreshOverlayObservations();
  });
  refreshOverlayObservations();
  scanOverlays(document.body);
  for (const root of overlayRoots) scanOverlays(root);
}

function stopTracking(): void {
  observer?.disconnect();
  observer = null;
  overlayElements.clear();
  detachInteractionListeners();
}

/** Registers a host overlay root for ownership attribution. The host unregisters it when the panel's overlay root dies. */
export function registerComponentPackageOverlayRoot(root: HTMLElement): () => void {
  overlayRoots.add(root);
  if (observer) {
    observeOverlayRoot(root);
    scanOverlays(root);
  }
  let active = true;
  return () => {
    if (!active) return;
    active = false;
    overlayRoots.delete(root);
    refreshOverlayObservations();
  };
}

function retainScopeToken(token: string | undefined): () => void {
  if (!token) return () => undefined;
  activeScopeTokens.set(token, (activeScopeTokens.get(token) ?? 0) + 1);
  let active = true;
  return () => {
    if (!active) return;
    active = false;
    const count = (activeScopeTokens.get(token) ?? 1) - 1;
    if (count > 0) activeScopeTokens.set(token, count);
    else activeScopeTokens.delete(token);
  };
}

/**
 * Keeps overlay attribution alive while package members exist. `token` is the package scope being mounted when known;
 * callers that only need the global watcher may omit it.
 */
export function retainComponentPackageScopeTracking(token?: string): () => void {
  watchers += 1;
  if (watchers === 1 && typeof document !== "undefined") startTracking();
  const releaseToken = retainScopeToken(token);
  let active = true;
  return () => {
    if (!active) return;
    active = false;
    releaseToken();
    watchers = Math.max(0, watchers - 1);
    if (watchers === 0) stopTracking();
  };
}
