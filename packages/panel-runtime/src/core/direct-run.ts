import { createApp, h, provide, type App, type Component } from "vue";
import { ID_INJECTION_KEY } from "element-plus/es/hooks/use-id/index.mjs";
import { parseComponentReference } from "@ontomato/contracts/component-reference";
import type { PanelTemplateComponents } from "@ontomato/contracts/domain-component-runtime";
import { isPanelMountCancelledError, PanelMountCancelledError } from "./direct-host";
import * as panelEntry from "../panel-entry";
import { getPanelSdkCatalog } from "../sdk-catalog";
import { panelContextKey } from "./context";
import { directPanelContext, isReadOnlyOmittedComponent } from "./direct";
import { localDraftStoreKey } from "./local-drafts";
import { mountDirectPanel, type DirectPanelMount, type DirectPanelMountOptions } from "./direct-mount";
import DirectProjection, { directMountKey } from "./direct-projection";
import type { PanelComponent, PanelMount } from "./panel-api";
import { prepareTemplateComponents } from "./template-components";
import { componentPackageReader } from "./platform-requests";
import { revalidateComponentPackageReleases } from "./component-packages";
import { unavailableTemplateComponent } from "./unavailable-template-component";

/*
 * A panel written with code, run in the platform's own document (big main's ruling, 2026-11-20): reviewed code runs
 * directly, and every panel runs this way. The author writes
 * `panel.html`'s template and `panel.mjs`, which mounts its component with `mountPanel` — and the module runs here on the
 * platform's own Vue and SDK: the instance, its reads (through Node's `/read`), a person's operations, drafts and the
 * conversation entry are a directly rendered panel's, not a second copy.
 *
 * Each run is one evaluation of the panel's module, whose `@ontomato/sdk/panel` the host resolves to this run's own
 * module: the SDK's panel API, with `mountPanel` mounting into this run's element and `<Projection>` drawing this run's
 * members. Nothing of a run is global, so the same panel twice on a page, or two panels at once, keep their own state.
 */

/** What the host gives one run of a panel's module, and how it receives the run once the module mounted. */
export interface DirectPanelComponentPort extends DirectPanelMountOptions {
  /** The element in the platform's document the panel's component mounts into. */
  element: HTMLElement;
  /** The panel's HTML (the inside of its `#app`): the root template of a component that carries none. */
  template: string;
  /** The platform's own words and Element Plus's configuration, which the members' components read. */
  install(app: App): void;
  /** The run, once the module mounted: the host drives it as a directly rendered panel; disposing it unmounts. */
  mounted(mount: DirectPanelMount): void;
}

/** One run's `@ontomato/sdk/panel`: the SDK's panel API, with `mountPanel` and `<Projection>` bound to this run. */
export type DirectPanelModuleExports = Omit<typeof panelEntry, "mountPanel" | "Projection"> & {
  mountPanel(component: PanelComponent): Promise<PanelMount>;
  Projection: typeof DirectProjection;
};

export function panelModuleFor(port: DirectPanelComponentPort): DirectPanelModuleExports {
  let mounted = false;
  return {
    ...panelEntry,
    Projection: DirectProjection,
    async mountPanel(component) {
      if (mounted) throw new Error("A panel's module mounts its component once");
      mounted = true;
      return await mountDirectPanelComponent(component, port);
    },
  };
}

export { isPanelMountCancelledError, PanelMountCancelledError };

// Keep panel IDs apart from Element Plus defaults and the Manager's IDs.
let nextPopperPrefix = 100000;

function assertMountHostsConnected(overlayRoot: HTMLElement | undefined, popperRoot: HTMLElement | undefined): void {
  if ((overlayRoot && !overlayRoot.isConnected) || (popperRoot && !popperRoot.isConnected)) {
    throw new PanelMountCancelledError();
  }
}

type TemplateComponentRegistration = PanelTemplateComponents[string];

/** The approved runtime registration for a template component ID, refused when the key or package reference does not match it. */
function templateComponentRegistration(componentId: string, registration: TemplateComponentRegistration | undefined): TemplateComponentRegistration | undefined {
  if (!registration || registration.componentId !== componentId) return undefined;
  const reference = parseComponentReference(componentId);
  if ("packageRef" in registration) {
    return (reference.source === "platform-package" || reference.source === "domain-package") && reference.packageRef === registration.packageRef
      ? registration
      : undefined;
  }
  return reference.source === "domain-component" ? registration : undefined;
}

const ReadOnlyOmittedControl: Component = {
  name: "ReadOnlyOmittedControl",
  render: () => null,
};

function templateBaseComponents(
  baseComponents: Readonly<Record<string, () => Promise<Component>>>,
  readOnly?: boolean,
): Readonly<Record<string, () => Promise<Component>>> {
  if (!readOnly) return baseComponents;
  return Object.fromEntries(
    Object.entries(baseComponents).map(([name, load]) => [
      name,
      isReadOnlyOmittedComponent(name) ? () => Promise.resolve(ReadOnlyOmittedControl) : load,
    ]),
  );
}

