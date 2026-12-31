<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { RefreshCw } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { usePageActions } from "@ontomato/platform-shell";
import type {
  DirectorySyncReport,
  IdentityPluginAdminView,
  IdentityPluginSyncRun,
} from "../api";
import { usePlatformAdminApi } from "../context";
import CopyableId from "../components/CopyableId.vue";
import { localizedText } from "../localized-text";

const { t, locale } = useI18n();
const props = withDefaults(defineProps<{
  domainNames?: Record<string, string>;
}>(), {
  domainNames: () => ({}),
});
const adminApi = usePlatformAdminApi();

const loading = ref(false);
const plugins = ref<IdentityPluginAdminView[]>([]);
const pendingAction = ref("");

const reportVisible = ref(false);
const reportConfirmation = ref(false);
const report = ref<DirectorySyncReport | null>(null);
const reportPlugin = ref<IdentityPluginAdminView | null>(null);

const historyVisible = ref(false);
const historyLoading = ref(false);
const historyPlugin = ref<IdentityPluginAdminView | null>(null);
const historyRuns = ref<IdentityPluginSyncRun[]>([]);

usePageActions(() => ({
  actions: [
    {
      id: "refresh",
      label: t("common.refresh"),
      icon: RefreshCw,
      loading: loading.value,
      onClick: () => void loadPlugins(),
    },
  ],
}));

const actionInProgress = computed(() => !!pendingAction.value);
const reportTitle = computed(() => {
  if (!report.value || !reportPlugin.value) return "";
  const key = report.value.mode === "PREVIEW"
    ? "superAdmin.identityPlugins.reportTitlePreview"
    : "superAdmin.identityPlugins.reportTitleSync";
  return t(key, { name: pluginName(reportPlugin.value) });
});
const historyTitle = computed(() =>
  historyPlugin.value ? t("superAdmin.identityPlugins.historyTitle", { name: pluginName(historyPlugin.value) }) : ""
);

function pluginName(plugin: IdentityPluginAdminView): string {
  return localizedText(plugin.displayName, locale.value, plugin.id);
}

function actionKey(plugin: IdentityPluginAdminView, action: string): string {
  return `${plugin.id}:${action}`;
}

function isPending(plugin: IdentityPluginAdminView, action: string): boolean {
  return pendingAction.value === actionKey(plugin, action);
}

function hasDirectoryCapability(plugin: IdentityPluginAdminView): boolean {
  return plugin.effectiveCapabilities.includes("directory");
}

function shownCapabilities(plugin: IdentityPluginAdminView): string[] {
  return plugin.effectiveCapabilities;
}

function capabilityLabel(capability: string): string {
  const keys: Record<string, string> = {
    password: "superAdmin.identityPlugins.capabilityPassword",
    redirect: "superAdmin.identityPlugins.capabilityRedirect",
    directory: "superAdmin.identityPlugins.capabilityDirectory",
  };
  return keys[capability] ? t(keys[capability]) : capability;
}

function pluginStatusLabel(status: string): string {
  const keys: Record<string, string> = {
    READY: "superAdmin.identityPlugins.statusReady",
    DISABLED: "superAdmin.identityPlugins.statusDisabled",
    UNCONFIGURED: "superAdmin.identityPlugins.statusUnconfigured",
    INCOMPATIBLE: "superAdmin.identityPlugins.statusIncompatible",
    FAILED: "superAdmin.identityPlugins.statusFailed",
    MISSING: "superAdmin.identityPlugins.statusMissing",
    NOT_FOUND: "superAdmin.identityPlugins.statusNotFound",
  };
  return t(keys[status] ?? "superAdmin.identityPlugins.statusUnknown");
}

function syncStatusLabel(status: string): string {
  const keys: Record<string, string> = {
    SUCCESS: "superAdmin.identityPlugins.syncStatusSuccess",
    PARTIAL: "superAdmin.identityPlugins.syncStatusPartial",
    FAILED: "superAdmin.identityPlugins.syncStatusFailed",
  };
  return t(keys[status] ?? "superAdmin.identityPlugins.statusUnknown");
}

