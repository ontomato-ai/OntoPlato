<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Copy, RefreshCw, Upload } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import { usePageActions } from "@ontomato/platform-shell";
import type {
  MarketDeploymentSourcesResponse,
  MarketInstallation,
  MarketInstallReceipt,
  MarketPluginRuntimeReport,
  MarketPostInstallGuidance,
  MarketUninstallReceipt,
} from "@ontomato/contracts/market";
import { PlatformHttpError, type MarketDeploymentCatalogItem } from "../api";
import { usePlatformAdminApi } from "../context";
import MarketActionDialogs from "../components/MarketActionDialogs.vue";
import MarketCatalogSection from "../components/MarketCatalogSection.vue";
import MarketInstalledSection from "../components/MarketInstalledSection.vue";
import {
  installationTitle,
  marketErrorMessage,
  pluginKeyForInstallation,
  type CatalogInstallTarget,
  type DeploymentMarketKind,
  type GuidanceOperation,
  type MarketSource,
} from "../components/market-format";

interface GuidanceNotice {
  key: string;
  operation: GuidanceOperation;
  instanceId: string;
  name: string;
  version: string;
  restartRequired: boolean;
  pluginKey?: string;
  guidance?: MarketPostInstallGuidance;
}

const { t } = useI18n();
const adminApi = usePlatformAdminApi();

const actionDialogsRef = ref<InstanceType<typeof MarketActionDialogs> | null>(null);
const sourcesLoading = ref(false);
const catalogLoading = ref(false);
const installationsLoading = ref(false);
const activeView = ref<"installable" | "installed">("installable");
const sources = ref<MarketDeploymentSourcesResponse | null>(null);
const catalogItems = ref<MarketDeploymentCatalogItem[]>([]);
const catalogDiagnostics = ref<string[]>([]);
const catalogCanChange = ref(false);
const installations = ref<MarketInstallation[]>([]);
const installationsCanChange = ref<boolean | null>(null);
const installationsUnavailable = ref(false);
const pluginRuntime = ref<MarketPluginRuntimeReport | null>(null);
const guidanceNotices = ref<GuidanceNotice[]>([]);
const catalogFilters = reactive({
  source: "all" as "all" | MarketSource,
  kind: "all" as "all" | DeploymentMarketKind,
  search: "",
});

const INSTALLATIONS_RECOVERY_DELAYS_MS = [2_000, 4_000, 8_000] as const;
let searchTimer: ReturnType<typeof setTimeout> | undefined;
let installationsRetryTimer: ReturnType<typeof setTimeout> | undefined;
let installationsRetryAttempt = 0;
let catalogRequestSerial = 0;
let installationsRequestSerial = 0;

const refreshLoading = computed(() =>
  activeView.value === "installed"
    ? installationsLoading.value
    : (sourcesLoading.value || catalogLoading.value || installationsLoading.value),
);

const effectiveInstallationsCanChange = computed(() =>
  installationsCanChange.value ?? (sources.value?.canChange === true),
);

usePageActions(() => ({
  actions: [
    {
      id: "market-file-install",
      label: t("superAdmin.market.installFromFile"),
      icon: Upload,
      primary: true,
      disabled: !effectiveInstallationsCanChange.value,
      onClick: () => actionDialogsRef.value?.openFileDialog("install"),
    },
    {
      id: "refresh",
      label: t("common.refresh"),
      icon: RefreshCw,
      loading: refreshLoading.value,
      onClick: () => void refreshAll(),
    },
  ],
}));

const marketCanChange = computed(() => catalogCanChange.value && effectiveInstallationsCanChange.value);
const showSourceFilter = computed(() => sources.value?.privateConfigured === true);
const diagnosticsLine = computed(() => catalogDiagnostics.value.join(" · "));
const platformCoreVersion = computed(() => sources.value?.platformCoreVersion ?? null);

watch(activeView, (view) => {
  if (view === "installed") {
    void loadInstallations().catch(showError);
  }
});

watch(() => [catalogFilters.source, catalogFilters.kind], () => {
  void loadCatalog().catch(showError);
});

watch(() => catalogFilters.search, () => {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => void loadCatalog().catch(showError), 300);
});

onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer);
  clearInstallationsRetry();
  catalogRequestSerial += 1;
  installationsRequestSerial += 1;
});

