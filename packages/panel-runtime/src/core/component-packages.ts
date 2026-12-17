import * as Vue from "vue";
import { defineComponent, h, onBeforeUnmount, provide, shallowRef, type Component, type ShallowRef, type Slots } from "vue";
import type {
  ComponentPackageComponent, ComponentPackageResponse, ResolvedDomainPackage,
} from "@ontomato/contracts/component-packages";
import {
  packageComponentId, parseComponentPackageRef, parseComponentReference, type ComponentPackageScope,
} from "@ontomato/contracts/component-reference";
import type { DomainPackageAssetRequest } from "@ontomato/contracts/domain-component-packages";
import { componentModuleImports, readModuleFacts, staticModuleAsset } from "@ontomato/contracts/panel-module";
import { getPanelSdkCatalog } from "../sdk-catalog";
import * as panelEntry from "../panel-entry";
import * as panelMember from "./member";
import { currentAuthScopeKey } from "./auth-scope";
import {
  isAbsolutePackageAsset, packageStylesheetReferences, resolvePackageRelativePath, type CssAssetReference,
} from "@ontomato/contracts/asset-references";
import {
  COMPONENT_PACKAGE_ROOT_ATTR, COMPONENT_PACKAGE_SCOPE_ATTR, componentPackageScopeKey, retainComponentPackageScopeTracking,
} from "./component-package-scope";
import { declaredComponentProps } from "./projection-attrs";
import { unavailableTemplateComponent } from "./unavailable-template-component";

/*
 * A component a deployment or domain installed from a package, drawn like an official one: the approved current release
 * names it, its declaration names the module and export that draw it, and its styles apply only to that member and to
 * overlays the member's host carries. Platform releases are read from their immutable public artifact root; domain
 * releases and every file of theirs are read through the authenticated resolve/asset entries. Neither kind is cached
 * across a credential, user or domain change, and one release's rewritten modules, managed blob URLs and scoped sheets
 * are shared by all its simultaneous members rather than fetched member by member.
 */

/** A platform release is public-path addressed; a domain release is byte-addressed through the authenticated asset entry. */
export type ComponentPackageRelease = ComponentPackageResponse | ResolvedDomainPackage;

/** Reads a package release and its files as the current reader. `componentIds` are the installed, domain-qualified IDs. */
export interface ComponentPackageReader {
  resolve(packageRef: string, componentIds: readonly string[]): Promise<ComponentPackageRelease>;
  asset?(request: DomainPackageAssetRequest): Promise<Blob>;
}

function officialEntryLoaders(): Readonly<Record<string, () => Promise<Readonly<Record<string, unknown>>>>> {
  return {
    vue: async () => Vue as unknown as Record<string, unknown>,
    "@ontomato/sdk/panel": async () => ({
      ...panelEntry,
      ...panelMember,
    }),
    ...getPanelSdkCatalog().officialModuleLoaders,
  };
}

type LiveModules = Map<string, Readonly<Record<string, unknown>>>;
const live = ((globalThis as { __ontomatoPackageModules?: LiveModules }).__ontomatoPackageModules ??= new Map());
const officialAddresses = new Map<string, Promise<string>>();

/** A module that re-exports one live official entry, by the names it has. */
function officialAddress(specifier: string): Promise<string> {
  let address = officialAddresses.get(specifier);
  if (!address) {
    const entries = officialEntryLoaders();
    address = entries[specifier]!().then((namespace) => {
      live.set(specifier, namespace);
      const names = Object.keys(namespace).filter((name) => name !== "default" && /^[A-Za-z_$][\w$]*$/u.test(name));
      const source = `const m = globalThis.__ontomatoPackageModules.get(${JSON.stringify(specifier)});\n`
        + (names.length ? `export const { ${names.join(", ")} } = m;\n` : "")
        + ("default" in namespace ? "export default m.default;\n" : "");
      return `data:text/javascript;charset=utf-8,${encodeURIComponent(source)}`;
    });
    officialAddresses.set(specifier, address);
  }
  return address;
}


