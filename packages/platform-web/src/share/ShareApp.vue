<script setup lang="ts">
import { computed, markRaw, onMounted, provide, ref, shallowRef, watch, watchEffect } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { ElButton } from "element-plus";
import { Clock, Link2Off } from "lucide-vue-next";
import type { DisplayLoad, DisplayPageAddressInput } from "@ontomato/contracts/agent-presentation";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import {
  applicationPanelAddress,
  panelAddressState,
  panelUsePath,
  parseApplicationPanelAddress,
} from "@ontomato/contracts/panel-host";
import {
  isApplicationPanelUse,
  type ApplicationEntryMenu,
  type ApplicationPanelUse,
  type CurrentApplicationEntry,
} from "@ontomato/contracts/product-panels";
import { DataState } from "@ontomato/foundation-ui/data-state";
import { useAppTheme } from "@ontomato/foundation-ui/theme";
import {
  PanelHost,
  panelOverlayContainerKey,
  platformCurrentUserKey,
  sharedPanelHost,
  useDataStateLabels,
  type ApplicationShareOpen,
  type DirectPanelRun,
  type PanelHostLabels,
  type PanelHostPort,
} from "@ontomato/panel-runtime";
import { ApiRequestError } from "@ontomato/platform-core";
import { useTheme } from "@ontomato/platform-core/composables/useTheme";
import { PageLoadingPlaceholder } from "@ontomato/platform-shell";
import { frameAddressState, type FrameState } from "../application-frame-context";
import { panelEntryInputs } from "../panel-entries";
import type { ShareClientTransport, ShareFatalKind } from "./share-api";

const props = defineProps<{
  transport: ShareClientTransport;
  hasToken: boolean;
  fatalState: ShareFatalKind | null;
  onApplicationOpened: (scope: { applicationId: string; entryPaths: readonly string[] }) => void;
}>();

const emit = defineEmits<{
  "update:fatalState": [state: ShareFatalKind | null];
}>();

const route = useRoute();
const router = useRouter();
const { t, locale, fallbackLocale } = useI18n();
const { isDark } = useTheme();
const dataStateLabels = useDataStateLabels();

const language = computed(() => ({
  locale: locale.value,
  fallback: String(fallbackLocale.value),
}));

const panelLabels = computed<PanelHostLabels>(() => ({
  notStarted: t("platform.panelNotStarted"),
  failures: {
    fileUnavailable: t("platform.panelFileUnavailable", { file: "{file}" }),
    scriptThrew: t("platform.panelScriptThrew"),
    scriptRejected: t("platform.panelScriptRejected"),
  },
  error: {
    genericMessage: t("platform.errorGenericFallback"),
    codeLabel: t("platform.errorCodeLabel"),
    correlationIdLabel: t("platform.errorCorrelationIdLabel"),
    showDetails: t("platform.errorShowDetails"),
    hideDetails: t("platform.errorHideDetails"),
    copyDetails: t("platform.errorCopyDetails"),
    copied: t("platform.errorDetailsCopied"),
  },
  content: { styleOutside: t("platform.panelStyleOutside") },
  refresh: t("common.refresh"),
}));

const themeMode = computed<"light" | "dark">(() => (isDark.value ? "dark" : "light"));
const appBody = ref<HTMLElement | null>(null);
const currentOpen = shallowRef<ApplicationShareOpen | null>(null);
useAppTheme(appBody, () => currentOpen.value?.theme, () => themeMode.value);
provide(panelOverlayContainerKey, appBody);
provide(platformCurrentUserKey, computed(() => null));

const initialLoading = ref(true);
const initialError = shallowRef<PlatformErrorBody | null>(null);
const entryLoading = ref(false);
const entryDenied = ref<string | null>(null);
const entryError = shallowRef<PlatformErrorBody | null>(null);

const frameFailed = ref(false);
const frameSurfaceReady = ref(true);
const frameStateLive = ref<FrameState>({});
const holder = ref<HTMLElement | null>(null);
const slotRoot = ref<HTMLElement | null>(null);

let framePortCache: { key: string; port: PanelHostPort } | null = null;
let contentPortCache: { key: string; port: PanelHostPort } | null = null;
let openSeq = 0;
let suppressRoutePath: string | null = null;

