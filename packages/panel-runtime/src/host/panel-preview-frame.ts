import * as Vue from "vue";
import { createMemoryHistory, createRouter, useRoute, type Router } from "vue-router";
import { provideGlobalConfig } from "element-plus";
import type { DisplayLoad } from "@ontomato/contracts/agent-presentation";
import type { PageContext } from "@ontomato/contracts/page-context";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import {
  appCandidatePanelSourceSchema,
  panelAddressState,
  panelUsePath,
  type AppCandidatePanelSource,
} from "@ontomato/contracts/panel-host";
import type { PanelThemeOverrides } from "@ontomato/contracts/panel-manifest";
import {
  isApplicationPanelUse,
  type ApplicationEntryMenu,
  type ApplicationMenuEntry,
  type ApplicationOpenResponse,
} from "@ontomato/contracts/product-panels";
import type { AppPreviewSelectionItem, PanelPreviewMountHandle, PanelPreviewRequest } from "../direct";
import PanelHost from "./PanelHost.vue";
import type { PanelHostLabels } from "./panel-instance";
import { nodeApiGet } from "@ontomato/platform-core";
import { workbenchI18n, workbenchLanguage } from "@ontomato/platform-core/i18n";
import { getPanelRuntimeHost, type ApplicationPreviewFrameHostPort } from "../host-ports";
import { appCandidatePanelHost } from "./panel-host";

export interface ApplicationPreviewFrameTarget {
  readonly kind: "application";
  readonly appId: string;
  readonly revision: string;
  readonly address: string;
  readonly activeUse: ApplicationMenuEntry;
  readonly uses: readonly ApplicationMenuEntry[];
  readonly menu: ApplicationEntryMenu;
  readonly framePanelId: string;
  readonly theme?: PanelThemeOverrides;
  readonly entryCandidate: AppCandidatePanelSource;
  readonly frameCandidate: AppCandidatePanelSource;
}

function previewSelection(selection: PageContext["selection"]): AppPreviewSelectionItem[] {
  return selection.map(item => ({
    objectType: item.kind === "child-object" && "collection" in item ? item.collection : item.kind,
    primaryKey: item.id,
    ...(item.label !== undefined ? { label: item.label } : {}),
  }));
}