onMounted(() => {
  void refreshAll();
});

function showError(error: unknown): void {
  ElMessage.error(marketErrorMessage(error, t));
}

function guidanceOperationLabel(operation: GuidanceOperation): string {
  if (operation === "install") return t("superAdmin.market.install");
  if (operation === "upgrade") return t("superAdmin.market.upgrade");
  return t("superAdmin.market.uninstall");
}

function guidanceNoticeTitle(notice: GuidanceNotice): string {
  if (notice.guidance?.message) return notice.guidance.message;
  if (notice.restartRequired && notice.guidance?.restartService) {
    return t("superAdmin.market.guidanceRestartFallback", { service: notice.guidance.restartService });
  }
  if (notice.restartRequired) return t("superAdmin.market.guidanceRestartGeneric");
  return t("superAdmin.market.guidanceNoticeFallback");
}

function isSuperAdminVerifyPath(path: string | undefined): boolean {
  return path === "/super-admin" || path?.startsWith("/super-admin?") === true;
}

function addGuidanceNotices(notices: readonly GuidanceNotice[]): void {
  if (!notices.length) return;
  const keys = new Set(notices.map(notice => notice.key));
  const pluginKeys = new Set(notices.map(notice => notice.pluginKey).filter((key): key is string => Boolean(key)));
  guidanceNotices.value = [
    ...notices,
    ...guidanceNotices.value.filter(notice =>
      !keys.has(notice.key) && (!notice.pluginKey || !pluginKeys.has(notice.pluginKey)),
    ),
  ];
}

function clearGuidanceNoticesForPlugins(pluginKeys: readonly (string | undefined)[]): void {
  const keys = new Set(pluginKeys.filter((key): key is string => Boolean(key)));
  if (!keys.size) return;
  guidanceNotices.value = guidanceNotices.value.filter(notice => !notice.pluginKey || !keys.has(notice.pluginKey));
}

function captureApplyGuidance(receipts: readonly MarketInstallReceipt[], operation: GuidanceOperation): void {
  clearGuidanceNoticesForPlugins(receipts.map(receipt => pluginKeyForInstallation(receipt.installation)));
  addGuidanceNotices(receipts
    .filter(receipt => receipt.restartRequired || receipt.guidance)
    .map(receipt => {
      const pluginKey = pluginKeyForInstallation(receipt.installation);
      return {
        key: `${operation}:${receipt.installation.instanceId}`,
        operation,
        instanceId: receipt.installation.instanceId,
        name: installationTitle(receipt.installation),
        version: receipt.installation.version,
        restartRequired: receipt.restartRequired,
        ...(pluginKey ? { pluginKey } : {}),
        ...(receipt.guidance ? { guidance: receipt.guidance } : {}),
      };
    }));
}

function captureUninstallGuidance(receipt: MarketUninstallReceipt, installation: MarketInstallation): void {
  const pluginKey = pluginKeyForInstallation(installation);
  clearGuidanceNoticesForPlugins([pluginKey]);
  if (!receipt.restartRequired && !receipt.guidance) return;
  addGuidanceNotices([{
    key: `uninstall:${receipt.instanceId}`,
    operation: "uninstall",
    instanceId: receipt.instanceId,
    name: installationTitle(installation),
    version: installation.version,
    restartRequired: receipt.restartRequired,
    ...(pluginKey ? { pluginKey } : {}),
    ...(receipt.guidance ? { guidance: receipt.guidance } : {}),
  }]);
}

function dismissGuidanceNotice(key: string): void {
  guidanceNotices.value = guidanceNotices.value.filter(notice => notice.key !== key);
}

async function copyGuidanceSnippet(snippet: string | undefined): Promise<void> {
  if (!snippet) return;
  if (await copyText(snippet)) {
    ElMessage.success(t("common.copiedToClipboard"));
  } else {
    ElMessage.warning(t("common.copyFailedManual"));
  }
}

