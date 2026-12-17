<script setup lang="ts">
import { reactive } from "vue";
import { ElMessage } from "element-plus";
import { useI18n } from "vue-i18n";
import type {
  MarketDeploymentCatalogEntryResponse,
  MarketDeploymentCatalogItem,
  MarketDeploymentCatalogRelease,
} from "../api";
import { usePlatformAdminApi } from "../context";
import CopyableId from "./CopyableId.vue";
import {
  compatibleLabel,
  compatibleTagType,
  DEPLOYMENT_KINDS,
  kindLabel,
  marketErrorMessage,
  sourceLabel,
  type CatalogInstallTarget,
  type DeploymentMarketKind,
  type MarketSource,
} from "./market-format";

const props = defineProps<{
  items: readonly MarketDeploymentCatalogItem[];
  loading: boolean;
  diagnosticsLine: string;
  showSourceFilter: boolean;
  sourceFilter: "all" | MarketSource;
  kindFilter: "all" | DeploymentMarketKind;
  search: string;
  marketCanChange: boolean;
  platformCoreVersion: string | null;
}>();

const emit = defineEmits<{
  "update:sourceFilter": [value: "all" | MarketSource];
  "update:kindFilter": [value: "all" | DeploymentMarketKind];
  "update:search": [value: string];
  "request-install": [target: CatalogInstallTarget];
}>();

const { t } = useI18n();
const adminApi = usePlatformAdminApi();

const detailRequest = { current: 0 };
const detail = reactive({
  visible: false,
  loading: false,
  error: "",
  source: "public" as MarketSource,
  id: "",
  selectedVersion: "",
  entry: null as MarketDeploymentCatalogEntryResponse | null,
  versions: [] as MarketDeploymentCatalogRelease[],
  downloading: false,
});

function formatList(values: readonly string[]): string {
  return values.length ? values.join(", ") : "—";
}

function detailVersionLabel(version: MarketDeploymentCatalogRelease): string {
  const suffix = version.recommended ? ` · ${t("superAdmin.market.recommended")}` : "";
  return `${version.version}${suffix}`;
}

async function openCatalogEntry(row: MarketDeploymentCatalogItem): Promise<void> {
  detail.visible = true;
  detail.source = row.source;
  detail.id = row.id;
  detail.selectedVersion = row.version;
  detail.entry = null;
  detail.versions = [];
  await loadCatalogEntry(true);
}

async function loadCatalogEntry(includeVersions: boolean): Promise<void> {
  const request = ++detailRequest.current;
  detail.loading = true;
  detail.error = "";
  try {
    const entryPromise = adminApi.getMarketDeploymentCatalogEntry(
      detail.source,
      detail.id,
      detail.selectedVersion || undefined,
    );
    const versionsPromise = includeVersions
      ? adminApi.getMarketDeploymentCatalogVersions(detail.source, detail.id)
      : Promise.resolve(null);
    const [entry, versions] = await Promise.all([entryPromise, versionsPromise]);
    if (request !== detailRequest.current) return;
    detail.entry = entry;
    detail.selectedVersion = entry.release.version;
    if (versions) detail.versions = versions.versions;
  } catch (error) {
    if (request === detailRequest.current) detail.error = marketErrorMessage(error, t);
  } finally {
    if (request === detailRequest.current) detail.loading = false;
  }
}

async function changeDetailVersion(version: string): Promise<void> {
  detail.selectedVersion = version;
  await loadCatalogEntry(false);
}

function requestInstall(): void {
  if (!detail.entry?.installSupported || !detail.id || !detail.selectedVersion) return;
  emit("request-install", {
    source: detail.source,
    id: detail.id,
    version: detail.selectedVersion,
    title: detail.entry.release.title,
  });
}

function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