function notifyScope(opened: ApplicationShareOpen) {
  const entryPaths = opened.menu.panelUses
    .filter(isApplicationPanelUse)
    .map(use => panelUsePath(use.path));
  if (isApplicationPanelUse(opened.use)) {
    entryPaths.push(panelUsePath(opened.use.path));
  }
  props.onApplicationOpened({
    applicationId: opened.applicationId,
    entryPaths,
  });
  const title = localizedApplicationText(opened.menu.names, locale.value);
  if (title) document.title = title;
}

async function openInitial() {
  if (!props.hasToken) {
    emit("update:fatalState", "unavailable");
    initialLoading.value = false;
    return;
  }
  const seq = ++openSeq;
  initialLoading.value = true;
  initialError.value = null;
  entryDenied.value = null;
  entryError.value = null;
  emit("update:fatalState", null);
  try {
    const opened = await props.transport.openAddress();
    if (seq !== openSeq) return;
    currentOpen.value = opened;
    notifyScope(opened);
    const startAddress = opened.startAddress ?? panelUsePath(opened.use.path);
    suppressRoutePath = panelUsePath(startAddress.split("?")[0]!);
    if (route.fullPath !== startAddress) {
      await router.replace(startAddress);
    }
  } catch (error) {
    if (seq !== openSeq) return;
    if (props.fatalState) return;
    if (error instanceof ApiRequestError && (error.status === 401 || error.status === 403 || error.status === 404)) {
      emit("update:fatalState", "unavailable");
      return;
    }
    initialError.value = platformErrorBodyFromCaught(error, "SHARE_OPEN_FAILED");
  } finally {
    if (seq === openSeq) initialLoading.value = false;
  }
}

async function openRouteEntry(address: string) {
  const seq = ++openSeq;
  entryLoading.value = true;
  entryDenied.value = null;
  entryError.value = null;
  try {
    const opened = await props.transport.openAddress(address);
    if (seq !== openSeq) return;
    currentOpen.value = opened;
    notifyScope(opened);
  } catch (error) {
    if (seq !== openSeq) return;
    if (props.fatalState) return;
    if (error instanceof ApiRequestError && error.status === 403) {
      entryDenied.value = error.message || t("platform.pageAccessDenied");
      return;
    }
    entryError.value = platformErrorBodyFromCaught(error, "SHARE_ENTRY_FAILED");
  } finally {
    if (seq === openSeq) entryLoading.value = false;
  }
}

onMounted(() => {
  void openInitial();
});

watch(
  () => route.path,
  (nextPath) => {
    if (!currentOpen.value || props.fatalState) return;
    const normalized = panelUsePath(nextPath);
    if (suppressRoutePath && suppressRoutePath === normalized) {
      suppressRoutePath = null;
      return;
    }
    if (panelUsePath(currentOpen.value.use.path) === normalized && !entryDenied.value && !entryError.value) {
      return;
    }
    void openRouteEntry(route.fullPath);
  },
);

const activeUse = computed<ApplicationPanelUse | null>(() => {
  const use = currentOpen.value?.use;
  return use && isApplicationPanelUse(use) ? use : null;
});

const frameKey = computed(() => {
  const opened = currentOpen.value;
  return opened?.framePanelId && opened.frame ? `${opened.applicationId}:${opened.framePanelId}` : "";
});

const framePort = computed<PanelHostPort | null>(() => {
  const opened = currentOpen.value;
  const use = activeUse.value;
  const key = frameKey.value;
  if (!opened || !use || !opened.frame || !key) return null;
  if (framePortCache?.key === key) return framePortCache.port;
  const created = sharedPanelHost({
    transport: props.transport,
    applicationId: opened.applicationId,
    use,
    sourceKind: "frame",
    initialPanel: opened.frame,
    router,
  });
  framePortCache = { key, port: markRaw(created) };
  return framePortCache.port;
});

const contentKey = computed(() => {
  const opened = currentOpen.value;
  const use = activeUse.value;
  return opened && use && opened.content ? `${opened.applicationId}:${use.id}` : "";
});

