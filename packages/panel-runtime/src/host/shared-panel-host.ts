import * as Vue from "vue";
import { provideGlobalConfig } from "element-plus";
import type { Router } from "vue-router";
import {
  applicationShareReadPaths,
  type ApplicationSharedPanel,
} from "@ontomato/contracts/application-share-links";
import type { ComponentPackageResponse, ResolvedDomainPackage } from "@ontomato/contracts/component-packages";
import { parseComponentPackageRef } from "@ontomato/contracts/component-reference";
import type { DomainPackageAssetRequest } from "@ontomato/contracts/domain-component-packages";
import type { PanelTemplateComponents } from "@ontomato/contracts/domain-component-runtime";
import {
  PANEL_READ_BATCH_MAX,
  type DirectPanelHostSource,
  type PanelHostSource,
  type ProductPanelNestedReadRequest,
  type ProductPanelNestedReadResponse,
  type ProductPanelReadRequest,
  type ProductPanelReadResponse,
} from "@ontomato/contracts/panel-host";
import type { PanelManifest, PanelMemberPath } from "@ontomato/contracts/panel-manifest";
import { panelModuleSpecifiers } from "@ontomato/contracts/panel-module";
import type {
  ApplicationOpenResponse,
  ApplicationPanelUse,
  BundledPanelProjection,
  ProductPanelResponse,
  ProductProjectionRenderResponse,
} from "@ontomato/contracts/product-panels";
import type { PanelDefinitionSnapshot } from "@ontomato/contracts/product-subscriptions";
import { applyTheme, composeThemes } from "@ontomato/foundation-ui/theme";
import { ApiRequestError } from "@ontomato/platform-core";
import { workbenchI18n, workbenchLanguage } from "@ontomato/platform-core/i18n";
import type { ComponentPackageReader } from "../core/component-packages";
import {
  memberComponentId,
  panelModuleFor,
  PanelMemberUnavailable,
  preloadCatalogueComponents,
  type DirectPanelMount as PanelRunMount,
  type DirectPanelMountOptions,
  type PlatformRequests,
} from "../direct";
import { getPanelRuntimeHost } from "../host-ports";
import { resolvePanelAssets } from "./application-assets";
import { loadDomainComponent } from "./domain-component";
import { adoptPanelStyle, scopedPanelStyle } from "./panel-content";
import {
  codedPanelTarget,
  createPanelOverlayRoot,
  newPanelInstanceName,
  type CodedPanelTarget,
  type DirectPanelRun,
  type PanelHostPort,
} from "./panel-instance";
import { createPanelLiveReadObserver } from "./panel-live-reads";
import { runPanelModule, useTemplateCompiler } from "./panel-module";

export type ApplicationShareOpen = Omit<ApplicationOpenResponse, "pageSkillContext"> & {
  startAddress?: string;
};

export interface SharePanelTransport {
  open(query: { applicationId: string; useId: string }): Promise<ApplicationShareOpen>;
  read(request: ProductPanelReadRequest): Promise<ProductPanelReadResponse>;
  readBatch(reads: readonly ProductPanelReadRequest[]): Promise<{ results: ProductPanelReadResponse[] }>;
  nested(request: ProductPanelNestedReadRequest): Promise<ProductPanelNestedReadResponse>;
  liveReads(path: string, init: RequestInit): Promise<Response>;
  asset(request: { panel: ApplicationSharedPanel; path: string; digest: string }): Promise<Blob>;
  readPlatformPackage(request: { panel: ApplicationSharedPanel; name: string; componentIds: readonly string[] }): Promise<ComponentPackageResponse>;
  resolvePackage(request: { panel: ApplicationSharedPanel; componentIds: string[] }): Promise<{ packages: ResolvedDomainPackage[] }>;
  packageAsset(request: { panel: ApplicationSharedPanel; componentId: string; digest: string; path: string }): Promise<Blob>;
}

export interface SharedPanelHostOptions {
  transport: SharePanelTransport;
  applicationId: string;
  use: ApplicationPanelUse;
  sourceKind: "registered" | "frame";
  initialPanel: ProductPanelResponse;
  router?: Router;
}

type SharedReadSource = { kind: "registered" | "frame"; applicationId: string; useId: string };
type OwnSharedPanelOptions = Omit<DirectPanelMountOptions, "nested">;