const assetMimeTypes: Readonly<Record<string, string>> = {
  avif: "image/avif",
  css: "text/css",
  gif: "image/gif",
  jpeg: "image/jpeg",
  jpg: "image/jpeg",
  js: "text/javascript",
  json: "application/json",
  mjs: "text/javascript",
  png: "image/png",
  svg: "image/svg+xml",
  webp: "image/webp",
  woff: "font/woff",
  woff2: "font/woff2",
};

/** A useful type for a managed blob when the byte reader did not carry one. */
function mimeTypeForPath(path: string): string {
  const extension = /\.([a-z0-9]+)(?:$)/iu.exec(path)?.[1]?.toLowerCase();
  return (extension && assetMimeTypes[extension]) || "application/octet-stream";
}

interface PackageResources {
  closed: boolean;
  readonly modules: Map<string, Promise<string>>;
  readonly blobs: Map<string, Promise<string>>;
  styles?: Promise<() => void>;
}

interface PackageRuntime {
  readonly key: string;
  readonly state: PackageState;
  readonly reader: ComponentPackageReader;
  readonly release: ComponentPackageRelease;
  readonly source: "platform-package" | "domain-package";
  readonly packageRef: string;
  readonly packageName: string;
  readonly scopeToken: string;
  users: number;
  readonly invalidated: ShallowRef<boolean>;
  resources?: PackageResources;
  cleanup?: ReturnType<typeof setTimeout>;
}

interface ResolutionDeferred {
  readonly id: string;
  readonly promise: Promise<PackageRuntime>;
  readonly resolve: (runtime: PackageRuntime) => void;
  readonly reject: (reason: unknown) => void;
}

interface PackageState {
  readonly key: string;
  readonly packageRef: string;
  readonly packageScope: ComponentPackageScope;
  readonly packageName: string;
  readonly members: Map<string, Promise<PackageRuntime>>;
  readonly pending: Map<string, ResolutionDeferred>;
  readonly releases: Map<string, PackageRuntime>;
  scheduled: boolean;
  resolutionSerial: number;
  currentDigest?: string;
}

const packageStates = new Map<string, PackageState>();
const loadedPackageComponents = new Map<string, Promise<Component>>();
let activePackageAuthScope: string | null = null;
let scopeTokens = 0;

function newResources(): PackageResources {
  return { closed: false, modules: new Map(), blobs: new Map() };
}

function ensureResources(runtime: PackageRuntime): PackageResources {
  if (runtime.invalidated.value) throw new Error(`Package '${runtime.packageName}' is not available in this authorization context`);
  runtime.resources ??= newResources();
  return runtime.resources;
}

function disposeRuntimeResources(runtime: PackageRuntime): void {
  if (runtime.cleanup !== undefined) {
    clearTimeout(runtime.cleanup);
    runtime.cleanup = undefined;
  }
  const resources = runtime.resources;
  if (!resources) return;
  runtime.resources = undefined;
  resources.closed = true;
  for (const pending of resources.blobs.values()) {
    void pending.then(url => URL.revokeObjectURL(url)).catch(() => undefined);
  }
  resources.blobs.clear();
  resources.modules.clear();
  void resources.styles?.then(dispose => dispose()).catch(() => undefined);
  resources.styles = undefined;
}

function invalidateRuntime(runtime: PackageRuntime): void {
  runtime.invalidated.value = true;
  disposeRuntimeResources(runtime);
}

function clearPackageStates(): void {
  for (const state of packageStates.values()) {
    for (const runtime of state.releases.values()) invalidateRuntime(runtime);
  }
  packageStates.clear();
  loadedPackageComponents.clear();
}

/** Keeps package artifacts inside the credential/user/domain scope they were read with. */
function ensurePackageAuthScope(): string {
  const scope = currentAuthScopeKey();
  if (activePackageAuthScope !== scope) {
    clearPackageStates();
    activePackageAuthScope = scope;
  }
  return scope;
}