function reconcileGuidanceNoticesWithRuntime(): void {
  const report = pluginRuntime.value;
  if (!report) return;
  const factsByPlugin = new Map(report.plugins.map(fact => [`${fact.kind}:${fact.pluginId}`, fact]));
  guidanceNotices.value = guidanceNotices.value.filter(notice => {
    if (!notice.pluginKey || !notice.restartRequired) return true;
    const isEngine = notice.pluginKey.startsWith("execution-engine-adapter:");
    const readable = isEngine ? report.executionEngineReadable === true : report.readable === true;
    if (!readable) return true;
    const fact = factsByPlugin.get(notice.pluginKey);
    if (notice.operation === "uninstall") {
      return Boolean(fact && fact.instanceId === undefined && fact.pendingStatus === "pending_remove");
    }
    if (!fact) return true;
    return fact.pendingStatus === "pending_enable" || fact.pendingStatus === "pending_replace";
  });
}

function clearInstallationsRetry(): void {
  if (installationsRetryTimer) {
    clearTimeout(installationsRetryTimer);
    installationsRetryTimer = undefined;
  }
}

function isTransientInstallationsError(error: unknown): boolean {
  if (error instanceof PlatformHttpError) {
    return error.status === 502 || error.status === 503 || error.status === 504;
  }
  return error instanceof TypeError;
}

function scheduleInstallationsRecovery(): void {
  clearInstallationsRetry();
  if (installationsRetryAttempt >= INSTALLATIONS_RECOVERY_DELAYS_MS.length) return;
  const delay = INSTALLATIONS_RECOVERY_DELAYS_MS[installationsRetryAttempt]!;
  installationsRetryAttempt += 1;
  installationsRetryTimer = setTimeout(() => {
    installationsRetryTimer = undefined;
    void loadInstallations({ fromRetry: true });
  }, delay);
}

async function loadSources(): Promise<void> {
  sourcesLoading.value = true;
  try {
    sources.value = await adminApi.getMarketDeploymentSources();
  } finally {
    sourcesLoading.value = false;
  }
}

async function loadCatalog(): Promise<void> {
  const serial = ++catalogRequestSerial;
  catalogLoading.value = true;
  try {
    const result = await adminApi.getMarketDeploymentCatalog({
      source: catalogFilters.source,
      kind: catalogFilters.kind,
      search: catalogFilters.search,
    });
    if (serial !== catalogRequestSerial) return;
    catalogItems.value = result.items;
    catalogDiagnostics.value = result.diagnostics;
    catalogCanChange.value = result.canChange;
  } catch (error) {
    if (serial === catalogRequestSerial) throw error;
  } finally {
    if (serial === catalogRequestSerial) catalogLoading.value = false;
  }
}

async function loadInstallations(options: { fromRetry?: boolean } = {}): Promise<void> {
  clearInstallationsRetry();
  if (!options.fromRetry) installationsRetryAttempt = 0;
  const serial = ++installationsRequestSerial;
  const showSpinner = !options.fromRetry || installations.value.length === 0;
  if (showSpinner) installationsLoading.value = true;
  try {
    const result = await adminApi.getMarketDeploymentInstallations();
    if (serial !== installationsRequestSerial) return;
    const degraded = result.installations === null || result.pluginRuntime?.readable === false;
    installationsUnavailable.value = degraded;
    installations.value = result.installations ?? [];
    installationsCanChange.value = result.canChange;
    pluginRuntime.value = result.pluginRuntime ?? null;
    reconcileGuidanceNoticesWithRuntime();
    if (degraded) {
      scheduleInstallationsRecovery();
    } else {
      installationsRetryAttempt = 0;
    }
  } catch (error) {
    if (serial === installationsRequestSerial) {
      if (installations.value.length === 0) installationsUnavailable.value = true;
      if (isTransientInstallationsError(error)) scheduleInstallationsRecovery();
      if (!options.fromRetry) throw error;
    }
  } finally {
    if (serial === installationsRequestSerial && showSpinner) installationsLoading.value = false;
  }
}

async function refreshAll(): Promise<void> {
  const results = await Promise.allSettled([loadSources(), loadCatalog(), loadInstallations()]);
  const failure = results.find(result => result.status === "rejected");
  if (failure && failure.status === "rejected") showError(failure.reason);
}

async function refreshAfterMutation(): Promise<void> {
  const results = await Promise.allSettled([loadCatalog(), loadInstallations()]);
  const failure = results.find(result => result.status === "rejected");
  if (failure && failure.status === "rejected") showError(failure.reason);
}

function handleRequestInstall(target: CatalogInstallTarget): void {
  void actionDialogsRef.value?.openSourceInstall(target);
}