function statusTagType(status: string): "success" | "warning" | "danger" | "info" {
  switch (status) {
    case "READY":
    case "SUCCESS":
      return "success";
    case "PARTIAL":
      return "warning";
    case "INCOMPATIBLE":
    case "FAILED":
    case "MISSING":
      return "danger";
    default:
      return "info";
  }
}

function pendingStatusLabel(status: NonNullable<IdentityPluginAdminView["pendingStatus"]>): string {
  const keys = {
    active: "superAdmin.identityPlugins.pendingActive",
    pending_enable: "superAdmin.identityPlugins.pendingEnable",
    pending_replace: "superAdmin.identityPlugins.pendingReplace",
    pending_remove: "superAdmin.identityPlugins.pendingRemove",
  } as const;
  return t(keys[status]);
}

function pendingStatusTagType(status: NonNullable<IdentityPluginAdminView["pendingStatus"]>): "success" | "warning" {
  return status === "active" ? "success" : "warning";
}

function modeLabel(mode: string): string {
  if (mode === "PREVIEW") return t("superAdmin.identityPlugins.modePreview");
  if (mode === "SYNC") return t("superAdmin.identityPlugins.modeSync");
  return mode;
}

function warningLabel(warning: string): string {
  const keys: Record<string, string> = {
    DOMAIN_REVOKE_DISABLED: "superAdmin.identityPlugins.warningDomainRevokeDisabled",
    GLOBAL_DELETE_DISABLED: "superAdmin.identityPlugins.warningGlobalDeleteDisabled",
  };
  return keys[warning] ? t(keys[warning]) : warning;
}

function formatTime(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat(locale.value, { dateStyle: "short", timeStyle: "medium" }).format(date);
}

function formatOrgPath(path: string[]): string {
  return path.length ? path.join(" / ") : t("superAdmin.identityPlugins.orgTreeRoot");
}

function domainDisplayName(domainId: string): string {
  const name = props.domainNames[domainId]?.trim();
  return name || domainId;
}

function hasDomainName(domainId: string): boolean {
  const name = props.domainNames[domainId]?.trim();
  return !!name && name !== domainId;
}

function runError(run: IdentityPluginSyncRun): string {
  if (run.errorCode && run.errorMessage) return `${run.errorCode}: ${run.errorMessage}`;
  return run.errorMessage || run.errorCode || "—";
}

async function loadPlugins(): Promise<void> {
  loading.value = true;
  try {
    const res = await adminApi.listIdentityPlugins();
    plugins.value = res.data || [];
  } catch (error: any) {
    ElMessage.error(error.message || t("admin.requestFailed"));
  } finally {
    loading.value = false;
  }
}

async function runDirectory(row: IdentityPluginAdminView, mode: "preview" | "sync"): Promise<void> {
  pendingAction.value = actionKey(row, mode);
  try {
    const res = mode === "preview"
      ? await adminApi.previewIdentityPluginDirectory(row.id)
      : await adminApi.syncIdentityPluginDirectory(row.id);
    report.value = res.data;
    reportPlugin.value = row;
    reportConfirmation.value = false;
    reportVisible.value = true;
    await loadPlugins();
  } catch (error: any) {
    ElMessage.error(error.message || t("admin.requestFailed"));
  } finally {
    pendingAction.value = "";
  }
}

async function prepareSync(row: IdentityPluginAdminView): Promise<void> {
  pendingAction.value = actionKey(row, "sync");
  try {
    const res = await adminApi.previewIdentityPluginDirectory(row.id);
    report.value = res.data;
    reportPlugin.value = row;
    reportConfirmation.value = true;
    reportVisible.value = true;
  } catch (error: any) {
    ElMessage.error(error.message || t("admin.requestFailed"));
  } finally {
    pendingAction.value = "";
  }
}

async function executeReportSync(): Promise<void> {
  const row = reportPlugin.value;
  if (!row) return;
  await runDirectory(row, "sync");
}