interface PendingSharedRead {
  request: ProductPanelReadRequest;
  independent?: true;
  resolve: (result: ProductPanelReadResponse) => void;
  reject: (error: unknown) => void;
}

const DOMAIN_RESOLVE_BATCH_MAX = 200;

const sharedQueues = new WeakMap<
  SharePanelTransport,
  (request: ProductPanelReadRequest, independent?: true) => Promise<ProductPanelReadResponse>
>();

const sharedLiveObservers = new WeakMap<
  SharePanelTransport,
  ReturnType<typeof createPanelLiveReadObserver>
>();

function sharedReadBatchKey(request: ProductPanelReadRequest): string {
  const { source } = request;
  const identity = source.kind === "registered" || source.kind === "frame"
    ? [source.kind, source.applicationId, source.useId]
    : [source.kind];
  const supplement = "dataName" in request && request.dataName === "supplement";
  return JSON.stringify([...identity, supplement]);
}

function sharedReadQueueFor(transport: SharePanelTransport) {
  let enqueue = sharedQueues.get(transport);
  if (enqueue) return enqueue;
  const pending: PendingSharedRead[] = [];

  async function sendChunk(chunk: PendingSharedRead[]) {
    if (chunk.length === 1) {
      const [item] = chunk;
      item.resolve(await transport.read(item.request));
      return;
    }
    const { results } = await transport.readBatch(chunk.map(item => item.request));
    if (results.length !== chunk.length) {
      throw new Error("Panel read batch response count does not match the request");
    }
    chunk.forEach((item, index) => item.resolve(results[index]!));
  }

  function flush() {
    const reads = pending.splice(0);
    const buckets = new Map<string, PendingSharedRead[]>();
    const independent: PendingSharedRead[][] = [];
    for (const item of reads) {
      if (item.independent) {
        independent.push([item]);
        continue;
      }
      const key = sharedReadBatchKey(item.request);
      const bucket = buckets.get(key);
      if (bucket) bucket.push(item);
      else buckets.set(key, [item]);
    }
    for (const bucket of [...buckets.values(), ...independent]) {
      for (let offset = 0; offset < bucket.length; offset += PANEL_READ_BATCH_MAX) {
        const chunk = bucket.slice(offset, offset + PANEL_READ_BATCH_MAX);
        void sendChunk(chunk).catch(error => {
          for (const item of chunk) item.reject(error);
        });
      }
    }
  }

  enqueue = (request: ProductPanelReadRequest, independent?: true) =>
    new Promise<ProductPanelReadResponse>((resolve, reject) => {
      pending.push({ request, independent, resolve, reject });
      if (pending.length === 1) queueMicrotask(flush);
    });
  sharedQueues.set(transport, enqueue);
  return enqueue;
}

function sharedLiveObserverFor(transport: SharePanelTransport) {
  let observer = sharedLiveObservers.get(transport);
  if (!observer) {
    observer = createPanelLiveReadObserver({
      path: applicationShareReadPaths.live,
      request: (path, init) => transport.liveReads(path, init),
    });
    sharedLiveObservers.set(transport, observer);
  }
  return observer;
}

const blockedDirectRequests: PlatformRequests = {
  request: () => Promise.reject(new Error("Direct platform requests are unavailable on shared links")),
};

function sharedComponentPackageReader(
  transport: SharePanelTransport,
  panelTarget: ApplicationSharedPanel,
): ComponentPackageReader {
  return {
    async resolve(packageRef, componentIds) {
      const { scope, name } = parseComponentPackageRef(packageRef);
      if (scope === "platform") {
        return transport.readPlatformPackage({ panel: panelTarget, name, componentIds });
      }
      const chunks: string[][] = [];
      for (let offset = 0; offset < componentIds.length; offset += DOMAIN_RESOLVE_BATCH_MAX) {
        chunks.push(componentIds.slice(offset, offset + DOMAIN_RESOLVE_BATCH_MAX));
      }
      const answers = await Promise.all(
        chunks.map(ids => transport.resolvePackage({ panel: panelTarget, componentIds: ids })),
      );
      const matches = answers.flatMap(answer => answer.packages).filter(release => release.name === name);
      if (!matches.length) throw new Error(`Domain component package '${name}' is unavailable`);
      const [first] = matches;
      if (matches.some(release => release.digest !== first!.digest || release.version !== first!.version)) {
        throw new Error(`Domain component package '${name}' changed while it was being resolved`);
      }
      const components = new Map(first!.components.map(component => [component.componentId, component]));
      const entries: Record<string, string> = { ...first!.entries };
      for (const release of matches.slice(1)) {
        for (const component of release.components) components.set(component.componentId, component);
        Object.assign(entries, release.entries);
      }
      return { ...first!, components: [...components.values()] as ResolvedDomainPackage["components"], entries };
    },
    asset(request: DomainPackageAssetRequest) {
      return transport.packageAsset({ panel: panelTarget, ...request });
    },
  };
}