const CandidateEntryHost = Vue.defineComponent({
  name: "ApplicationPreviewCandidateEntryHost",
  props: {
    appId: { type: String, required: true },
    revision: { type: String, required: true },
    uses: { type: Array as Vue.PropType<readonly ApplicationMenuEntry[]>, required: true },
    initialUse: { type: Object as Vue.PropType<ApplicationMenuEntry>, required: true },
    initialCandidate: { type: Object as Vue.PropType<AppCandidatePanelSource>, required: true },
    router: { type: Object as Vue.PropType<Router>, required: true },
    labels: { type: Object as Vue.PropType<PanelHostLabels>, required: true },
    language: { type: Object as Vue.PropType<{ locale: string; fallback: string }>, required: true },
    onContext: { type: Function as Vue.PropType<(context: PageContext) => void>, required: true },
    onLoaded: { type: Function as Vue.PropType<(load: DisplayLoad) => void>, required: true },
    framePort: { type: Object as Vue.PropType<ApplicationPreviewFrameHostPort>, required: true },
  },
  setup(props) {
    const route = useRoute();
    const frameHost = Vue.inject(props.framePort.hostKey, null);
    const active = Vue.shallowRef<{
      key: string;
      use: Extract<ApplicationMenuEntry, { panelId: string }>;
      port: ReturnType<typeof appCandidatePanelHost>;
    } | null>(null);
    const loading = Vue.ref(true);
    let initialUnused = true;
    let sequence = 0;

    const activeUse = Vue.computed(() =>
      props.uses.find(use => panelUsePath(use.path) === route.path) ?? props.initialUse,
    );
    const frameState = Vue.computed(() => frameHost?.frameState.value ?? {});

    async function candidateFor(use: Extract<ApplicationMenuEntry, { panelId: string }>) {
      if (initialUnused && use.id === props.initialUse.id) {
        initialUnused = false;
        return props.initialCandidate;
      }
      const query = new URLSearchParams({ ref: props.revision, entryId: use.id });
      const descriptor = await nodeApiGet(
        `/product-panels/preview/app/${encodeURIComponent(props.appId)}?${query}`,
      ) as { kind?: string; candidate?: unknown };
      if (descriptor.kind !== "panel") throw new Error("Application preview no longer resolves to a panel candidate");
      return appCandidatePanelSourceSchema.parse(descriptor.candidate);
    }

    Vue.watch(activeUse, (use) => {
      const run = ++sequence;
      if (!isApplicationPanelUse(use)) {
        active.value = null;
        loading.value = false;
        return;
      }
      loading.value = true;
      void candidateFor(use).then(candidate => {
        if (run !== sequence) return;
        active.value = {
          key: `${use.id}:${run}`,
          use,
          port: appCandidatePanelHost(candidate, use.pageKey, { router: props.router }),
        };
        loading.value = false;
      }).catch(error => {
        if (run !== sequence) return;
        active.value = null;
        loading.value = false;
        props.onLoaded({ status: "error", error });
      });
    }, { immediate: true, flush: "sync" });

    return () => {
      const use = activeUse.value;
      if (!isApplicationPanelUse(use)) {
        return Vue.h("div", { class: "app-preview-frame-unavailable", role: "status" },
          workbenchI18n().global.t("platform.appPreview.conversationUnavailable"));
      }
      if (!active.value || active.value.use.id !== use.id) {
        return loading.value ? Vue.h(props.framePort.loadingPlaceholder, { label: workbenchI18n().global.t("common.loading") }) : null;
      }
      const current = active.value;
      const address = route.fullPath;
      return Vue.h(PanelHost, {
        key: current.key,
        port: current.port,
        address,
        initial: panelAddressState(address),
        label: localizedApplicationText(use.names, props.language.locale) ?? use.id,
        labels: props.labels,
        language: props.language,
        wired: Object.keys(use.inputs ?? {}),
        entryInputs: props.framePort.entryInputs(use, frameState.value),
        frameState: frameState.value,
        historyBack: false,
        onContext: props.onContext,
        "onDisplay-loaded": props.onLoaded,
        "onDisplay-address"(input: { address?: string }) {
          if (input.address && input.address !== route.fullPath) void props.router.replace(input.address);
        },
      });
    };
  },
});

/**
 * Mounts an application candidate as the real application frame around its working-tree entry panels.
 * The memory router belongs to this mount alone: menu and panel navigation never touch the outer page address.
 */