/** Loads one approved `manifest.components` member; a missing key is not even read. */
async function loadTemplateComponent(localName: string, componentId: string, port: DirectPanelComponentPort): Promise<Component> {
  const registration = templateComponentRegistration(componentId, port.panelDomainComponents?.[componentId]);
  if (!registration) return unavailableTemplateComponent(localName);
  try {
    const component = "packageRef" in registration
      ? await getPanelSdkCatalog().componentFor(componentId, port.componentPackageReader ?? componentPackageReader(port.requests))
      : await port.loadDomainComponent?.(registration);
    if (!component) throw new Error(`Panel component '${localName}' ('${componentId}') has no runtime`);
    return component;
  } catch (reason: unknown) {
    return unavailableTemplateComponent(localName, reason instanceof Error ? reason.message : String(reason));
  }
}

/** Mounts a panel's component into the host's element, as the run of a directly rendered panel. */
async function mountDirectPanelComponent(component: PanelComponent, port: DirectPanelComponentPort): Promise<PanelMount> {
  // A newly used panel checks the release selected now; simultaneous members still share that one batched resolution,
  // and an unchanged digest reuses the release's already rewritten modules, resources and styles. A nested panel belongs
  // to the use whose outer mount already started that check, so it does not split the package's batch again.
  if (!port.memberPath?.length) revalidateComponentPackageReleases();
  const overlayRoot = port.run.overlayRoot;
  const popperRoot = port.run.windowOverlayRoot ?? port.run.overlayRoot;
  assertMountHostsConnected(overlayRoot, popperRoot);
  // Vue takes the panel's HTML for its root, as a frame takes its document's `#app`.
  const root = typeof component !== "function" && !component.render && !component.template
    ? { ...component, template: port.template }
    : component;
  const declaredDomainComponents = Object.entries(port.manifest.components ?? {});
  const sdkCatalog = getPanelSdkCatalog();
  const [installTemplateComponents, loadedDomainComponents] = await Promise.all([
    prepareTemplateComponents(
      typeof root === "function" ? undefined : root.template,
      templateBaseComponents(sdkCatalog.baseComponents, port.readOnly),
      sdkCatalog.elementComponents,
    ),
    Promise.all(declaredDomainComponents.map(async ([localName, componentId]) =>
      [localName, await loadTemplateComponent(localName, componentId, port)] as const,
    )),
    port.preloadComponentIds?.length ? sdkCatalog.preloadCatalogueComponents(port.preloadComponentIds) : Promise.resolve(),
  ]);
  assertMountHostsConnected(overlayRoot, popperRoot);
  const mount = mountDirectPanel(port);
  const context = directPanelContext(mount.instance);
  const app = createApp({
    setup: () => {
      provide(panelContextKey, context);
      provide(directMountKey, mount);
      if (mount.instance.localDrafts) provide(localDraftStoreKey, mount.instance.localDrafts);
      return () => [
        h(root),
        mount.instance.secretDeliveries.value.length ? h(sdkCatalog.secretDeliveryDialog, {
          deliveries: mount.instance.secretDeliveries.value,
          onClose: mount.instance.clearSecretDeliveries,
        }) : null,
      ];
    },
  });
  // The one global a panel's HTML and module need, as in a frame: `<Projection slot="…"/>`.
  // eslint-disable-next-line vue/multi-word-component-names
  app.component("Projection", DirectProjection);
  // Register author-declared template/slot components from `manifest.components`.
  for (const [localName, loadedComponent] of loadedDomainComponents) {
    app.component(localName, loadedComponent);
  }
  // The panel's own words, as its HTML reads them: `{{ t("settings.title") }}`. The platform's words stay `$t`.
  app.config.globalProperties.t = context.t;
  // Read-only outputs published by projection members (`outputs.list?.filteredCount`, `outputs.form?.label`, etc.).
  app.config.globalProperties.outputs = mount.instance.outputs;
  app.config.errorHandler = port.run.failed;
  installTemplateComponents(app);
  port.install(app);
  let popperContainer: HTMLElement | undefined;
  if (popperRoot) {
    const prefix = nextPopperPrefix++;
    popperContainer = popperRoot.ownerDocument.createElement("div");
    popperContainer.id = `el-popper-container-${prefix}`;
    popperRoot.append(popperContainer);
    app.provide(ID_INJECTION_KEY, { prefix, current: 0 });
  }
  app.mount(port.element);
  port.mounted({
    ...mount,
    dispose() {
      app.unmount();
      popperContainer?.remove();
      mount.dispose();
    },
  });
  return {
    context,
    get appContext(): never {
      throw new Error("A panel run in the platform's document has no hosted-application platform context");
    },
  };
}