async function openHistory(row: IdentityPluginAdminView): Promise<void> {
  historyPlugin.value = row;
  historyVisible.value = true;
  historyLoading.value = true;
  historyRuns.value = [];
  try {
    const res = await adminApi.listIdentityPluginDirectoryRuns(row.id);
    historyRuns.value = res.data || [];
  } catch (error: any) {
    ElMessage.error(error.message || t("admin.requestFailed"));
  } finally {
    historyLoading.value = false;
  }
}

onMounted(loadPlugins);
</script>

<template>
  <section class="admin-card identity-plugins-page">
    <el-table
      v-loading="loading"
      :data="plugins"
      class="admin-table identity-plugins-table"
      :empty-text="t('superAdmin.identityPlugins.empty')"
    >
      <el-table-column :label="t('superAdmin.identityPlugins.plugin')" min-width="220">
        <template #default="{ row }">
          <div class="plugin-identity">
            <span class="plugin-name">{{ pluginName(row) }}</span>
            <CopyableId :value="row.id" />
          </div>
        </template>
      </el-table-column>

      <el-table-column :label="t('superAdmin.identityPlugins.status')" width="130">
        <template #default="{ row }">
          <div class="status-cell">
            <el-tag :type="statusTagType(row.status)" size="small">{{ pluginStatusLabel(row.status) }}</el-tag>
            <span v-if="row.lastError" class="cell-error" :data-tooltip="row.lastError">{{ row.lastError }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column :label="t('superAdmin.identityPlugins.capabilities')" min-width="150">
        <template #default="{ row }">
          <template v-if="shownCapabilities(row).length">
            <el-tag
              v-for="capability in shownCapabilities(row)"
              :key="capability"
              class="capability-tag"
              size="small"
              effect="plain"
            >
              {{ capabilityLabel(capability) }}
            </el-tag>
          </template>
          <span v-else class="cell-placeholder">—</span>
        </template>
      </el-table-column>

      <el-table-column :label="t('superAdmin.identityPlugins.policy')" min-width="250" class-name="policy-cell">
        <template #default="{ row }">
          <div class="policy-summary">
            <span>{{ t("superAdmin.identityPlugins.version", { version: row.pluginVersion || "—" }) }}</span>
            <span>{{ t("superAdmin.identityPlugins.pluginDir", { path: row.pluginDir }) }}</span>
            <span>{{ t("superAdmin.identityPlugins.jarName", { name: row.jarName || "—" }) }}</span>
            <span>{{ t("superAdmin.identityPlugins.declaredApiVersion", { version: row.declaredApiVersion || "—" }) }}</span>
            <span>{{ t("superAdmin.identityPlugins.expectedApiVersion", { version: row.expectedApiVersion }) }}</span>
            <span v-if="row.artifactVersion">{{ t("superAdmin.identityPlugins.artifactVersion", { version: row.artifactVersion }) }}</span>
            <span v-if="row.artifactChecksum" class="artifact-checksum">{{ t("superAdmin.identityPlugins.artifactChecksum", { checksum: row.artifactChecksum }) }}</span>
            <span v-if="row.pendingStatus" class="pending-status-line">
              {{ t("superAdmin.identityPlugins.pendingStatus") }}
              <el-tag size="small" :type="pendingStatusTagType(row.pendingStatus)" effect="plain">
                {{ pendingStatusLabel(row.pendingStatus) }}
              </el-tag>
            </span>
            <template v-if="row.directoryPolicy">
              <span>{{ t("superAdmin.identityPlugins.targetDomains", { count: row.directoryPolicy.targetDomainIds.length }) }}</span>
              <span>{{ t("superAdmin.identityPlugins.cron", { cron: row.directoryPolicy.cron || t("superAdmin.identityPlugins.noSchedule") }) }}</span>
            </template>
            <span v-if="row.authPolicy">{{ row.authPolicy.autoProvision ? t("superAdmin.identityPlugins.autoProvisionOn") : t("superAdmin.identityPlugins.autoProvisionOff") }}</span>
          </div>
        </template>
      </el-table-column>

      <el-table-column :label="t('superAdmin.identityPlugins.latestSync')" min-width="170">
        <template #default="{ row }">
          <div v-if="row.latestRun" class="latest-sync">
            <el-tag :type="statusTagType(row.latestRun.status)" size="small">{{ syncStatusLabel(row.latestRun.status) }}</el-tag>
            <span>{{ formatTime(row.latestRun.finishedAtEpochMs || row.latestRun.startedAtEpochMs) }}</span>
          </div>
          <span v-else class="cell-placeholder">{{ t("superAdmin.identityPlugins.noLatestSync") }}</span>
        </template>
      </el-table-column>

      <el-table-column :label="t('common.operation')" width="310" fixed="right">
        <template #default="{ row }">
          <template v-if="hasDirectoryCapability(row)">
            <el-button
              link
              type="primary"
              :loading="isPending(row, 'preview')"
              :disabled="actionInProgress && !isPending(row, 'preview')"
              @click="runDirectory(row, 'preview')"
            >
              {{ t("superAdmin.identityPlugins.previewSync") }}
            </el-button>
            <el-button
              link
              type="warning"
              :loading="isPending(row, 'sync')"
              :disabled="actionInProgress && !isPending(row, 'sync')"
              @click="prepareSync(row)"
            >
              {{ t("superAdmin.identityPlugins.syncNow") }}
            </el-button>
            <el-button link type="primary" @click="openHistory(row)">
              {{ t("superAdmin.identityPlugins.syncHistory") }}
            </el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>
  </section>

  <el-dialog
    v-model="reportVisible"
    :title="reportTitle"
    class="admin-dialog sync-report-dialog"
    width="860px"
  >
    <template v-if="report">
      <el-alert
        v-if="report.mode === 'PREVIEW'"
        class="report-alert"
        type="info"
        show-icon
        :closable="false"
        :title="t('superAdmin.identityPlugins.previewReadonly')"
      />
      <div class="report-overview">
        <el-tag :type="statusTagType(report.status)">{{ syncStatusLabel(report.status) }}</el-tag>
        <span><strong>{{ t("superAdmin.identityPlugins.mode") }}</strong>{{ modeLabel(report.mode) }}</span>
        <span><strong>{{ t("superAdmin.identityPlugins.snapshot") }}</strong><span class="mono-value">{{ report.snapshotId || "—" }}</span></span>
        <span><strong>{{ t("superAdmin.identityPlugins.startedAt") }}</strong>{{ formatTime(report.startedAt) }}</span>
        <span><strong>{{ t("superAdmin.identityPlugins.finishedAt") }}</strong>{{ formatTime(report.finishedAt) }}</span>
        <span><strong>{{ t("superAdmin.identityPlugins.globalAccountsDeleted") }}</strong>{{ report.globalAccountsDeleted }}</span>
      </div>

      <el-alert
        v-if="report.errorMessage"
        class="report-alert"
        type="error"
        show-icon
        :closable="false"
        :title="report.errorCode ? `${report.errorCode}: ${report.errorMessage}` : report.errorMessage"
      />
      <el-alert
        v-if="report.warnings.length"
        class="report-alert"
        type="warning"
        show-icon
        :closable="false"
        :title="t('superAdmin.identityPlugins.warnings')"
        :description="report.warnings.map(warningLabel).join(' · ')"
      />
      <section v-if="report.skipped.length" class="skipped-section">
        <h4>{{ t("superAdmin.identityPlugins.skipped") }}</h4>
        <ul class="skipped-list">
          <li v-for="(item, index) in report.skipped" :key="`top-${index}`">
            <strong>{{ item.who }}</strong>
            <span v-if="item.domainId" class="skipped-domain">{{ t("superAdmin.identityPlugins.domain") }} {{ item.domainId }}</span>
            <span>{{ item.reason }}</span>
          </li>
        </ul>
      </section>

      <div class="sync-domain-list">
        <section v-for="domain in report.domains" :key="domain.domainId" class="sync-domain-card">
          <header class="sync-domain-header">
            <div class="sync-domain-title">
              <strong>{{ domainDisplayName(domain.domainId) }}</strong>
              <span v-if="hasDomainName(domain.domainId)" class="sync-domain-id">{{ domain.domainId }}</span>
            </div>
            <el-tag :type="statusTagType(domain.status)" size="small">{{ syncStatusLabel(domain.status) }}</el-tag>
          </header>

          <dl class="sync-metrics">
            <div class="sync-metric">
              <dt>{{ t("superAdmin.identityPlugins.organizationsCreated") }}</dt>
              <dd>{{ domain.organizationsCreated }}</dd>
            </div>
            <div class="sync-metric">
              <dt>{{ t("superAdmin.identityPlugins.organizationsDeleted") }}</dt>
              <dd>{{ domain.organizationsDeleted }}</dd>
            </div>
            <div class="sync-metric">
              <dt>{{ t("superAdmin.identityPlugins.accountsCreated") }}</dt>
              <dd>{{ domain.accountsCreated }}</dd>
            </div>
            <div class="sync-metric">
              <dt>{{ t("superAdmin.identityPlugins.accountsJoined") }}</dt>
              <dd>{{ domain.accountsJoined }}</dd>
            </div>
            <div class="sync-metric">
              <dt>{{ t("superAdmin.identityPlugins.membershipsChanged") }}</dt>
              <dd>{{ domain.membershipsChanged }}</dd>
            </div>
            <div class="sync-metric">
              <dt>{{ t("superAdmin.identityPlugins.attributesChanged") }}</dt>
              <dd>{{ domain.attributesChanged }}</dd>
            </div>
            <div class="sync-metric">
              <dt>{{ t("superAdmin.identityPlugins.domainMembershipsRevoked") }}</dt>
              <dd>{{ domain.domainMembershipsRevoked }}</dd>
            </div>
          </dl>

          <el-alert
            v-if="domain.error"
            class="report-alert"
            type="error"
            show-icon
            :closable="false"
            :title="domain.error"
          />
          <el-alert
            v-if="domain.orgsWithoutRoleGrants.length"
            class="report-alert"
            type="warning"
            show-icon
            :closable="false"
          >
            <template #title>{{ t("superAdmin.identityPlugins.orgsWithoutRoleGrants") }}</template>
            <ul class="alert-list">
              <li v-for="(path, index) in domain.orgsWithoutRoleGrants" :key="index">{{ formatOrgPath(path) }}</li>
            </ul>
          </el-alert>
          <el-alert
            v-if="domain.warnings.length"
            class="report-alert"
            type="warning"
            show-icon
            :closable="false"
            :title="t('superAdmin.identityPlugins.warnings')"
            :description="domain.warnings.map(warningLabel).join(' · ')"
          />
          <section v-if="domain.skipped.length" class="skipped-section">
            <h4>{{ t("superAdmin.identityPlugins.skipped") }}</h4>
            <ul class="skipped-list">
              <li v-for="(item, index) in domain.skipped" :key="`${domain.domainId}-${index}`">
                <strong>{{ item.who }}</strong>
                <span v-if="item.domainId" class="skipped-domain">{{ t("superAdmin.identityPlugins.domain") }} {{ item.domainId }}</span>
                <span>{{ item.reason }}</span>
              </li>
            </ul>
          </section>
        </section>
      </div>
    </template>
    <template v-if="reportConfirmation && reportPlugin" #footer>
      <div class="dialog-footer">
        <el-button @click="reportVisible = false">{{ t("common.close") }}</el-button>
        <el-button
          type="warning"
          :loading="isPending(reportPlugin, 'sync')"
          @click="executeReportSync"
        >
          {{ t("superAdmin.identityPlugins.confirmSync") }}
        </el-button>
      </div>
    </template>
  </el-dialog>

  <el-drawer v-model="historyVisible" :title="historyTitle" size="720px" class="sync-history-drawer">
    <el-table
      v-loading="historyLoading"
      :data="historyRuns"
      size="small"
      :empty-text="t('common.noData')"
    >
      <el-table-column :label="t('superAdmin.identityPlugins.startedAt')" min-width="150">
        <template #default="{ row }">{{ formatTime(row.startedAtEpochMs) }}</template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.identityPlugins.mode')" width="90">
        <template #default="{ row }">{{ modeLabel(row.mode) }}</template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.identityPlugins.status')" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)" size="small">{{ syncStatusLabel(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.identityPlugins.trigger')" min-width="130">
        <template #default="{ row }">
          <div class="trigger-cell">
            <span>{{ row.triggerSource }}</span>
            <span class="cell-placeholder">{{ row.triggeredBy }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.identityPlugins.error')" min-width="160">
        <template #default="{ row }">
          <span :class="{ 'cell-placeholder': !row.errorCode && !row.errorMessage }">{{ runError(row) }}</span>
        </template>
      </el-table-column>
    </el-table>
  </el-drawer>
</template>

<style scoped>
.plugin-identity {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
}

.plugin-name {
  font-weight: var(--font-medium);
  color: var(--el-text-color-primary);
}

.status-cell,
.latest-sync,
.trigger-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--spacing-xs);
}

