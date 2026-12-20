<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type {
  MarketInstallation,
  MarketPluginPendingStatus,
  MarketPluginRuntimeFact,
  MarketPluginRuntimeReport,
  MarketPluginRuntimeStatus,
} from "@ontomato/contracts/market";
import CopyableId from "./CopyableId.vue";
import {
  defaultRestartServiceForKind,
  formatProduct,
  installationKind,
  installationTitle,
  installedPluginId,
  isDiskPluginKind,
  isExecutionEngineKind,
  isJavaPluginKind,
  kindLabel,
  sourceLabel,
} from "./market-format";

interface InstallationTableRow {
  installation: MarketInstallation;
  runtimeFact?: MarketPluginRuntimeFact;
}

const props = defineProps<{
  installations: readonly MarketInstallation[];
  pluginRuntime: MarketPluginRuntimeReport | null;
  loading: boolean;
  marketCanChange: boolean;
  installationsUnavailable?: boolean;
}>();

const emit = defineEmits<{
  "upgrade-online": [installation: MarketInstallation];
  "upgrade-file": [installation: MarketInstallation];
  uninstall: [installation: MarketInstallation];
}>();

const { t, locale } = useI18n();

const runtimeFactsByInstance = computed(() => {
  const facts = new Map<string, MarketPluginRuntimeFact>();
  for (const fact of props.pluginRuntime?.plugins ?? []) {
    if (fact.instanceId) facts.set(fact.instanceId, fact);
  }
  return facts;
});

const runtimeFactsByPlugin = computed(() => {
  const facts = new Map<string, MarketPluginRuntimeFact>();
  for (const fact of props.pluginRuntime?.plugins ?? []) {
    if (!fact.instanceId) facts.set(`${fact.kind}:${fact.pluginId}`, fact);
  }
  return facts;
});

const installationRows = computed<InstallationTableRow[]>(() => props.installations.map(installation => ({
  installation,
  runtimeFact: runtimeFactForInstallation(installation),
})));

const isDegradedEmpty = computed(() =>
  props.installations.length === 0
  && (
    props.installationsUnavailable === true
    || props.pluginRuntime?.readable === false
    || props.pluginRuntime?.executionEngineReadable === false
  ),
);

const tableEmptyText = computed(() => t(
  isDegradedEmpty.value
    ? "superAdmin.market.installationsUnreadableEmpty"
    : "superAdmin.market.installationsEmpty",
));

const matchedRuntimeFacts = computed(() => new Set(
  installationRows.value
    .map(row => row.runtimeFact)
    .filter((fact): fact is MarketPluginRuntimeFact => Boolean(fact)),
));

const pendingRemovalFacts = computed(() => (props.pluginRuntime?.plugins ?? []).filter(fact =>
  !matchedRuntimeFacts.value.has(fact) && fact.pendingStatus === "pending_remove",
));

const orphanDiagnosticFacts = computed(() => (props.pluginRuntime?.plugins ?? []).filter(fact =>
  !matchedRuntimeFacts.value.has(fact)
  && fact.pendingStatus !== "pending_remove"
  && (Boolean(fact.diskProblem) || fact.runtimeStatus === "failed"),
));

function runtimeFactForInstallation(installation: MarketInstallation): MarketPluginRuntimeFact | undefined {
  const direct = runtimeFactsByInstance.value.get(installation.instanceId);
  if (direct) return direct;
  const kind = installationKind(installation);
  if (!isDiskPluginKind(kind)) return undefined;
  return runtimeFactsByPlugin.value.get(`${kind}:${installedPluginId(installation)}`);
}

function runtimeFactKey(fact: MarketPluginRuntimeFact): string {
  return fact.instanceId ?? `${fact.kind}:${fact.pluginId}`;
}

function runtimeUnreadableForInstallation(installation: MarketInstallation): boolean {
  const kind = installationKind(installation);
  if (isJavaPluginKind(kind)) return props.pluginRuntime?.readable === false;
  if (isExecutionEngineKind(kind)) return props.pluginRuntime?.executionEngineReadable === false;
  return false;
}

function effectiveRuntimeArchitecture(fact: MarketPluginRuntimeFact): string | undefined {
  if (fact.kind !== "execution-engine-adapter") return undefined;
  return fact.runtimeArchitecture ?? props.pluginRuntime?.runtimeArchitecture;
}