function acquireRuntime(runtime: PackageRuntime): () => void {
  runtime.users += 1;
  if (runtime.cleanup !== undefined) {
    clearTimeout(runtime.cleanup);
    runtime.cleanup = undefined;
  }
  const stopTracking = retainComponentPackageScopeTracking(runtime.scopeToken);
  let released = false;
  return () => {
    if (released) return;
    released = true;
    stopTracking();
    runtime.users = Math.max(0, runtime.users - 1);
    if (runtime.users === 0) {
      runtime.cleanup = setTimeout(() => {
        runtime.cleanup = undefined;
        if (runtime.users === 0) disposeRuntimeResources(runtime);
      }, 0);
    }
  };
}

function stateFor(scopeKey: string, packageRef: string): PackageState {
  const { scope, name } = parseComponentPackageRef(packageRef);
  const key = `${scopeKey} ${packageRef}`;
  let state = packageStates.get(key);
  if (!state) {
    state = {
      key,
      packageRef,
      packageScope: scope,
      packageName: name,
      members: new Map(),
      pending: new Map(),
      releases: new Map(),
      scheduled: false,
      resolutionSerial: 0,
    };
    packageStates.set(key, state);
  }
  return state;
}

function installedId(state: PackageState, declarationId: string): string {
  return packageComponentId(state.packageScope, declarationId);
}

function copyRelease(release: ComponentPackageRelease): ComponentPackageRelease {
  return {
    ...release,
    components: [...release.components],
    entries: { ...release.entries },
    ...(release.styles ? { styles: [...release.styles] } : {}),
  } as ComponentPackageRelease;
}

/** Accumulates separately approved members of one immutable digest without making those members approved by itself. */
function mergeReleaseMembers(runtime: PackageRuntime, release: ComponentPackageRelease): void {
  const components = new Map(runtime.release.components.map(component => [component.componentId, component]));
  for (const component of release.components) components.set(component.componentId, component);
  runtime.release.components = [...components.values()] as typeof runtime.release.components;
  runtime.release.entries = { ...runtime.release.entries, ...release.entries };
}

function ensureRuntime(state: PackageState, release: ComponentPackageRelease, reader: ComponentPackageReader): PackageRuntime {
  const existing = state.releases.get(release.digest);
  if (existing) {
    mergeReleaseMembers(existing, release);
    return existing;
  }
  const source = state.packageScope === "domain" ? "domain-package" : "platform-package";
  const runtime: PackageRuntime = {
    key: `${state.key} ${release.digest}`,
    state,
    reader,
    release: copyRelease(release),
    source,
    packageRef: state.packageRef,
    packageName: state.packageName,
    scopeToken: `pkg-${++scopeTokens}`,
    users: 0,
    invalidated: shallowRef(false),
  };
  state.releases.set(release.digest, runtime);
  return runtime;
}

function failResolution(state: PackageState, deferred: ResolutionDeferred, reason: unknown): void {
  if (state.members.get(deferred.id) === deferred.promise) state.members.delete(deferred.id);
  deferred.reject(reason);
}

