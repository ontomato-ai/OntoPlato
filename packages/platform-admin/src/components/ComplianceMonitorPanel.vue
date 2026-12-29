<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { Download, RefreshCw, Search } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { formatReaderDateTime } from "@ontomato/foundation-ui/time";
import type {
  AuditArchiveRow,
  AuditEventPage,
  AuditEventQuery,
  ComplianceRetentionStatus,
  QaRecordPage,
} from "@ontomato/contracts/audit-trail";
import type { ModelCallStats } from "@ontomato/contracts/model-call-usage";
import { usePlatformHost } from "../context";

const { api } = usePlatformHost();
const { locale } = useI18n();
const chinese = computed(() => locale.value.toLowerCase().startsWith("zh"));
const text = computed(() =>
  chinese.value
    ? {
        modelTab: "模型调用统计",
        auditTab: "操作审计",
        qaTab: "问答记录",
        retention: "留存策略",
        totalCalls: "调用次数",
        failures: "失败次数",
        aborted: "中止次数",
        duration: "累计用时",
        tokens: "累计 Token",
        byModel: "按模型统计",
        byDay: "按日统计",
        search: "查询",
        reset: "重置",
        export: "导出 CSV",
        archives: "归档",
        download: "下载",
        category: "类别",
        outcome: "结果",
        keyword: "用户名 / 路径 / 文件名",
        dateRange: "时间范围",
        all: "全部",
        success: "成功",
        failure: "失败",
        time: "时间",
        action: "操作",
        user: "用户",
        files: "文件",
        path: "路径",
        source: "来源",
        status: "状态",
        model: "模型",
        provider: "提供方",
        engine: "引擎",
        calls: "次数",
        createdAt: "归档时间",
        period: "记录时间段",
        count: "记录数",
        size: "大小",
        question: "问题",
        answer: "回答",
        loadFailed: "加载失败",
        exportFailed: "导出失败",
        noDomain: "请选择业务域后查看该域的模型调用统计。",
        records: "在线记录",
        archived: "已归档",
        qaRecords: "问答记录",
        oldest: "最早记录",
        none: "暂无数据",
        last30: "近 30 天",
        last7: "近 7 天",
        last90: "近 90 天",
      }
    : {
        modelTab: "Model Calls",
        auditTab: "Operation Audit",
        qaTab: "Q&A Records",
        retention: "Retention",
        totalCalls: "Calls",
        failures: "Failures",
        aborted: "Aborted",
        duration: "Total duration",
        tokens: "Total tokens",
        byModel: "By model",
        byDay: "By day",
        search: "Search",
        reset: "Reset",
        export: "Export CSV",
        archives: "Archives",
        download: "Download",
        category: "Category",
        outcome: "Outcome",
        keyword: "User / path / file name",
        dateRange: "Date range",
        all: "All",
        success: "Success",
        failure: "Failure",
        time: "Time",
        action: "Action",
        user: "User",
        files: "Files",
        path: "Path",
        source: "Source",
        status: "Status",
        model: "Model",
        provider: "Provider",
        engine: "Engine",
        calls: "Calls",
        createdAt: "Archived at",
        period: "Period",
        count: "Records",
        size: "Size",
        question: "Question",
        answer: "Answer",
        loadFailed: "Failed to load",
        exportFailed: "Export failed",
        noDomain: "Select a business domain to view its model call statistics.",
        records: "Records",
        archived: "Archived",
        qaRecords: "Q&A records",
        oldest: "Oldest",
        none: "No data",
        last30: "Last 30 days",
        last7: "Last 7 days",
        last90: "Last 90 days",
      },
);

const activeTab = ref<"model" | "audit" | "qa">("model");
const retention = ref<ComplianceRetentionStatus | null>(null);

function defaultRange(days: number): [Date, Date] {
  const to = new Date();
  const from = new Date(to.getTime() - (days - 1) * 24 * 60 * 60 * 1000);
  from.setHours(0, 0, 0, 0);
  return [from, to];
}

const modelRange = ref<[Date, Date] | null>(defaultRange(30));
const modelStats = ref<ModelCallStats | null>(null);
const modelLoading = ref(false);
const modelError = ref("");