export async function mountApplicationPreviewFrame(
  target: ApplicationPreviewFrameTarget,
  request: PanelPreviewRequest,
): Promise<PanelPreviewMountHandle> {
  const i18n = workbenchI18n();
  const { global } = i18n;
  const language = workbenchLanguage();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ name: "ApplicationPreviewEntry", path: "/:pathMatch(.*)*", component: { render: () => null } }],
  });
  await router.replace(target.activeUse.path);
  await router.isReady();

  const framePort = appCandidatePanelHost(target.frameCandidate, "application-frame", { router });
  const title = localizedApplicationText(target.menu.names, global.locale.value) ?? target.appId;
  let latestSelection: AppPreviewSelectionItem[] = [];

  const labels = Vue.computed<PanelHostLabels>(() => ({
    notStarted: global.t("platform.panelNotStarted"),
    failures: {
      fileUnavailable: global.t("platform.panelFileUnavailable", { file: "{file}" }),
      scriptThrew: global.t("platform.panelScriptThrew"),
      scriptRejected: global.t("platform.panelScriptRejected"),
    },
    error: {
      genericMessage: global.t("platform.errorGenericFallback"),
      codeLabel: global.t("platform.errorCodeLabel"),
      correlationIdLabel: global.t("platform.errorCorrelationIdLabel"),
      showDetails: global.t("platform.errorShowDetails"),
      hideDetails: global.t("platform.errorHideDetails"),
      copyDetails: global.t("platform.errorCopyDetails"),
      copied: global.t("platform.errorDetailsCopied"),
    },
    content: { styleOutside: global.t("platform.panelStyleOutside") },
    refresh: global.t("common.refresh"),
  }));
  const panelLanguage = Vue.computed(() => ({
    locale: global.locale.value,
    fallback: String(global.fallbackLocale.value),
  }));

  function pageAddress(use: ApplicationMenuEntry) {
    return `/app-preview/${encodeURIComponent(target.appId)}/${encodeURIComponent(target.revision)}/${encodeURIComponent(use.id)}`;
  }

  const Root = Vue.defineComponent({
    name: "PlatformApplicationPreviewFrameMount",
    setup() {
      const route = useRoute();
      const activeUse = Vue.computed(() =>
        target.uses.find(use => panelUsePath(use.path) === route.path) ?? target.activeUse,
      );
      const openedEntry = Vue.computed<ApplicationOpenResponse>(() => ({
        applicationId: target.appId,
        use: activeUse.value,
        framePanelId: target.framePanelId,
        ...(target.theme ? { theme: target.theme } : {}),
        menu: target.menu,
        allowStandalone: true,
        frame: null,
        content: null,
      }));
  const frameHostPort = getPanelRuntimeHost().applicationPreviewFrame;
  if (!frameHostPort) {
    throw new Error("Application preview frame host port is not configured");
  }
  const frame = Vue.computed(() => ({
        applicationId: target.appId,
        framePanelId: target.framePanelId,
        title,
        groups: null,
        activePageId: route.path,
        singleEntry: target.menu.singleEntry,
      }));

      Vue.watch(activeUse, (use, previous) => {
        if (use.id !== previous?.id) latestSelection = [];
        request.onContextChange({ page: pageAddress(use), selection: latestSelection });
      }, { immediate: true });

      function reportContext(context: PageContext) {
        latestSelection = previewSelection(context.selection);
        request.onContextChange({ page: pageAddress(activeUse.value), selection: latestSelection });
      }
      function reportLoaded(load: DisplayLoad) {
        if (load.status === "error") {
          request.onStatusChange?.({ status: "error", message: load.error?.message || global.t("platform.appPreview.errorTitle") });
        }
      }

      return () => Vue.h(frameHostPort.component, {
        frame: frame.value,
        openedEntry: openedEntry.value,
        framePort,
        disableConversations: true,
      }, {
        default: () => Vue.h(CandidateEntryHost, {
          appId: target.appId,
          revision: target.revision,
          uses: target.uses,
          initialUse: target.activeUse,
          initialCandidate: target.entryCandidate,
          router,
          labels: labels.value,
          language: panelLanguage.value,
          onContext: reportContext,
          onLoaded: reportLoaded,
          framePort: frameHostPort,
        }),
      });
    },
  });

  const hostEl = document.createElement("div");
  hostEl.className = "platform-app-preview-frame-mount";
  hostEl.style.display = "flex";
  hostEl.style.flexDirection = "column";
  hostEl.style.flex = "1 1 auto";
  hostEl.style.height = "100%";
  hostEl.style.minHeight = "0";
  hostEl.style.minWidth = "0";
  hostEl.style.width = "100%";
  request.container.replaceChildren(hostEl);

  const app = Vue.createApp(Root);
  app.use(router);
  app.use(i18n);
  provideGlobalConfig(Vue.computed(() => ({ locale: language.elementLocale(global.locale.value) })), app, true);
  app.mount(hostEl);

  let disposed = false;
  return {
    dispose() {
      if (disposed) return;
      disposed = true;
      app.unmount();
      if (hostEl.parentElement === request.container) request.container.removeChild(hostEl);
    },
  };
}