const contentPort = computed<PanelHostPort | null>(() => {
  const opened = currentOpen.value;
  const use = activeUse.value;
  const key = contentKey.value;
  if (!opened || !use || !opened.content || !key) return null;
  if (contentPortCache?.key === key) return contentPortCache.port;
  const created = sharedPanelHost({
    transport: props.transport,
    applicationId: opened.applicationId,
    use,
    sourceKind: "registered",
    initialPanel: opened.content,
    router,
  });
  contentPortCache = { key, port: markRaw(created) };
  return contentPortCache.port;
});

const appTitle = computed(() => {
  const opened = currentOpen.value;
  if (!opened) return "";
  return localizedApplicationText(opened.menu.names, locale.value) ?? opened.applicationId;
});

const entryMenu = computed<ApplicationEntryMenu>(() => {
  const opened = currentOpen.value;
  if (!opened) return { singleEntry: true, groups: [], panelUses: [] };
  // Filter to panel entries only: frame-conversation and native entries are unavailable in guest share view.
  const panelUses = opened.menu.panelUses.filter(isApplicationPanelUse);
  return {
    ...opened.menu,
    panelUses,
  };
});

const currentEntryValue = computed<CurrentApplicationEntry>(() => {
  const opened = currentOpen.value;
  const use = activeUse.value;
  return {
    applicationId: opened?.applicationId ?? "",
    useId: use?.id ?? "",
    pageKey: use?.pageKey ?? "",
    ...(use ? { panelId: use.panelId, kind: "panel" as const } : {}),
    path: panelUsePath(route.path),
  };
});

const frameState = computed<FrameState>(() => {
  const opened = currentOpen.value;
  if (!opened?.frame) return {};
  const parsed = frameAddressState(route.fullPath, opened.frame.panel.manifest);
  const base = { ...parsed.defaults, ...frameStateLive.value };
  return parsed.hasSegment ? { ...base, ...parsed.named } : base;
});

const parsedRoute = computed(() => parseApplicationPanelAddress(route.fullPath));
const contentPath = computed(() => panelUsePath(parsedRoute.value.path));
const contentState = computed(() => parsedRoute.value.state);
const contentEntryInputs = computed(() =>
  activeUse.value ? panelEntryInputs(activeUse.value, frameState.value) : undefined,
);

function restoreSlot() {
  const el = slotRoot.value;
  if (el && holder.value && el.parentElement !== holder.value) {
    holder.value.appendChild(el);
  }
}

watch(frameKey, (nextKey, prevKey) => {
  if (framePortCache && framePortCache.key !== nextKey) framePortCache = null;
  frameFailed.value = false;
  frameSurfaceReady.value = true;
  frameStateLive.value = {};
  if (nextKey !== prevKey) restoreSlot();
}, { flush: "sync" });

const currentEntry: NonNullable<DirectPanelRun["currentEntry"]> = {
  entry: currentEntryValue,
  menu: entryMenu,
  hostMenu: computed(() => null),
  place(element) {
    const placedKey = frameKey.value;
    const stop = watchEffect(() => {
      const el = slotRoot.value;
      if (el && frameKey.value === placedKey && !frameFailed.value && el.parentElement !== element) {
        element.appendChild(el);
      }
    });
    return {
      dispose() {
        stop();
        const el = slotRoot.value;
        if (el && holder.value && el.parentElement === element) {
          holder.value.appendChild(el);
        }
      },
    };
  },
};

function onFrameLoaded(load: DisplayLoad) {
  if (load.status === "ready") {
    frameFailed.value = false;
  } else if (load.status === "error") {
    frameFailed.value = true;
    restoreSlot();
  }
}

function reportFrameAddress(input: DisplayPageAddressInput) {
  const reported = panelAddressState(input.address) as FrameState;
  const { path, state, query } = parseApplicationPanelAddress(route.fullPath);
  const next = applicationPanelAddress(path, { frame: reported, state, query });
  if (next !== route.fullPath) void router.replace(next);
}

function reportContentAddress(input: DisplayPageAddressInput) {
  const reported = panelAddressState(input.address);
  const { path, frame, query } = parseApplicationPanelAddress(route.fullPath);
  const next = applicationPanelAddress(path, { frame, state: reported, query });
  if (next !== route.fullPath) void router.replace(next);
}