function isoRange(range: [Date, Date] | null): { from?: string; to?: string } {
  if (!range) return {};
  const from = new Date(range[0]);
  from.setHours(0, 0, 0, 0);
  const to = new Date(range[1]);
  to.setHours(23, 59, 59, 999);
  return { from: from.toISOString(), to: to.toISOString() };
}

async function loadModelStats() {
  modelLoading.value = true;
  modelError.value = "";
  try {
    modelStats.value = await api.getModelCallStats(isoRange(modelRange.value));
  } catch (error) {
    modelError.value = messageOf(error);
  } finally {
    modelLoading.value = false;
  }
}

const auditFilters = reactive({
  category: "",
  outcome: "",
  keyword: "",
  range: null as [Date, Date] | null,
  page: 1,
});
const auditPage = ref<AuditEventPage | null>(null);
const auditLoading = ref(false);
const auditExporting = ref(false);
const archives = ref<AuditArchiveRow[]>([]);

function auditQuery(): AuditEventQuery {
  return {
    ...isoRange(auditFilters.range),
    ...(auditFilters.category ? { category: auditFilters.category as AuditEventQuery["category"] } : {}),
    ...(auditFilters.outcome ? { outcome: auditFilters.outcome as AuditEventQuery["outcome"] } : {}),
    ...(auditFilters.keyword.trim() ? { keyword: auditFilters.keyword.trim() } : {}),
    limit: 50,
    offset: (auditFilters.page - 1) * 50,
  };
}

async function loadAudit(resetPage = false) {
  if (resetPage) auditFilters.page = 1;
  auditLoading.value = true;
  try {
    auditPage.value = await api.listAuditEvents(auditQuery());
  } catch (error) {
    ElMessage.error(`${text.value.loadFailed}: ${messageOf(error)}`);
  } finally {
    auditLoading.value = false;
  }
}

async function loadArchives() {
  try {
    archives.value = (await api.listAuditArchives()).items;
  } catch {
    archives.value = [];
  }
}

async function exportAudit() {
  auditExporting.value = true;
  try {
    const query = auditQuery();
    const filters: Omit<AuditEventQuery, "limit" | "offset"> = {
      ...(query.from ? { from: query.from } : {}),
      ...(query.to ? { to: query.to } : {}),
      ...(query.category ? { category: query.category } : {}),
      ...(query.action ? { action: query.action } : {}),
      ...(query.outcome ? { outcome: query.outcome } : {}),
      ...(query.domainId ? { domainId: query.domainId } : {}),
      ...(query.userId ? { userId: query.userId } : {}),
      ...(query.keyword ? { keyword: query.keyword } : {}),
    };
    const file = await api.exportAuditEvents(filters);
    saveBlob(file.blob, file.filename);
    await loadAudit();
  } catch (error) {
    ElMessage.error(`${text.value.exportFailed}: ${messageOf(error)}`);
  } finally {
    auditExporting.value = false;
  }
}

async function downloadArchive(archive: AuditArchiveRow) {
  try {
    const file = await api.downloadAuditArchive(archive.id);
    saveBlob(file.blob, file.filename);
    await loadAudit();
  } catch (error) {
    ElMessage.error(messageOf(error));
  }
}

const qaFilters = reactive({ status: "", page: 1 });
const qaPage = ref<QaRecordPage | null>(null);
const qaLoading = ref(false);

async function loadQa(resetPage = false) {
  if (resetPage) qaFilters.page = 1;
  qaLoading.value = true;
  try {
    qaPage.value = await api.listQaRecords({
      ...(qaFilters.status ? { status: qaFilters.status } : {}),
      limit: 30,
      offset: (qaFilters.page - 1) * 30,
    });
  } catch (error) {
    ElMessage.error(`${text.value.loadFailed}: ${messageOf(error)}`);
  } finally {
    qaLoading.value = false;
  }
}

async function loadRetention() {
  try {
    retention.value = await api.getComplianceRetention();
  } catch {
    retention.value = null;
  }
}

async function onTabChange(name: string | number) {
  if (name === "model") await loadModelStats();
  else if (name === "audit") {
    await Promise.all([loadAudit(), loadArchives(), loadRetention()]);
  } else if (name === "qa") await Promise.all([loadQa(), loadRetention()]);
}