function readBundledProjection(
  projections: Readonly<Record<string, BundledPanelProjection>> | undefined,
  id: string,
): Promise<ProductProjectionRenderResponse> {
  const entry = projections?.[id];
  if (!entry) return Promise.reject(new PanelMemberUnavailable(404, `Projection ${id} is unavailable`));
  if (entry.status === "unavailable") {
    return Promise.reject(new PanelMemberUnavailable(entry.httpStatus, entry.message));
  }
  return Promise.resolve({
    projection: entry.projection,
    ...(entry.domainComponent ? { domainComponent: entry.domainComponent } : {}),
  });
}

function panelProjectionComponentIds(
  manifest: PanelManifest,
  bundled?: Readonly<Record<string, BundledPanelProjection>>,
): string[] {
  const ids = new Set<string>();
  for (const member of Object.values(manifest.members)) {
    if (!("projectionId" in member.target)) continue;
    const entry = bundled?.[member.target.projectionId];
    if (entry?.status === "ready") ids.add(memberComponentId(entry.projection));
  }
  return [...ids];
}

function resolvedSegment(segment: ProductPanelNestedReadRequest["memberPath"][number], panelId: string): PanelMemberPath[number] {
  const { selection } = segment;
  if (selection && "stateValue" in selection && !("target" in selection)) {
    return { ...segment, selection: { stateValue: selection.stateValue, target: { panelId } } };
  }
  return segment as PanelMemberPath[number];
}

async function mountSharedCoded(
  options: DirectPanelMountOptions,
  target: CodedPanelTarget,
  module?: string,
): Promise<PanelRunMount> {
  const { global } = workbenchI18n();
  const language = workbenchLanguage();
  await useTemplateCompiler();
  let mounted: PanelRunMount | undefined;
  const panelSdk = panelModuleFor({
    ...options,
    loadDomainComponent,
    element: target.element,
    template: target.template,
    install(app) {
      app.use(workbenchI18n());
      provideGlobalConfig(Vue.computed(() => ({ locale: language.elementLocale(global.locale.value) })), app, true);
    },
    mounted: mount => (mounted = mount),
  });
  if (!module || !module.trim()) {
    await panelSdk.mountPanel({});
  } else {
    const exported = await runPanelModule(module, {
      [panelModuleSpecifiers.vue]: Vue as unknown as Record<string, unknown>,
      [panelModuleSpecifiers.sdk]: panelSdk,
    });
    if (!mounted && exported.default && (typeof exported.default === "object" || typeof exported.default === "function")) {
      await panelSdk.mountPanel(exported.default as Parameters<typeof panelSdk.mountPanel>[0]);
    }
  }
  if (!mounted) throw new Error("The panel's module did not mount its component");
  return mounted;
}

function withSharedNested(
  options: OwnSharedPanelOptions,
  transport: SharePanelTransport,
  source: SharedReadSource,
): DirectPanelMountOptions {
  return {
    ...options,
    nested: (memberPath, run) => mountSharedNested(options, transport, source, memberPath, run),
  };
}