function handleApplied(receipts: readonly MarketInstallReceipt[], operation: GuidanceOperation): void {
  captureApplyGuidance(receipts, operation);
  void refreshAfterMutation();
}

function handleUninstalled(receipt: MarketUninstallReceipt, installation: MarketInstallation): void {
  captureUninstallGuidance(receipt, installation);
  void refreshAfterMutation();
}

function handlePartialFailure(completed: readonly MarketInstallReceipt[], operation?: GuidanceOperation): void {
  if (operation) captureApplyGuidance(completed, operation);
  void refreshAfterMutation();
}
</script>

<template>
  <section class="admin-card super-admin-market" data-test="super-admin-market">
    <div v-if="guidanceNotices.length" class="market-guidance-list" data-test="post-install-guidance">
      <el-alert
        v-for="notice in guidanceNotices"
        :key="notice.key"
        class="market-guidance-alert"
        :type="notice.restartRequired ? 'warning' : 'info'"
        show-icon
        closable
        @close="dismissGuidanceNotice(notice.key)"
      >
        <template #title>{{ guidanceNoticeTitle(notice) }}</template>
        <div class="guidance-body">
          <div class="guidance-package">
            <strong>{{ guidanceOperationLabel(notice.operation) }}</strong>
            <span>{{ notice.name }} {{ notice.version }}</span>
          </div>
          <dl class="guidance-facts">
            <div v-if="notice.guidance?.restartService">
              <dt>{{ t("superAdmin.market.guidanceRestartService") }}</dt>
              <dd>{{ notice.guidance.restartService }}</dd>
            </div>
            <div v-if="notice.guidance?.configFile">
              <dt>{{ t("superAdmin.market.guidanceConfigFile") }}</dt>
              <dd class="mono-value">{{ notice.guidance.configFile }}</dd>
            </div>
            <div v-if="notice.guidance?.settingsPath">
              <dt>{{ t("superAdmin.market.guidanceSettingsPath") }}</dt>
              <dd>{{ notice.guidance.settingsPath }}</dd>
            </div>
          </dl>
          <p v-if="notice.guidance?.restartHint" class="guidance-note">{{ notice.guidance.restartHint }}</p>
          <div v-if="notice.guidance?.envVars?.length" class="guidance-env">
            <span>{{ t("superAdmin.market.guidanceEnvVars") }}</span>
            <el-tag v-for="name in notice.guidance.envVars" :key="name" size="small" effect="plain">{{ name }}</el-tag>
          </div>
          <section v-if="notice.guidance?.steps?.length" class="guidance-steps">
            <h4>{{ t("superAdmin.market.guidanceSteps") }}</h4>
            <ol>
              <li v-for="(step, index) in notice.guidance.steps" :key="`${notice.key}-step-${index}`">{{ step }}</li>
            </ol>
          </section>
          <section v-if="notice.guidance?.configSnippet" class="guidance-config">
            <div class="guidance-config-head">
              <strong>{{ t("superAdmin.market.guidanceExampleConfig") }}</strong>
              <el-button
                link
                type="primary"
                size="small"
                :icon="Copy"
                :aria-label="t('superAdmin.market.guidanceCopyConfig')"
                @click="copyGuidanceSnippet(notice.guidance?.configSnippet)"
              >
                {{ t("superAdmin.market.guidanceCopyConfig") }}
              </el-button>
            </div>
            <details>
              <summary>{{ t("superAdmin.market.guidanceShowExample") }}</summary>
              <pre>{{ notice.guidance.configSnippet }}</pre>
            </details>
          </section>
          <RouterLink
            v-if="isSuperAdminVerifyPath(notice.guidance?.verifyPath)"
            class="guidance-verify-link"
            :to="notice.guidance?.verifyPath ?? ''"
          >
            {{ t("superAdmin.market.guidanceVerify") }}
          </RouterLink>
          <span v-else-if="notice.guidance?.verifyPath" class="guidance-verify-text">
            {{ t("superAdmin.market.guidanceVerifyManual", { path: notice.guidance.verifyPath }) }}
          </span>
        </div>
      </el-alert>
    </div>

    <el-tabs v-model="activeView" class="market-tabs">
      <el-tab-pane :label="t('superAdmin.market.installable')" name="installable">
        <MarketCatalogSection
          v-model:source-filter="catalogFilters.source"
          v-model:kind-filter="catalogFilters.kind"
          v-model:search="catalogFilters.search"
          :items="catalogItems"
          :loading="catalogLoading"
          :diagnostics-line="diagnosticsLine"
          :show-source-filter="showSourceFilter"
          :market-can-change="marketCanChange"
          :platform-core-version="platformCoreVersion"
          @request-install="handleRequestInstall"
        />
      </el-tab-pane>

      <el-tab-pane :label="t('superAdmin.market.installedTab')" name="installed">
        <MarketInstalledSection
          :installations="installations"
          :plugin-runtime="pluginRuntime"
          :loading="installationsLoading"
          :market-can-change="effectiveInstallationsCanChange"
          :installations-unavailable="installationsUnavailable"
          @upgrade-online="actionDialogsRef?.openUpgradeDialog($event)"
          @upgrade-file="actionDialogsRef?.openFileDialog('upgrade', $event)"
          @uninstall="actionDialogsRef?.openUninstallDialog($event)"
        />
      </el-tab-pane>
    </el-tabs>
  </section>

  <MarketActionDialogs
    ref="actionDialogsRef"
    @applied="handleApplied"
    @uninstalled="handleUninstalled"
    @partial-failure="handlePartialFailure"
  />