async function flushResolution(state: PackageState, reader: ComponentPackageReader): Promise<void> {
  const resolution = ++state.resolutionSerial;
  const pending = [...state.pending.values()];
  state.pending.clear();
  if (!pending.length) return;
  const ids = pending.map(({ id }) => id);
  try {
    const release = await reader.resolve(state.packageRef, ids);
    if (release.name !== state.packageName) {
      throw new Error(`Package resolution for '${state.packageRef}' returned '${release.name}'`);
    }
    const runtime = ensureRuntime(state, release, reader);
    const declarations = new Map(release.components.map(component => [installedId(state, component.componentId), component] as const));
    const latest = resolution === state.resolutionSerial;
    if (latest && state.currentDigest !== release.digest) {
      state.currentDigest = release.digest;
      // A newer digest replaces the member map for future readers. Existing component instances keep their runtime lease
      // until they unmount, so upgrading a release does not pull resources from beneath them.
      state.members.clear();
    }
    if (latest) {
      for (const id of declarations.keys()) state.members.set(id, Promise.resolve(runtime));
    }
    for (const deferred of pending) {
      // An older answer that finishes after a newer check still serves the members already waiting for it, but it must
      // not become the release later members reuse: upgrade answers win in start order, not network completion order.
      if (!latest && state.members.get(deferred.id) === deferred.promise) state.members.delete(deferred.id);
      if (!declarations.has(deferred.id)) {
        failResolution(state, deferred, new Error(`Package '${release.name}' ${release.version} declares no approved component '${deferred.id}'`));
      } else {
        deferred.resolve(runtime);
      }
    }
  } catch (reason) {
    for (const deferred of pending) failResolution(state, deferred, reason);
  }
}

function scheduleResolution(state: PackageState, reader: ComponentPackageReader): void {
  if (state.scheduled) return;
  state.scheduled = true;
  queueMicrotask(() => {
    state.scheduled = false;
    void flushResolution(state, reader);
  });
}

/** Resolves member runtimes in one microtask batch per package, so simultaneous members do not resolve serially. */
function resolveMemberRuntimes(state: PackageState, componentIds: readonly string[], reader: ComponentPackageReader): Promise<PackageRuntime[]> {
  return Promise.all(componentIds.map((id) => {
    const existing = state.members.get(id);
    if (existing) return existing;
    let resolve!: (runtime: PackageRuntime) => void;
    let reject!: (reason: unknown) => void;
    const promise = new Promise<PackageRuntime>((resolvePromise, rejectPromise) => {
      resolve = resolvePromise;
      reject = rejectPromise;
    });
    state.pending.set(id, { id, promise, resolve, reject });
    state.members.set(id, promise);
    scheduleResolution(state, reader);
    return promise;
  }));
}

function platformFileUrl(release: ComponentPackageResponse, path: string): string {
  return new URL(path, new URL(release.artifactRoot, location.origin)).href;
}

function moduleIdentityUrl(runtime: PackageRuntime, path: string): string {
  if ("artifactRoot" in runtime.release) return platformFileUrl(runtime.release, path);
  const encodedPackage = encodeURIComponent(runtime.packageRef);
  const encodedPath = path.split("/").map(segment => encodeURIComponent(segment)).join("/");
  return `https://component-package.invalid/${encodedPackage}/${encodedPath}?digest=${runtime.release.digest}`;
}

async function readPackageBlob(runtime: PackageRuntime, path: string, componentId: string): Promise<Blob> {
  if ("artifactRoot" in runtime.release) {
    const url = platformFileUrl(runtime.release, path);
    const response = await fetch(url, { credentials: "same-origin" });
    if (!response.ok) throw new Error(`Package '${runtime.packageName}' file ${url} could not be read (${response.status})`);
    return response.blob();
  }
  if (!runtime.reader.asset) throw new Error(`Package '${runtime.packageName}' is domain-owned but its reader cannot read package assets`);
  return runtime.reader.asset({ componentId, digest: runtime.release.digest, path });
}

async function readPackageText(runtime: PackageRuntime, path: string, componentId: string): Promise<string> {
  return (await readPackageBlob(runtime, path, componentId)).text();
}

function typedBlob(blob: Blob, type: string): Blob {
  return blob.type ? blob : blob.slice(0, blob.size, type);
}