async function mountSharedNested(
  outer: OwnSharedPanelOptions,
  transport: SharePanelTransport,
  source: SharedReadSource,
  memberPath: ProductPanelNestedReadRequest["memberPath"],
  run: DirectPanelRun,
): Promise<{ element: HTMLElement; mount: PanelRunMount }> {
  const path: ProductPanelNestedReadRequest["memberPath"] = [
    ...(outer.memberPath ?? []),
    ...memberPath,
  ] as ProductPanelNestedReadRequest["memberPath"];
  const answer = await transport.nested({ source, memberPath: path }).catch((failure: unknown) => {
    if (failure instanceof ApiRequestError && (failure.status === 403 || failure.status === 404)) {
      throw new PanelMemberUnavailable(failure.status, failure.message);
    }
    throw failure;
  });
  const { panel, domainComponents, projections, applicationAssets, assetApplicationId } = answer;
  const prefix = path.slice(0, -1) as PanelMemberPath;
  const tail = resolvedSegment(path.at(-1)!, panel.id);
  const placedAt: [PanelMemberPath[number], ...PanelMemberPath[number][]] = prefix.length
    ? [prefix[0]!, ...prefix.slice(1), tail]
    : [tail];
  const panelTarget: ApplicationSharedPanel = { source, memberPath: placedAt };
  const instance = newPanelInstanceName();
  const preparedAssets = await resolvePanelAssets(panel.content, {
    kind: "registered",
    applicationId: source.applicationId,
    useId: source.useId,
    ...(assetApplicationId ? { assetApplicationId } : {}),
    ...(applicationAssets ? { manifest: applicationAssets } : {}),
    nested: { sourceKind: source.kind, memberPath: placedAt },
    fetchAsset: (assetPath, entry) => transport.asset({ panel: panelTarget, path: assetPath, digest: entry.digest }),
  });
  let dropStyle: (() => void) | undefined;
  let dropTheme: (() => void) | undefined;
  let overlay: ReturnType<typeof createPanelOverlayRoot> | undefined;
  try {
    const { element, template, css } = codedPanelTarget(preparedAssets.html);
    const combinedCss = [css, preparedAssets.style].filter(Boolean).join("\n");
    const hostElement = document.createElement("div");
    hostElement.className = "panel-host-direct";
    hostElement.dataset.panelInstance = instance;
    const codedElement = document.createElement("div");
    codedElement.className = "panel-host-coded";
    codedElement.append(element);
    hostElement.append(codedElement);
    dropStyle = combinedCss ? adoptPanelStyle(scopedPanelStyle(combinedCss, instance)) : undefined;
    dropTheme = applyTheme(hostElement, () => composeThemes(panel.theme, run.theme), () => getPanelRuntimeHost().themeMode());
    const shown = () => outer.run.shown?.() ?? true;
    const nestedContainer = outer.run.overlayContainer ?? (
      outer.run.overlayRoot && outer.run.overlayRoot.parentElement && outer.run.overlayRoot.parentElement !== document.body
        ? () => outer.run.overlayRoot?.parentElement ?? null
        : undefined
    );
    overlay = createPanelOverlayRoot(instance, shown, nestedContainer);
    const mount = await mountSharedCoded(
      withSharedNested({
        ...outer,
        readProjection: (id) => readBundledProjection(projections, id),
        componentPackageReader: sharedComponentPackageReader(transport, panelTarget),
        manifest: panel.manifest,
        messages: panel.content.messages ?? {},
        run: {
          ...run,
          overlayRoot: overlay.element,
          windowOverlayRoot: overlay.windowElement,
          ...(nestedContainer ? { overlayContainer: nestedContainer } : {}),
          shown,
        },
        memberPath: placedAt,
        panelDomainComponents: domainComponents,
      }, transport, source),
      { element, template },
      panel.content.module,
    );
    return {
      element: hostElement,
      mount: {
        ...mount,
        dispose() {
          mount.dispose();
          overlay?.dispose();
          dropStyle?.();
          dropTheme?.();
          preparedAssets.dispose();
        },
      },
    };
  } catch (failure) {
    overlay?.dispose();
    dropStyle?.();
    dropTheme?.();
    preparedAssets.dispose();
    throw failure;
  }
}

function snapshotFromResponse(response: ProductPanelResponse): PanelDefinitionSnapshot {
  const projections: PanelDefinitionSnapshot["projections"] = [];
  for (const [id, entry] of Object.entries(response.projections ?? {})) {
    if (entry.status === "ready") {
      projections.push({ id, revision: entry.projection.revision });
    }
  }
  return {
    panel: { id: response.panel.id, revision: response.panel.revision },
    projections,
  };
}

/**
 * Read-only guest panel host for shared application links: renders the exact same panel runtime over `/api/shared/*`
 * without operations, conversations, personal state, local drafts, or ambient user identity.
 */