async function downloadOfflineBundle(): Promise<void> {
  if (!detail.entry || detail.downloading) return;
  if (!props.platformCoreVersion) {
    ElMessage.error(t("superAdmin.market.platformVersionUnknown"));
    return;
  }
  detail.downloading = true;
  try {
    const download = await adminApi.downloadMarketDeploymentBundle({
      source: detail.source,
      id: detail.id,
      version: detail.selectedVersion,
      platformVersion: props.platformCoreVersion,
    });
    saveBlob(download.blob, download.filename);
  } catch (error) {
    ElMessage.error(marketErrorMessage(error, t));
  } finally {
    detail.downloading = false;
  }
}
</script>

<template>
  <div class="market-catalog-section">
    <div class="market-toolbar">
      <el-select
        v-if="showSourceFilter"
        :model-value="sourceFilter"
        class="market-filter market-source-filter"
        :aria-label="t('superAdmin.market.source')"
        @update:model-value="emit('update:sourceFilter', $event)"
      >
        <el-option :label="t('superAdmin.market.allSources')" value="all" />
        <el-option :label="t('superAdmin.market.sourcePublic')" value="public" />
        <el-option :label="t('superAdmin.market.sourcePrivate')" value="private" />
      </el-select>
      <el-select
        :model-value="kindFilter"
        class="market-filter market-kind-filter"
        :aria-label="t('superAdmin.market.kind')"
        @update:model-value="emit('update:kindFilter', $event)"
      >
        <el-option :label="t('superAdmin.market.allKinds')" value="all" />
        <el-option v-for="kind in DEPLOYMENT_KINDS" :key="kind" :label="kindLabel(kind, t)" :value="kind" />
      </el-select>
      <el-input
        :model-value="search"
        class="search-input market-search"
        clearable
        :placeholder="t('superAdmin.market.searchPlaceholder')"
        @update:model-value="emit('update:search', $event)"
      />
    </div>

    <el-alert
      v-if="diagnosticsLine"
      class="market-diagnostic"
      type="warning"
      show-icon
      :closable="false"
      :title="diagnosticsLine"
    />

    <el-table
      v-loading="loading"
      :data="items"
      class="admin-table market-catalog-table"
      :empty-text="t('superAdmin.market.catalogEmpty')"
      @row-click="openCatalogEntry"
    >
      <el-table-column :label="t('superAdmin.market.package')" min-width="280">
        <template #default="{ row }">
          <div class="market-package-cell">
            <strong>{{ row.title }}</strong>
            <CopyableId :value="row.id" @click.stop />
            <span v-if="row.description" class="cell-subtitle">{{ row.description }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.kind')" width="170">
        <template #default="{ row }">{{ kindLabel(row.kind, t) }}</template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.source')" width="105">
        <template #default="{ row }">{{ sourceLabel(row.source, t) }}</template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.version')" width="110">
        <template #default="{ row }">{{ row.version }}</template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.platformRange')" width="135">
        <template #default="{ row }"><span class="mono-value">{{ row.platformRange }}</span></template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.compatibility')" width="125">
        <template #default="{ row }">
          <el-tag size="small" :type="compatibleTagType(row.compatible)" effect="plain">
            {{ compatibleLabel(row.compatible, t) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.market.installed')" width="110">
        <template #default="{ row }">
          <span v-if="row.installedCount">{{ row.installedVersion || row.installedCount }}</span>
          <span v-else class="cell-placeholder">—</span>
        </template>
      </el-table-column>
      <el-table-column :label="t('common.operation')" width="105" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click.stop="openCatalogEntry(row)">
            {{ t("common.detail") }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-drawer
      v-model="detail.visible"
      size="720px"
      class="market-detail-drawer"
      :title="detail.entry?.release.title || t('superAdmin.market.packageDetails')"
    >
      <div v-loading="detail.loading" class="market-detail-body">
        <el-alert v-if="detail.error" type="error" show-icon :closable="false" :title="detail.error" />
        <template v-if="detail.entry">
          <section class="market-detail-head">
            <div>
              <h3>{{ detail.entry.release.title }}</h3>
              <CopyableId :value="detail.entry.entry.id" />
            </div>
            <el-tag size="small" :type="compatibleTagType(detail.entry.compatible)" effect="plain">
              {{ compatibleLabel(detail.entry.compatible, t) }}
            </el-tag>
          </section>
          <p v-if="detail.entry.release.description" class="market-description">{{ detail.entry.release.description }}</p>

          <el-form label-position="top" class="market-detail-form">
            <el-form-item :label="t('superAdmin.market.version')">
              <el-select
                :model-value="detail.selectedVersion"
                class="market-version-select"
                :disabled="detail.loading"
                @update:model-value="changeDetailVersion"
              >
                <el-option
                  v-for="version in detail.versions"
                  :key="version.version"
                  :label="detailVersionLabel(version)"
                  :value="version.version"
                />
              </el-select>
            </el-form-item>
          </el-form>

          <dl class="market-facts">
            <div><dt>{{ t("superAdmin.market.kind") }}</dt><dd>{{ kindLabel(detail.entry.entry.kind, t) }}</dd></div>
            <div><dt>{{ t("superAdmin.market.source") }}</dt><dd>{{ sourceLabel(detail.entry.source, t) }}</dd></div>
            <div><dt>{{ t("superAdmin.market.platformRange") }}</dt><dd class="mono-value">{{ detail.entry.release.platformRange }}</dd></div>
            <div><dt>{{ t("superAdmin.market.provides") }}</dt><dd>{{ formatList(detail.entry.release.provides) }}</dd></div>
            <div><dt>{{ t("superAdmin.market.installed") }}</dt><dd>{{ detail.entry.installedCount ? (detail.entry.installedVersion || detail.entry.installedCount) : "—" }}</dd></div>
          </dl>

          <el-alert
            v-if="!detail.entry.installSupported"
            class="market-detail-alert"
            type="info"
            show-icon
            :closable="false"
            :title="detail.entry.installUnavailableReason || t('superAdmin.market.installUnsupported')"
          />

          <div class="market-detail-actions">
            <el-button
              v-if="detail.entry.installSupported"
              type="primary"
              :disabled="!marketCanChange"
              @click="requestInstall"
            >
              {{ t("superAdmin.market.install") }}
            </el-button>
            <el-button
              :loading="detail.downloading"
              :disabled="!platformCoreVersion"
              @click="downloadOfflineBundle"
            >
              {{ t("superAdmin.market.downloadOfflineBundle") }}
            </el-button>
          </div>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.market-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.market-filter {
  width: 190px;
}

.market-search {
  width: 280px;
  margin-left: auto;
}

.market-diagnostic {
  margin-bottom: 10px;
}

.market-diagnostic :deep(.el-alert__title) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-package-cell {
  display: grid;
  gap: 3px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  white-space: normal;
}

.market-package-cell > strong {
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.market-package-cell :deep(.copyable-id) {
  max-width: 100%;
  min-width: 0;
  white-space: normal;
}

.market-package-cell :deep(.copyable-id-value) {
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.market-package-cell .cell-subtitle {
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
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

.market-catalog-table :deep(td.el-table__cell) {
  height: auto;
}

.market-catalog-table :deep(td.el-table__cell .cell) {
  overflow: hidden;
  padding-block: 8px;
}

.market-detail-body {
  display: grid;
  gap: 16px;
}

.market-detail-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.market-detail-head h3 {
  margin: 0 0 4px;
}

.market-description {
  margin: 0;
  color: var(--el-text-color-regular);
  line-height: 1.6;
  white-space: pre-wrap;
}

.market-detail-form {
  max-width: 320px;
}

.market-version-select {
  width: 100%;
}

.market-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 18px;
  margin: 0;
}

.market-facts div {
  min-width: 0;
}

.market-facts dt {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.market-facts dd {
  margin: 2px 0 0;
  word-break: break-word;
}

.market-detail-actions {
  display: flex;
  gap: 10px;
  align-items: center;
}

@media (max-width: 720px) {
  .market-toolbar {
    align-items: stretch;
    flex-direction: column;
  }

  .market-filter,
  .market-search {
    width: 100%;
    margin-left: 0;
  }

  .market-facts {
    grid-template-columns: 1fr;
  }
}
</style>