function retryFatal() {
  if (currentOpen.value) {
    emit("update:fatalState", null);
    void openRouteEntry(route.fullPath);
  } else {
    void openInitial();
  }
}

function retryEntry() {
  void openRouteEntry(route.fullPath);
}

const frameActive = computed(() => Boolean(frameKey.value && framePort.value && !frameFailed.value));
</script>

<template>
  <div ref="appBody" class="share-app-shell">
    <section
      v-if="fatalState === 'unavailable'"
      class="share-status-screen"
      role="alert"
      data-share-status="unavailable"
    >
      <Link2Off class="share-status-icon" :size="40" aria-hidden="true" />
      <p class="share-status-message">{{ t("share.unavailable") }}</p>
    </section>

    <section
      v-else-if="fatalState === 'rate-limited'"
      class="share-status-screen"
      role="alert"
      data-share-status="rate-limited"
    >
      <Clock class="share-status-icon" :size="40" aria-hidden="true" />
      <p class="share-status-message">{{ t("share.rateLimited") }}</p>
      <ElButton type="primary" @click="retryFatal">{{ t("common.retry") }}</ElButton>
    </section>

    <section
      v-else-if="initialError"
      class="share-status-screen"
      role="alert"
      data-share-status="error"
    >
      <DataState :result="{ status: 'error', error: initialError, retry: openInitial }" :labels="dataStateLabels" fill />
    </section>

    <PageLoadingPlaceholder
      v-else-if="initialLoading"
      :label="t('common.loading')"
    />

    <div v-else class="share-app-body">
      <PanelHost
        v-if="frameActive && framePort"
        v-show="frameSurfaceReady"
        :key="frameKey"
        class="share-frame-panel"
        :port="framePort"
        :address="contentPath"
        :initial="frameState"
        :label="appTitle"
        :language="language"
        :labels="panelLabels"
        :current-entry="currentEntry"
        :current-user="null"
        :history-back="false"
        @display-address="reportFrameAddress"
        @display-state="frameStateLive = $event as FrameState"
        @display-loaded="onFrameLoaded"
        @surface-ready="frameSurfaceReady = $event"
      />
      <PageLoadingPlaceholder
        v-if="frameActive && !frameSurfaceReady"
        :label="t('common.loading')"
      />
      <div ref="holder" class="share-content-holder" :hidden="frameActive && frameSurfaceReady">
        <div ref="slotRoot" class="share-content-slot">
          <DataState
            v-if="entryDenied"
            :result="{ status: 'forbidden', reason: entryDenied }"
            :labels="dataStateLabels"
            fill
          />
          <DataState
            v-else-if="entryError"
            :result="{ status: 'error', error: entryError, retry: retryEntry }"
            :labels="dataStateLabels"
            fill
          />
          <PageLoadingPlaceholder
            v-else-if="entryLoading"
            :label="t('common.loading')"
          />
          <PanelHost
            v-else-if="contentPort"
            :key="contentKey"
            class="share-content-panel"
            :port="contentPort"
            :address="contentPath"
            :initial="contentState"
            :entry-inputs="contentEntryInputs"
            :frame-state="frameState"
            :label="appTitle"
            :language="language"
            :labels="panelLabels"
            :current-user="null"
            @display-address="reportContentAddress"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.share-app-shell {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100vh;
  height: 100dvh;
  overflow: hidden;
  background: var(--shell-workspace-bg, var(--el-bg-color));
  color: var(--el-text-color-primary);
  font-family: var(--font-sans, inherit);
  font-size: var(--text-base);
  line-height: var(--leading-base);
}

.share-status-screen {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--spacing-md);
  padding: var(--spacing-xl);
  text-align: center;
}

.share-status-icon {
  color: var(--el-text-color-placeholder);
}

.share-status-message {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-base);
}

.share-app-body {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.share-frame-panel,
.share-content-panel {
  flex: 1;
  min-width: 0;
  min-height: 0;
}

.share-content-holder {
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
}

.share-content-holder[hidden] {
  display: none;
}

.share-content-slot {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  width: 100%;
  height: 100%;
}
</style>