export function sharedPanelHost(
  options: SharedPanelHostOptions,
): PanelHostPort<Extract<PanelHostSource | DirectPanelHostSource, { kind: "registered" }>> {
  const { transport, applicationId, use, sourceKind, router } = options;
  const readSource: SharedReadSource = { kind: sourceKind, applicationId, useId: use.id };
  const panelTarget: ApplicationSharedPanel = { source: readSource };
  const enqueueRead = sharedReadQueueFor(transport);
  const observeLive = sharedLiveObserverFor(transport);

  let currentResponse: ProductPanelResponse | null = options.initialPanel;
  let pendingRefresh: ProductPanelResponse | null = null;
  let projections = options.initialPanel.projections;
  let domainComponents: PanelTemplateComponents | undefined = options.initialPanel.domainComponents;

  function adoptResponse(answer: ProductPanelResponse) {
    projections = answer.projections;
    domainComponents = answer.domainComponents;
    const componentIds = panelProjectionComponentIds(answer.panel.manifest, answer.projections);
    if (componentIds.length) void preloadCatalogueComponents(componentIds);
    return {
      panel: answer.panel,
      ...(answer.applicationAssets ? { applicationAssets: answer.applicationAssets } : {}),
      ...(answer.assetApplicationId ? { assetApplicationId: answer.assetApplicationId } : {}),
    };
  }

  async function refreshFromOpen(): Promise<ProductPanelResponse> {
    const opened = await transport.open({ applicationId, useId: use.id });
    const target = sourceKind === "frame" ? opened.frame : opened.content;
    if (!target) throw new Error("The shared panel is unavailable");
    return target;
  }

  return {
    async source() {
      void useTemplateCompiler().catch(() => undefined);
      const answer = currentResponse ?? await refreshFromOpen();
      currentResponse = null;
      const adopted = adoptResponse(answer);
      return {
        kind: "registered",
        applicationId,
        use,
        ...adopted,
      };
    },
    sourceReconciled: () => true,
    pageKey: use.pageKey,
    use: { applicationId, useId: use.id },
    prepareAssets: (source) => resolvePanelAssets(source.panel.content, {
      kind: "registered",
      applicationId: source.applicationId,
      useId: source.use.id,
      ...(source.assetApplicationId ? { assetApplicationId: source.assetApplicationId } : {}),
      ...(source.applicationAssets ? { manifest: source.applicationAssets } : {}),
      fetchAsset: (assetPath, entry) => transport.asset({ panel: panelTarget, path: assetPath, digest: entry.digest }),
    }),
    async panel() {
      const answer = pendingRefresh ?? await refreshFromOpen();
      pendingRefresh = null;
      return adoptResponse(answer);
    },
    coded: (source, run, target) => {
      const { global } = workbenchI18n();
      const hostPorts = getPanelRuntimeHost();
      const navRouter = router ?? hostPorts.router();
      return mountSharedCoded(
        withSharedNested({
          readOnly: true,
          manifest: source.panel.manifest,
          run,
          requests: blockedDirectRequests,
          readProjection: (id) => readBundledProjection(projections, id),
          componentPackageReader: sharedComponentPackageReader(transport, panelTarget),
          preloadComponentIds: panelProjectionComponentIds(source.panel.manifest, projections),
          ...(domainComponents ? { panelDomainComponents: domainComponents } : {}),
          use: null,
          read: (request, independent) => enqueueRead({ source: readSource, ...request }, independent),
          observe: (request, handlers) => observeLive({ source: readSource, ...request }, { ...handlers, reportError: run.failed }),
          confirmOperation: () => Promise.reject(new Error("Operations are unavailable on shared links")),
          expandPageComposer: () => Promise.reject(new Error("Conversations are unavailable on shared links")),
          navigate: hostPorts.createNavigator(navRouter),
          messages: source.panel.content.messages ?? {},
          locale: global.locale,
          defaultLocale: String(global.fallbackLocale.value),
          translate: (key, params) => global.t(key, params ?? {}),
          currentUser: () => null,
        }, transport, readSource),
        target,
        source.panel.content.module,
      );
    },
    async snapshot() {
      const refreshed = await refreshFromOpen();
      pendingRefresh = refreshed;
      return snapshotFromResponse(refreshed);
    },
    mode: { kind: "view" },
  };
}