function showPendingDiskApi(fact: MarketPluginRuntimeFact): boolean {
  if (fact.pendingStatus === "active") return false;
  if (usesDiskPluginMetadata(fact)) {
    return Boolean(fact.diskDeclaredApiVersion || fact.declaredApiVersion || fact.expectedApiVersion);
  }
  return Boolean(fact.diskDeclaredApiVersion && fact.diskDeclaredApiVersion !== fact.declaredApiVersion);
}

function usesDiskPluginMetadata(fact: MarketPluginRuntimeFact): boolean {
  return fact.runtimeStatus === "not_found" && !fact.loadedVersion && !fact.loadedChecksum;
}

function acquisitionLabel(acquisition: string | undefined): string {
  if (!acquisition) return "—";
  return acquisition === "source" ? t("superAdmin.market.acquisitionCatalog") : t("superAdmin.market.acquisitionFile");
}

function showLoadedExecutionFacts(fact: MarketPluginRuntimeFact): boolean {
  return !(fact.kind === "execution-engine-adapter" && fact.runtimeStatus !== "loaded");
}

function showDiskPackageMetadata(fact: MarketPluginRuntimeFact): boolean {
  return fact.pendingStatus !== "active" || (fact.runtimeStatus === "failed" && !fact.loadedVersion);
}

function runtimeStatusLabel(status: MarketPluginRuntimeStatus): string {
  const keys: Record<MarketPluginRuntimeStatus, string> = {
    loaded: "superAdmin.market.runtimeStatusLoaded",
    unconfigured: "superAdmin.market.runtimeStatusUnconfigured",
    not_found: "superAdmin.market.runtimeStatusNotFound",
    failed: "superAdmin.market.runtimeStatusFailed",
    unavailable: "superAdmin.market.runtimeStatusUnavailable",
  };
  return t(keys[status]);
}

function runtimeStatusTagType(status: MarketPluginRuntimeStatus): "success" | "warning" | "danger" | "info" {
  if (status === "loaded") return "success";
  if (status === "failed" || status === "not_found") return "danger";
  if (status === "unavailable") return "warning";
  return "info";
}

function pendingStatusLabel(status: MarketPluginPendingStatus | null | undefined): string {
  if (!status) return t("superAdmin.market.pendingStatusUnavailable");
  const keys: Record<MarketPluginPendingStatus, string> = {
    active: "superAdmin.market.pendingStatusActive",
    pending_enable: "superAdmin.market.pendingStatusPendingEnable",
    pending_replace: "superAdmin.market.pendingStatusPendingReplace",
    pending_remove: "superAdmin.market.pendingStatusPendingRemove",
  };
  return t(keys[status]);
}

function pendingStatusTagType(status: MarketPluginPendingStatus | null | undefined): "success" | "warning" | "info" {
  if (!status) return "info";
  return status === "active" ? "success" : "warning";
}

function showPendingRestart(fact: MarketPluginRuntimeFact): boolean {
  if (fact.runtimeStatus === "failed" && fact.pendingStatus === "active") return false;
  return fact.restartRequired && fact.pendingStatus !== null && fact.pendingStatus !== "active";
}

function localeList(values: readonly string[]): string {
  return new Intl.ListFormat(locale.value, { type: "conjunction" }).format(values);
}
</script>