function resetAudit() {
  auditFilters.category = "";
  auditFilters.outcome = "";
  auditFilters.keyword = "";
  auditFilters.range = null;
  auditFilters.page = 1;
  void loadAudit();
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  try {
    return formatReaderDateTime(value, locale.value);
  } catch {
    return value;
  }
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${(ms / 60_000).toFixed(1)} min`;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function formatNumber(value: number): string {
  return new Intl.NumberFormat(locale.value).format(value);
}

onMounted(async () => {
  await Promise.all([loadModelStats(), loadRetention()]);
});
</script>

<template>
  <el-card shadow="never" class="compliance-card">
    <template #header>
      <div class="compliance-header">
        <span class="compliance-title">{{ text.retention }} / {{ text.auditTab }}</span>
        <div v-if="retention" class="retention-summary">
          <el-tag type="info" effect="plain" size="small">
            {{ text.auditTab }}: {{ retention.auditRetentionDays }}d
          </el-tag>
          <el-tag type="info" effect="plain" size="small">
            {{ text.qaRecords }}: {{ retention.qaRecords }}
          </el-tag>
          <el-tag type="info" effect="plain" size="small">
            {{ text.records }}: {{ retention.auditRecords }}
          </el-tag>
          <el-tag type="info" effect="plain" size="small">
            {{ text.archived }}: {{ retention.archivedRecords }}
          </el-tag>
        </div>
      </div>
    </template>

    <el-tabs v-model="activeTab" @tab-change="onTabChange">
      <el-tab-pane :label="text.modelTab" name="model">
        <div class="toolbar">
          <el-date-picker
            v-model="modelRange"
            type="daterange"
            size="small"
            :range-separator="'~'"
            :start-placeholder="text.dateRange"
            :end-placeholder="text.dateRange"
          />
          <el-button size="small" :icon="RefreshCw" :loading="modelLoading" @click="loadModelStats">
            {{ text.search }}
          </el-button>
        </div>
        <el-alert v-if="modelError" type="info" :closable="false" :title="modelError || text.noDomain" />
        <template v-else>
          <el-row :gutter="12" class="metric-row">
            <el-col :xs="12" :sm="6">
              <div class="metric-tile">
                <span class="metric-label">{{ text.totalCalls }}</span>
                <strong>{{ formatNumber(modelStats?.totalCalls ?? 0) }}</strong>
              </div>
            </el-col>
            <el-col :xs="12" :sm="6">
              <div class="metric-tile">
                <span class="metric-label">{{ text.failures }}</span>
                <strong>{{ formatNumber(modelStats?.totalFailures ?? 0) }}</strong>
              </div>
            </el-col>
            <el-col :xs="12" :sm="6">
              <div class="metric-tile">
                <span class="metric-label">{{ text.duration }}</span>
                <strong>{{ formatDuration(modelStats?.totalDurationMs ?? 0) }}</strong>
              </div>
            </el-col>
            <el-col :xs="12" :sm="6">
              <div class="metric-tile">
                <span class="metric-label">{{ text.tokens }}</span>
                <strong>{{ formatNumber(modelStats?.totalTokens ?? 0) }}</strong>
              </div>
            </el-col>
          </el-row>

          <h4 class="sub-title">{{ text.byModel }}</h4>
          <el-table
            v-loading="modelLoading"
            :data="modelStats?.byModel ?? []"
            size="small"
            :empty-text="text.none"
            class="data-table"
          >
            <el-table-column prop="model" :label="text.model" min-width="160" show-overflow-tooltip />
            <el-table-column prop="provider" :label="text.provider" min-width="110" show-overflow-tooltip />
            <el-table-column prop="engine" :label="text.engine" min-width="110" show-overflow-tooltip />
            <el-table-column :label="text.calls" width="90" align="right">
              <template #default="{ row }">{{ formatNumber(row.calls) }}</template>
            </el-table-column>
            <el-table-column :label="text.failures" width="90" align="right">
              <template #default="{ row }">{{ formatNumber(row.failures) }}</template>
            </el-table-column>
            <el-table-column :label="text.aborted" width="90" align="right">
              <template #default="{ row }">{{ formatNumber(row.aborted) }}</template>
            </el-table-column>
            <el-table-column :label="text.duration" width="110" align="right">
              <template #default="{ row }">{{ formatDuration(row.durationMs) }}</template>
            </el-table-column>
            <el-table-column :label="text.tokens" width="130" align="right">
              <template #default="{ row }">{{ formatNumber(row.totalTokens) }}</template>
            </el-table-column>
          </el-table>

          <h4 class="sub-title">{{ text.byDay }}</h4>
          <el-table
            :data="[...(modelStats?.byDay ?? [])].reverse()"
            size="small"
            :empty-text="text.none"
            max-height="280"
            class="data-table"
          >
            <el-table-column prop="date" :label="text.time" width="120" />
            <el-table-column :label="text.calls" width="100" align="right">
              <template #default="{ row }">{{ formatNumber(row.calls) }}</template>
            </el-table-column>
            <el-table-column :label="text.failures" width="100" align="right">
              <template #default="{ row }">{{ formatNumber(row.failures) }}</template>
            </el-table-column>
            <el-table-column :label="text.duration" width="120" align="right">
              <template #default="{ row }">{{ formatDuration(row.durationMs) }}</template>
            </el-table-column>
            <el-table-column :label="text.tokens" align="right">
              <template #default="{ row }">{{ formatNumber(row.totalTokens) }}</template>
            </el-table-column>
          </el-table>
        </template>
      </el-tab-pane>

      <el-tab-pane :label="text.auditTab" name="audit">
        <div class="toolbar">
          <el-date-picker
            v-model="auditFilters.range"
            type="daterange"
            size="small"
            :range-separator="'~'"
            :start-placeholder="text.dateRange"
            :end-placeholder="text.dateRange"
          />
          <el-select v-model="auditFilters.category" size="small" clearable :placeholder="text.category" class="filter-select">
            <el-option v-for="item in ['auth', 'page', 'file', 'operation', 'audit']" :key="item" :label="item" :value="item" />
          </el-select>
          <el-select v-model="auditFilters.outcome" size="small" clearable :placeholder="text.outcome" class="filter-select">
            <el-option :label="text.success" value="success" />
            <el-option :label="text.failure" value="failure" />
          </el-select>
          <el-input
            v-model="auditFilters.keyword"
            size="small"
            clearable
            :placeholder="text.keyword"
            class="keyword-input"
            @keyup.enter="loadAudit(true)"
          />
          <el-button size="small" type="primary" :icon="Search" :loading="auditLoading" @click="loadAudit(true)">
            {{ text.search }}
          </el-button>
          <el-button size="small" :icon="RefreshCw" @click="resetAudit">{{ text.reset }}</el-button>
          <el-button size="small" :icon="Download" :loading="auditExporting" @click="exportAudit">
            {{ text.export }}
          </el-button>
        </div>

        <el-table
          v-loading="auditLoading"
          :data="auditPage?.items ?? []"
          size="small"
          :empty-text="text.none"
          class="data-table"
        >
          <el-table-column type="expand">
            <template #default="{ row }">
              <pre class="detail-json">{{ JSON.stringify(row.details ?? {}, null, 2) }}</pre>
            </template>
          </el-table-column>
          <el-table-column :label="text.time" width="170">
            <template #default="{ row }">{{ formatTime(row.occurredAt) }}</template>
          </el-table-column>
          <el-table-column prop="category" :label="text.category" width="100" />
          <el-table-column prop="action" :label="text.action" width="140" />
          <el-table-column :label="text.outcome" width="90">
            <template #default="{ row }">
              <el-tag :type="row.outcome === 'success' ? 'success' : 'danger'" size="small" effect="plain">
                {{ row.outcome === "success" ? text.success : text.failure }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="text.user" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">{{ row.userName || row.loginCode || row.userId || "—" }}</template>
          </el-table-column>
          <el-table-column :label="text.files" min-width="150" show-overflow-tooltip>
            <template #default="{ row }">{{ (row.fileNames ?? []).join(", ") || "—" }}</template>
          </el-table-column>
          <el-table-column :label="text.path" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ row.path || "—" }}</template>
          </el-table-column>
          <el-table-column prop="source" :label="text.source" width="100" />
        </el-table>
        <div class="pager">
          <el-pagination
            v-model:current-page="auditFilters.page"
            :total="auditPage?.total ?? 0"
            :page-size="50"
            layout="total, prev, pager, next"
            small
            @current-change="loadAudit()"
          />
        </div>

        <div class="archive-header">
          <h4 class="sub-title">{{ text.archives }}</h4>
          <el-button size="small" :icon="RefreshCw" @click="loadArchives">{{ text.reset }}</el-button>
        </div>
        <el-table :data="archives" size="small" :empty-text="text.none" class="data-table">
          <el-table-column :label="text.createdAt" width="170">
            <template #default="{ row }">{{ formatTime(row.createdAt) }}</template>
          </el-table-column>
          <el-table-column :label="text.period" min-width="300">
            <template #default="{ row }">{{ formatTime(row.periodStart) }} ~ {{ formatTime(row.periodEnd) }}</template>
          </el-table-column>
          <el-table-column prop="recordCount" :label="text.count" width="90" align="right" />
          <el-table-column :label="text.size" width="90" align="right">
            <template #default="{ row }">{{ formatBytes(row.sizeBytes) }}</template>
          </el-table-column>
          <el-table-column width="110" align="right">
            <template #default="{ row }">
              <el-button size="small" link type="primary" :icon="Download" @click="downloadArchive(row)">
                {{ text.download }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane :label="text.qaTab" name="qa">
        <div class="toolbar">
          <el-select v-model="qaFilters.status" size="small" clearable :placeholder="text.status" class="filter-select">
            <el-option label="stopped" value="stopped" />
            <el-option label="failed" value="failed" />
          </el-select>
          <el-button size="small" :icon="Search" :loading="qaLoading" @click="loadQa(true)">
            {{ text.search }}
          </el-button>
        </div>
        <el-table
          v-loading="qaLoading"
          :data="qaPage?.items ?? []"
          size="small"
          :empty-text="text.none"
          class="data-table"
        >
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="qa-expanded">
                <div><strong>{{ text.question }}</strong><pre class="detail-json">{{ row.question }}</pre></div>
                <div><strong>{{ text.answer }}</strong><pre class="detail-json">{{ row.answer }}</pre></div>
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="text.time" width="170">
            <template #default="{ row }">{{ formatTime(row.createdAt) }}</template>
          </el-table-column>
          <el-table-column prop="userId" :label="text.user" width="150" show-overflow-tooltip />
          <el-table-column prop="status" :label="text.status" width="100" />
          <el-table-column prop="modelName" :label="text.model" width="150" show-overflow-tooltip />
          <el-table-column prop="question" :label="text.question" min-width="220" show-overflow-tooltip />
          <el-table-column prop="answer" :label="text.answer" min-width="280" show-overflow-tooltip />
        </el-table>
        <div class="pager">
          <el-pagination
            v-model:current-page="qaFilters.page"
            :total="qaPage?.total ?? 0"
            :page-size="30"
            layout="total, prev, pager, next"
            small
            @current-change="loadQa()"
          />
        </div>
      </el-tab-pane>
    </el-tabs>
  </el-card>
</template>

<style scoped>
.compliance-card {
  border-radius: 8px;
}
.compliance-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.compliance-title {
  font-weight: 600;
}
.retention-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.filter-select {
  width: 130px;
}
.keyword-input {
  width: 220px;
}
.metric-row {
  margin-bottom: 8px;
}
.metric-tile {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: var(--el-fill-color-lighter);
  min-width: 0;
}
.metric-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.metric-tile strong {
  font-size: 18px;
  font-variant-numeric: tabular-nums;
}
.sub-title {
  margin: 14px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-regular);
}
.data-table {
  width: 100%;
}
.pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 8px;
}
.archive-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 8px;
}
.detail-json {
  margin: 0;
  padding: 8px 12px;
  max-height: 280px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 12px;
  background: var(--el-fill-color-lighter);
  border-radius: 4px;
}
.qa-expanded {
  display: grid;
  gap: 8px;
  padding: 4px 8px;
}
</style>