.cell-error {
  max-width: 220px;
  overflow: hidden;
  color: var(--el-color-danger);
  font-size: var(--text-xs);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.capability-tag + .capability-tag {
  margin-left: var(--spacing-xs);
}

.identity-plugins-table :deep(td.el-table__cell.policy-cell) {
  height: auto;
  vertical-align: top;
}

.identity-plugins-table :deep(td.el-table__cell.policy-cell .cell) {
  padding: 12px 14px;
  line-height: 1.55;
}

.policy-summary {
  display: flex;
  flex-direction: column;
  gap: 4px;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  line-height: 1.55;
}

.policy-summary > span {
  line-height: 1.55;
}

.artifact-checksum {
  overflow-wrap: anywhere;
}

.pending-status-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--spacing-xs);
}

.cell-placeholder {
  color: var(--el-text-color-placeholder);
}

.report-overview {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spacing-sm) var(--spacing-lg);
  margin-bottom: var(--spacing-lg);
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
}

.report-overview strong {
  margin-right: var(--spacing-xs);
  color: var(--el-text-color-secondary);
  font-weight: var(--font-medium);
}

.mono-value {
  font-family: var(--font-mono, monospace);
  overflow-wrap: anywhere;
}

.report-alert {
  margin-bottom: var(--spacing-md);
}