<template>
  <div class="market-installed-section">
    <el-alert
      v-if="pluginRuntime && pluginRuntime.readable === false"
      class="market-runtime-alert"
      data-test="runtime-unreadable"
      type="error"
      show-icon
      :closable="false"
      :title="t('superAdmin.market.runtimeUnreadableTitle')"
      :description="pluginRuntime.error || t('superAdmin.market.runtimeUnreadableFallback')"
    />

    <el-alert
      v-if="pluginRuntime && pluginRuntime.executionEngineReadable === false"
      class="market-runtime-alert"
      data-test="execution-engine-runtime-unreadable"
      type="error"
      show-icon
      :closable="false"
      :title="t('superAdmin.market.executionEngineRuntimeUnreadableTitle')"
      :description="pluginRuntime.executionEngineError || t('superAdmin.market.executionEngineRuntimeUnreadableFallback')"
    />

    <div v-if="pendingRemovalFacts.length" class="pending-remove-list" data-test="pending-remove-list">
      <el-alert
        v-for="fact in pendingRemovalFacts"
        :key="`pending-remove-${runtimeFactKey(fact)}`"
        class="market-runtime-alert"
        type="warning"
        show-icon
        :closable="false"
        :title="t('superAdmin.market.pendingRemoveTitle', { name: fact.pluginId })"
      >
        <div class="pending-remove-body">
          <div class="runtime-status-line">
            <el-tag size="small" :type="runtimeStatusTagType(fact.runtimeStatus)" effect="plain">
              {{ runtimeStatusLabel(fact.runtimeStatus) }}
            </el-tag>
            <el-tag v-if="fact.pendingStatus" size="small" :type="pendingStatusTagType(fact.pendingStatus)" effect="plain">
              {{ pendingStatusLabel(fact.pendingStatus) }}
            </el-tag>
          </div>
          <span v-if="fact.displayName && fact.displayName !== fact.pluginId">{{ fact.displayName }}</span>
          <span>{{ kindLabel(fact.kind, t) }}</span>
          <span v-if="fact.diskVersion || fact.loadedVersion">{{ t('superAdmin.market.version') }} {{ fact.diskVersion || fact.loadedVersion }}</span>
          <span v-if="fact.jarName" class="mono-value">{{ fact.jarName }}</span>
          <span
            v-if="fact.failureReason"
            :class="fact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
            :data-test="fact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
          >{{ fact.failureReason }}</span>
          <span>{{ t('superAdmin.market.pendingRemoveHint', { service: fact.restartService ?? defaultRestartServiceForKind(fact.kind) }) }}</span>
        </div>
      </el-alert>
    </div>

    <div v-if="orphanDiagnosticFacts.length" class="pending-remove-list" data-test="orphan-runtime-diagnostics">
      <el-alert
        v-for="fact in orphanDiagnosticFacts"
        :key="`orphan-diagnostic-${runtimeFactKey(fact)}`"
        class="market-runtime-alert"
        type="error"
        show-icon
        :closable="false"
        :title="t('superAdmin.market.orphanRuntimeDiagnosticTitle', { name: fact.pluginId })"
      >
        <div class="pending-remove-body">
          <div class="runtime-status-line">
            <el-tag size="small" :type="runtimeStatusTagType(fact.runtimeStatus)" effect="plain">
              {{ runtimeStatusLabel(fact.runtimeStatus) }}
            </el-tag>
            <el-tag v-if="fact.pendingStatus" size="small" :type="pendingStatusTagType(fact.pendingStatus)" effect="plain">
              {{ pendingStatusLabel(fact.pendingStatus) }}
            </el-tag>
          </div>
          <span v-if="fact.displayName && fact.displayName !== fact.pluginId">{{ fact.displayName }}</span>
          <span>{{ kindLabel(fact.kind, t) }}</span>
          <span v-if="showLoadedExecutionFacts(fact) && fact.loadedVersion">
            {{ t('superAdmin.market.version') }} {{ fact.loadedVersion }}
          </span>
          <span v-if="showLoadedExecutionFacts(fact) && fact.loadedMarketId" class="mono-value">
            {{ t('superAdmin.market.runtimeLoadedMarketId', { id: fact.loadedMarketId }) }}
          </span>
          <span v-if="fact.jarName" class="mono-value">{{ fact.jarName }}</span>
          <span
            v-if="fact.failureReason"
            :class="fact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
            :data-test="fact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
          >{{ fact.failureReason }}</span>
          <span v-if="fact.diskProblem" class="runtime-failure" data-test="disk-problem">{{ fact.diskProblem }}</span>
        </div>
      </el-alert>
    </div>

    <el-table
      v-loading="loading"
      :data="installationRows"
      class="admin-table market-installations-table"
      :empty-text="tableEmptyText"
    >
      <el-table-column :label="t('superAdmin.market.package')" min-width="260">
        <template #default="{ row }">
          <div class="market-package-cell">
            <strong>{{ installationTitle(row.installation) }}</strong>
            <CopyableId :value="row.installation.id" @click.stop />
          </div>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.version')" width="105">
        <template #default="{ row }">{{ row.installation.version }}</template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.source')" width="105">
        <template #default="{ row }">{{ sourceLabel(row.installation.sourceLevel, t) }}</template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.acquisition')" width="110">
        <template #default="{ row }">
          <span v-if="!row.installation.acquisition" class="cell-placeholder" data-test="acquisition-placeholder">—</span>
          <template v-else>{{ acquisitionLabel(row.installation.acquisition) }}</template>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.scope')" width="110">
        <template #default>
          <el-tag size="small" effect="plain">{{ t("superAdmin.market.scopeDeployment") }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.platformRange')" width="135">
        <template #default="{ row }"><span class="mono-value">{{ row.installation.platformRange }}</span></template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.runtimeLoadedColumn')" min-width="270">
        <template #default="{ row }">
          <div v-if="row.runtimeFact" class="runtime-fact" :data-test="`runtime-fact-${runtimeFactKey(row.runtimeFact)}`">
            <div class="runtime-status-line">
              <el-tag size="small" :type="runtimeStatusTagType(row.runtimeFact.runtimeStatus)" effect="plain">
                {{ runtimeStatusLabel(row.runtimeFact.runtimeStatus) }}
              </el-tag>
              <span v-if="showLoadedExecutionFacts(row.runtimeFact) && row.runtimeFact.loadedVersion" class="mono-value">{{ row.runtimeFact.loadedVersion }}</span>
              <span v-else class="cell-placeholder">—</span>
            </div>
            <div
              v-if="row.runtimeFact.failureReason"
              :class="row.runtimeFact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
              :data-test="row.runtimeFact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
            >
              {{ row.runtimeFact.failureReason }}
            </div>
            <div class="runtime-meta">
              <span v-if="showLoadedExecutionFacts(row.runtimeFact) && row.runtimeFact.loadedMarketId" class="mono-value">
                {{ t('superAdmin.market.runtimeLoadedMarketId', { id: row.runtimeFact.loadedMarketId }) }}
              </span>
              <span v-if="row.runtimeFact.jarName && !usesDiskPluginMetadata(row.runtimeFact)">{{ t('superAdmin.market.runtimeJar', { name: row.runtimeFact.jarName }) }}</span>
              <span v-if="showLoadedExecutionFacts(row.runtimeFact) && row.runtimeFact.loadedChecksum" class="mono-value">{{ t('superAdmin.market.runtimeChecksum', { checksum: row.runtimeFact.loadedChecksum }) }}</span>
              <span v-if="(row.runtimeFact.declaredApiVersion || row.runtimeFact.expectedApiVersion) && !usesDiskPluginMetadata(row.runtimeFact)">
                {{ t('superAdmin.market.runtimeApi', {
                  declared: row.runtimeFact.declaredApiVersion || '—',
                  expected: row.runtimeFact.expectedApiVersion || '—',
                }) }}
              </span>
              <span v-if="row.runtimeFact.capabilities?.length">
                {{ t('superAdmin.market.runtimeCapabilities', { values: localeList(row.runtimeFact.capabilities) }) }}
              </span>
              <span v-if="row.runtimeFact.adapterTypes?.length">
                {{ t('superAdmin.market.runtimeAdapterTypes', { values: localeList(row.runtimeFact.adapterTypes) }) }}
              </span>
              <span v-if="row.runtimeFact.architectures?.length && !usesDiskPluginMetadata(row.runtimeFact)">
                {{ t('superAdmin.market.runtimeArchitectures', { values: localeList(row.runtimeFact.architectures) }) }}
              </span>
              <span v-if="effectiveRuntimeArchitecture(row.runtimeFact)">
                {{ t('superAdmin.market.runtimeHostArchitecture', { arch: effectiveRuntimeArchitecture(row.runtimeFact) }) }}
              </span>
              <span v-if="row.runtimeFact.nativeStatus">
                {{ t('superAdmin.market.runtimeNativeStatus', { status: row.runtimeFact.nativeStatus }) }}
              </span>
            </div>
          </div>
          <div v-else-if="runtimeUnreadableForInstallation(row.installation)" class="runtime-fact">
            <div class="runtime-status-line">
              <el-tag size="small" :type="runtimeStatusTagType('unavailable')" effect="plain">
                {{ runtimeStatusLabel('unavailable') }}
              </el-tag>
            </div>
          </div>
          <span v-else class="cell-placeholder">—</span>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.pendingChangesColumn')" min-width="220">
        <template #default="{ row }">
          <div v-if="row.runtimeFact" class="pending-fact" :data-test="`pending-fact-${runtimeFactKey(row.runtimeFact)}`">
            <div class="pending-status-line">
              <el-tag size="small" :type="pendingStatusTagType(row.runtimeFact.pendingStatus)" effect="plain">
                {{ pendingStatusLabel(row.runtimeFact.pendingStatus) }}
              </el-tag>
            </div>
            <span v-if="row.runtimeFact.diskMarketId" class="mono-value">
              {{ t('superAdmin.market.pendingDiskMarketId', { id: row.runtimeFact.diskMarketId }) }}
            </span>
            <span v-if="showDiskPackageMetadata(row.runtimeFact) && row.runtimeFact.diskVersion" class="cell-subtitle">
              {{ t('superAdmin.market.pendingDiskVersion', { version: row.runtimeFact.diskVersion }) }}
            </span>
            <span v-if="showDiskPackageMetadata(row.runtimeFact) && row.runtimeFact.diskChecksum" class="mono-value">
              {{ t('superAdmin.market.pendingDiskChecksum', { checksum: row.runtimeFact.diskChecksum }) }}
            </span>
            <div v-if="row.runtimeFact.diskProblem" class="runtime-failure" data-test="disk-problem">
              {{ row.runtimeFact.diskProblem }}
            </div>
            <span v-if="row.runtimeFact.pendingStatus !== 'active' && usesDiskPluginMetadata(row.runtimeFact) && row.runtimeFact.jarName">
              {{ t('superAdmin.market.runtimeJar', { name: row.runtimeFact.jarName }) }}
            </span>
            <span v-if="showPendingDiskApi(row.runtimeFact)">
              {{ t('superAdmin.market.runtimeApi', {
                declared: row.runtimeFact.diskDeclaredApiVersion || row.runtimeFact.declaredApiVersion || '—',
                expected: row.runtimeFact.expectedApiVersion || '—',
              }) }}
            </span>
            <span v-if="row.runtimeFact.pendingStatus !== 'active' && row.runtimeFact.diskArchitectures?.length">
              {{ t('superAdmin.market.pendingDiskArchitectures', { values: localeList(row.runtimeFact.diskArchitectures) }) }}
            </span>
            <span v-if="showPendingRestart(row.runtimeFact)" class="pending-restart">
              {{ t('superAdmin.market.restartRequiredForService', { service: row.runtimeFact.restartService ?? defaultRestartServiceForKind(row.runtimeFact.kind) }) }}
            </span>
          </div>
          <div v-else-if="runtimeUnreadableForInstallation(row.installation)" class="pending-fact">
            <div class="pending-status-line">
              <el-tag size="small" :type="pendingStatusTagType(null)" effect="plain">
                {{ pendingStatusLabel(null) }}
              </el-tag>
            </div>
          </div>
          <span v-else class="cell-placeholder">—</span>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.products')" min-width="210">
        <template #default="{ row }">
          <div class="product-tags">
            <el-tag v-for="product in row.installation.products" :key="`${product.kind}:${product.id}`" size="small" effect="plain">
              {{ formatProduct(product) }}
            </el-tag>
          </div>
        </template>
      </el-table-column>
      <el-table-column :label="t('common.operation')" width="260" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" :disabled="!marketCanChange" @click="emit('upgrade-online', row.installation)">
            {{ t("superAdmin.market.upgradeOnline") }}
          </el-button>
          <el-button link type="primary" :disabled="!marketCanChange" @click="emit('upgrade-file', row.installation)">
            {{ t("superAdmin.market.upgradeFromFile") }}
          </el-button>
          <el-button link type="danger" :disabled="!marketCanChange" @click="emit('uninstall', row.installation)">
            {{ t("superAdmin.market.uninstall") }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<style scoped>
.market-runtime-alert {
  margin-bottom: 10px;
}

.pending-remove-list {
  display: grid;
  gap: 8px;
}

.pending-remove-body {
  display: grid;
  gap: 3px;
  margin-top: 4px;
}

.cell-subtitle,
.cell-placeholder {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.mono-value {
  font-family: var(--el-font-family-monospace, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 12px;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
  max-width: 100%;
}

.runtime-fact,
.pending-fact {
  display: grid;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  white-space: normal;
}

.runtime-status-line,
.pending-status-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  max-width: 100%;
}

.runtime-fact > span,
.pending-fact > span,
.runtime-meta > span {
  min-width: 0;
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.runtime-failure,
.runtime-diagnostic {
  font-size: 12px;
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
  max-width: 100%;
}

.runtime-failure {
  color: var(--el-color-danger);
}

.runtime-diagnostic {
  color: var(--el-color-warning);
}

.runtime-meta {
  display: grid;
  gap: 2px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.45;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.pending-restart {
  color: var(--el-color-warning);
  font-size: 12px;
}

.product-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-width: 0;
  max-width: 100%;
  white-space: normal;
}

.product-tags :deep(.el-tag) {
  max-width: 100%;
  height: auto;
  min-height: 20px;
  padding-block: 2px;
  line-height: 1.4;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.product-tags :deep(.el-tag__content) {
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.market-installations-table :deep(td.el-table__cell) {
  height: auto;
}

.market-installations-table :deep(td.el-table__cell .cell) {
  overflow: hidden;
  padding-block: 8px;
}
</style>