</template>

<style scoped>
.super-admin-market {
  min-height: 420px;
}

.market-tabs :deep(.el-tabs__header) {
  margin-bottom: 14px;
}

.mono-value {
  font-family: var(--el-font-family-monospace, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 12px;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
  max-width: 100%;
}

.market-guidance-list {
  display: grid;
  gap: 10px;
  margin-bottom: 12px;
}

.market-guidance-alert :deep(.el-alert__content) {
  flex: 1;
  min-width: 0;
}

.market-guidance-alert :deep(.el-alert__title) {
  display: block;
  padding-right: 28px;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.guidance-body {
  display: grid;
  gap: 10px;
  margin-top: 6px;
  color: var(--el-text-color-regular);
}

.guidance-package {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.guidance-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  margin: 0;
}

.guidance-facts dt {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.guidance-facts dd {
  margin: 2px 0 0;
  word-break: break-word;
}

.guidance-note {
  margin: 0;
  white-space: pre-wrap;
}

.guidance-env {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.guidance-steps h4 {
  margin: 0 0 4px;
  font-size: 13px;
}

.guidance-steps ol {
  margin: 0;
  padding-left: 20px;
}

.guidance-config {
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  padding: 8px;
}

.guidance-config-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.guidance-config summary {
  cursor: pointer;
  color: var(--el-text-color-secondary);
}

.guidance-config pre {
  overflow-x: auto;
  margin: 8px 0 0;
  padding: 8px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  white-space: pre-wrap;
  word-break: break-word;
}

.guidance-verify-link {
  color: var(--el-color-primary);
  font-weight: 500;
  text-decoration: none;
}

.guidance-verify-link:hover {
  text-decoration: underline;
}

.guidance-verify-text {
  color: var(--el-text-color-secondary);
  overflow-wrap: anywhere;
}

.super-admin-market :deep(.market-package-cell) {
  display: grid;
  gap: 3px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  white-space: normal;
}

.super-admin-market :deep(.market-package-cell > strong) {
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.super-admin-market :deep(.market-package-cell .copyable-id) {
  max-width: 100%;
  min-width: 0;
  white-space: normal;
}

.super-admin-market :deep(.market-package-cell .copyable-id-value) {
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.super-admin-market :deep(.el-table th.el-table__cell.el-table-fixed-column--right) {
  background-color: var(--el-table-header-bg-color, var(--el-fill-color));
  z-index: 3;
}

.super-admin-market :deep(.el-table td.el-table__cell.el-table-fixed-column--right) {
  background-color: var(--el-bg-color);
  z-index: 3;
}

.super-admin-market :deep(.el-table .el-table__body tr:hover > td.el-table__cell.el-table-fixed-column--right) {
  background: linear-gradient(
    var(--ui-fill-tertiary, var(--el-fill-color-light)),
    var(--ui-fill-tertiary, var(--el-fill-color-light))
  ) var(--el-bg-color) !important;
}

@media (max-width: 720px) {
  .guidance-facts {
    grid-template-columns: 1fr;
  }
}
</style>