function managedBlobUrl(
  runtime: PackageRuntime,
  key: string,
  type: string,
  make: () => Promise<Blob>,
): Promise<string> {
  const resources = ensureResources(runtime);
  let pending = resources.blobs.get(key);
  if (!pending) {
    pending = (async () => {
      const blob = typedBlob(await make(), type);
      if (resources.closed) throw new Error(`Package '${runtime.packageName}' release is no longer active`);
      const url = URL.createObjectURL(blob);
      if (resources.closed) {
        URL.revokeObjectURL(url);
        throw new Error(`Package '${runtime.packageName}' release is no longer active`);
      }
      return url;
    })();
    resources.blobs.set(key, pending);
    pending.catch(() => {
      if (resources.blobs.get(key) === pending) resources.blobs.delete(key);
    });
  }
  return pending;
}

/** The query/fragment tail of the author's reference, kept on the managed URL after digest-based path resolution. */
function assetReferenceSuffix(reference: string): string {
  try {
    const parsed = new URL(reference, "https://component-package.invalid/");
    return parsed.search + parsed.hash;
  } catch {
    return "";
  }
}

async function packageAssetUrl(runtime: PackageRuntime, path: string, componentId: string, reference = path): Promise<string> {
  // Public deployment assets retain their directory so HTML and glTF can load relative resources.
  if ("artifactRoot" in runtime.release) return platformFileUrl(runtime.release, path) + assetReferenceSuffix(reference);
  const url = await managedBlobUrl(runtime, `asset:${path}`, mimeTypeForPath(path), () => readPackageBlob(runtime, path, componentId));
  return url + assetReferenceSuffix(reference);
}

async function rewriteModule(runtime: PackageRuntime, path: string, componentId: string, through: readonly string[]): Promise<string> {
  const source = await readPackageText(runtime, path, componentId);
  const [{ imports: facts }, imports] = await Promise.all([
    readModuleFacts(source, path),
    componentModuleImports(source, { ownEntries: new Set(Object.keys(runtime.release.entries)) }),
  ]);
  const replacements: { start: number; end: number; text: string }[] = [];
  await Promise.all(imports.map(async (entry) => {
    const target = entry.kind === "official" ? null
      : entry.kind === "own" ? runtime.release.entries[entry.specifier] ?? null
        : resolvePackageRelativePath(path, entry.specifier);
    const address = entry.kind === "official" ? await officialAddress(entry.specifier)
      : target === null ? null
        : await moduleAddress(runtime, target, componentId, through);
    if (address === null) {
      throw new Error(`Package '${runtime.packageName}' file ${path} imports '${entry.specifier}', which is neither its own nor an official entry`);
    }
    replacements.push({
      start: entry.start,
      end: entry.end,
      text: entry.dynamic ? JSON.stringify(address) : address,
    });
  }));
  await Promise.all(facts.filter(entry => entry.type === "import-meta").map(async (entry) => {
    const asset = staticModuleAsset(source, entry.start, entry.end);
    if (!asset) {
      replacements.push({
        start: entry.start,
        end: entry.end,
        text: `({ url: ${JSON.stringify(moduleIdentityUrl(runtime, path))} })`,
      });
      return;
    }
    if (isAbsolutePackageAsset(asset.path)) {
      replacements.push({
        start: asset.start,
        end: asset.end,
        text: `new URL(${JSON.stringify(asset.path)}, location.origin)`,
      });
      return;
    }
    const assetPath = resolvePackageRelativePath(path, asset.path);
    if (!assetPath) return;
    const url = await packageAssetUrl(runtime, assetPath, componentId, asset.path);
    replacements.push({ start: asset.start, end: asset.end, text: `new URL(${JSON.stringify(url)})` });
  }));

  let text = "";
  let last = 0;
  for (const { start, end, text: replacement } of replacements.sort((a, b) => a.start - b.start)) {
    text += source.slice(last, start) + replacement;
    last = end;
  }
  text += source.slice(last);
  return `data:text/javascript;charset=utf-8,${encodeURIComponent(text)}`;
}