.alert-list {
  margin: var(--spacing-xs) 0 0;
  padding-left: var(--spacing-lg);
}

.sync-domain-list {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
}

.sync-domain-card {
  padding: var(--spacing-md);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: var(--radius-lg);
  background: var(--el-fill-color-extra-light, var(--el-bg-color));
}

.sync-domain-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-md);
  margin-bottom: var(--spacing-md);
  color: var(--el-text-color-primary);
}

.sync-domain-title {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: var(--spacing-sm);
  flex-wrap: wrap;
}

.sync-domain-title strong {
  overflow-wrap: anywhere;
}

.sync-domain-id {
  color: var(--el-text-color-secondary);
  font-family: var(--font-mono, monospace);
  font-size: var(--text-xs);
  overflow-wrap: anywhere;
}

.sync-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(112px, 1fr));
  gap: var(--spacing-sm);
  margin: 0 0 var(--spacing-md);
}

.sync-metric {
  min-width: 0;
  padding: var(--spacing-sm);
  border-radius: var(--radius-md);
  background: var(--el-bg-color);
}

.sync-metric dt {
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
}

.sync-metric dd {
  margin: 2px 0 0;
  color: var(--el-text-color-primary);
  font-size: var(--text-lg);
  font-weight: var(--font-semibold);
}

.skipped-section {
  margin: var(--spacing-sm) 0 var(--spacing-md);
}

.skipped-section h4 {
  margin: 0 0 var(--spacing-xs);
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
}

.skipped-list {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
  margin: 0;
  padding: 0;
  list-style: none;
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
}

.skipped-list li {
  display: flex;
  flex-wrap: wrap;
  gap: var(--spacing-xs) var(--spacing-sm);
}

.skipped-domain {
  color: var(--el-text-color-secondary);
}

@media (max-width: 640px) {
  .sync-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