/** One of the release's files, read and rewritten, as an address the browser imports; `through` is the chain that led here. */
function moduleAddress(runtime: PackageRuntime, path: string, componentId: string, through: readonly string[]): Promise<string> {
  if (through.includes(path)) {
    throw new Error(`Package '${runtime.packageName}' imports its own modules in a cycle: ${[...through, path].join(" → ")}`);
  }
  const resources = ensureResources(runtime);
  let address = resources.modules.get(path);
  if (!address) {
    address = rewriteModule(runtime, path, componentId, [...through, path]).catch((error: unknown) => {
      if (resources.modules.get(path) === address) resources.modules.delete(path);
      throw error;
    });
    resources.modules.set(path, address);
  }
  return address;
}

function scopePrelude(token: string): string {
  return `@scope ([${COMPONENT_PACKAGE_SCOPE_ATTR}="${token}"]) to ([${COMPONENT_PACKAGE_ROOT_ATTR}], [data-panel-instance])`;
}

async function rewriteStylesheet(
  runtime: PackageRuntime,
  path: string,
  componentId: string,
  through: readonly string[],
): Promise<string> {
  if (through.includes(path)) {
    throw new Error(`Package '${runtime.packageName}' imports its own styles in a cycle: ${[...through, path].join(" → ")}`);
  }
  const source = await readPackageText(runtime, path, componentId);
  const references = packageStylesheetReferences(source, path);
  const replacements = await Promise.all(references.map(async (reference) => {
    if (reference.path === null) return { reference, replacement: reference.value };
    const replacement = reference.kind === "import"
      ? await rewrittenStylesheetUrl(runtime, reference.path, componentId, [...through, path])
      : await packageAssetUrl(runtime, reference.path, componentId, reference.value);
    return { reference, replacement };
  }));
  return scopedStylesheetSource(runtime.scopeToken, source, replacements);
}

function scopedStylesheetSource(
  token: string,
  source: string,
  replacements: readonly { reference: CssAssetReference; replacement: string }[],
): string {
  const imports: string[] = [];
  let body = "";
  let cursor = 0;
  for (const { reference, replacement } of replacements) {
    if (reference.kind === "import") {
      body += source.slice(cursor, reference.start);
      const statement = source.slice(reference.start, reference.end);
      const valueStart = reference.valueStart - reference.start;
      const valueEnd = reference.valueEnd - reference.start;
      imports.push(statement.slice(0, valueStart) + replacement + statement.slice(valueEnd));
      cursor = reference.end;
    } else {
      body += source.slice(cursor, reference.valueStart) + replacement;
      cursor = reference.valueEnd;
    }
  }
  body += source.slice(cursor);
  const scoped = `${scopePrelude(token)} {\n${body}\n}`;
  return imports.length ? `${imports.join("\n")}\n${scoped}` : scoped;
}

function rewrittenStylesheetUrl(
  runtime: PackageRuntime,
  path: string,
  componentId: string,
  through: readonly string[],
): Promise<string> {
  if (through.includes(path)) {
    throw new Error(`Package '${runtime.packageName}' imports its own styles in a cycle: ${[...through, path].join(" → ")}`);
  }
  return managedBlobUrl(runtime, `css:${path}`, "text/css", async () => {
    const rewritten = await rewriteStylesheet(runtime, path, componentId, through);
    return new Blob([rewritten], { type: "text/css" });
  });
}

function validatePackageStyle(css: string): void {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(css);
  for (const rule of sheet.cssRules) {
    if (rule.type === CSSRule.IMPORT_RULE) continue;
    if (!(rule instanceof CSSScopeRule)) throw new Error("A component package's CSS reaches outside its component scope");
  }
}

/**
 * Adds a package sheet before the document's host sheets. Constructed sheets cannot carry `@import`, so this is a
 * host-owned style element rather than an adopted sheet; package sheets stay ahead of both the host theme and the
 * panel's adopted override sheets in the cascade.
 */
function adoptPackageStyle(css: string): () => void {
  validatePackageStyle(css);
  const element = document.createElement("style");
  element.dataset.componentPackageStyle = "";
  element.textContent = css;
  // Keep the release's style array order while still putting package sheets before the host and panel sheets.
  const previousPackageSheet = [...document.head.querySelectorAll<HTMLStyleElement>("style[data-component-package-style]")].at(-1);
  if (previousPackageSheet) previousPackageSheet.after(element);
  else document.head.prepend(element);
  let disposed = false;
  return () => {
    if (disposed) return;
    disposed = true;
    element.remove();
  };
}

function ensurePackageStyles(runtime: PackageRuntime, componentId: string): Promise<() => void> {
  const styles = runtime.release.styles ?? [];
  if (!styles.length) return Promise.resolve(() => undefined);
  const resources = ensureResources(runtime);
  if (!resources.styles) {
    resources.styles = (async () => {
      const sources = await Promise.all(styles.map(async path => rewriteStylesheet(runtime, path, componentId, [])));
      const disposers = sources.map(adoptPackageStyle);
      return () => {
        for (const dispose of disposers) dispose();
      };
    })().catch((error: unknown) => {
      if (resources.styles) resources.styles = undefined;
      throw error;
    });
  }
  return resources.styles;
}

function forwardedSlots(slots: Slots): Record<string, (...args: unknown[]) => unknown> {
  const forwarded: Record<string, (...args: unknown[]) => unknown> = {};
  for (const name of Object.keys(slots)) {
    const slot = slots[name];
    if (typeof slot === "function") forwarded[name] = (...args) => slot(...args);
  }
  return forwarded;
}

/** Wraps the package export in a display-transparent root that owns its style scope token and resource lease. */
function wrapPackageComponent(
  component: Component,
  runtime: PackageRuntime,
  declaration: ComponentPackageComponent,
  componentId: string,
): Component {
  const propNames = [...new Set([...declaredComponentProps(component), ...declaration.ports.props.map(({ name }) => name)])];
  return defineComponent({
    name: `ComponentPackageScope(${runtime.packageName})`,
    inheritAttrs: false,
    props: propNames,
    setup(props, { attrs, slots, expose }) {
      provide(componentPackageScopeKey, runtime.scopeToken);
      const release = acquireRuntime(runtime);
      onBeforeUnmount(release);
      // A member hidden long enough releases the release's managed URLs and sheets. Shown again through a cached
      // definition, it reloads that export before drawing rather than reviving revoked blob URLs.
      const current = shallowRef<{ component: Component } | null>(runtime.resources ? { component } : null);
      const reloadFailed = shallowRef(false);
      const unavailable = unavailableTemplateComponent(componentId);
      if (!current.value && !runtime.invalidated.value) {
        void loadPackageExport(runtime, declaration, componentId).then((reloaded) => {
          current.value = { component: reloaded };
        }).catch(() => {
          // A hidden member whose reload fails says so in its own place rather than drawing bytes whose managed URLs were reclaimed.
          reloadFailed.value = true;
        });
      }
      const inner = shallowRef<Record<PropertyKey, unknown> | null>(null);
      expose(new Proxy({}, {
        get: (_target, property) => inner.value?.[property],
        has: (_target, property) => inner.value != null && property in inner.value,
      }));
      return () => runtime.invalidated.value ? [] : h("span", {
        [COMPONENT_PACKAGE_SCOPE_ATTR]: runtime.scopeToken,
        [COMPONENT_PACKAGE_ROOT_ATTR]: "",
        style: "display: contents",
      }, current.value ? [
        h(current.value.component, { ...props, ...attrs, ref: inner }, forwardedSlots(slots)),
      ] : reloadFailed.value ? [h(unavailable)] : []);
    },
  });
}

async function loadPackageExport(
  runtime: PackageRuntime,
  declaration: ComponentPackageComponent,
  componentId: string,
): Promise<Component> {
  const release = acquireRuntime(runtime);
  try {
    const entryPath = runtime.release.entries[declaration.module];
    if (!entryPath) throw new Error(`Package '${runtime.packageName}' has no entry for module '${declaration.module}'`);
    const modulePromise = (async () => (await import(/* @vite-ignore */ await moduleAddress(runtime, entryPath, componentId, []))) as Record<string, unknown>)();
    const [module] = await Promise.all([modulePromise, ensurePackageStyles(runtime, componentId)]);
    const component = module[declaration.exportName];
    if (!component) throw new Error(`Package '${runtime.packageName}' module '${declaration.module}' has no export '${declaration.exportName}'`);
    return component as Component;
  } finally {
    release();
  }
}

async function loadDeclaredComponent(
  runtime: PackageRuntime,
  declaration: ComponentPackageComponent,
  componentId: string,
): Promise<Component> {
  return wrapPackageComponent(await loadPackageExport(runtime, declaration, componentId), runtime, declaration, componentId);
}

function declarationOf(runtime: PackageRuntime, componentId: string): ComponentPackageComponent | undefined {
  return runtime.release.components.find(component => installedId(runtime.state, component.componentId) === componentId);
}

/**
 * Starts a fresh release check for a new panel use while keeping in-flight and same-digest artifact reuse.
 * Resolution metadata is the only way the runtime can learn a replacement digest; modules, blob URLs and sheets remain
 * keyed by the digest that answer returns, so a same-release repeat does not read or rewrite the release's files again.
 */
export function revalidateComponentPackageReleases(): void {
  ensurePackageAuthScope();
  for (const state of packageStates.values()) {
    for (const [id] of state.members) {
      if (!state.pending.has(id)) state.members.delete(id);
    }
  }
}

/** Loads installed package components together: resolution is batched by package, and module/style/resource work runs in parallel. */
export async function packageComponents(
  componentIds: readonly string[],
  reader: ComponentPackageReader,
): Promise<ReadonlyMap<string, Component>> {
  const unique = [...new Set(componentIds)];
  const loaded = new Map<string, Component>();
  if (!unique.length) return loaded;
  const scopeKey = ensurePackageAuthScope();
  const groups = new Map<string, string[]>();
  for (const id of unique) {
    const reference = parseComponentReference(id);
    if (reference.source !== "platform-package" && reference.source !== "domain-package") {
      throw new Error(`Component '${id}' is not a component package member`);
    }
    const ids = groups.get(reference.packageRef) ?? [];
    ids.push(id);
    groups.set(reference.packageRef, ids);
  }

  const runtimes = new Map<string, PackageRuntime>();
  await Promise.all([...groups].map(async ([packageRef, ids]) => {
    const resolved = await resolveMemberRuntimes(stateFor(scopeKey, packageRef), ids, reader);
    ids.forEach((id, index) => runtimes.set(id, resolved[index]!));
  }));

  await Promise.all(unique.map(async (id) => {
    const runtime = runtimes.get(id)!;
    const declaration = declarationOf(runtime, id);
    if (!declaration) {
      throw new Error(`Package '${runtime.packageName}' ${runtime.release.version} declares no approved component '${id}'; it declares ${runtime.release.components.map(({ componentId: local }) => installedId(runtime.state, local)).join(", ")}`);
    }
    const cacheKey = `${runtime.key} ${id}`;
    let loading = loadedPackageComponents.get(cacheKey);
    if (!loading) {
      loading = loadDeclaredComponent(runtime, declaration, id).catch((error: unknown) => {
        if (loadedPackageComponents.get(cacheKey) === loading) loadedPackageComponents.delete(cacheKey);
        throw error;
      });
      loadedPackageComponents.set(cacheKey, loading);
    }
    loaded.set(id, await loading);
  }));
  return loaded;
}

/** The component an installed package's current release declares under `componentId`, loaded with its scoped styles. */
export async function packageComponent(componentId: string, reader: ComponentPackageReader): Promise<Component> {
  return (await packageComponents([componentId], reader)).get(componentId)!;
}
