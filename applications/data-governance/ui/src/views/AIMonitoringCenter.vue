<template>
  <div class="monitoring-page">
    <!-- 头部（用户 2026-10-08：监测中心下沉为项目右栏标签后宽度只有 ~700px，
         原来单行 8 个筛选控件会被挤没 → 改成"标题行 + 时间窗口预设行 + 可展开的高级筛选"。） -->
    <header class="monitoring-header">
      <div class="monitoring-title">
        <h1>{{ $t('监测中心') }}</h1>
        <span>{{ $t('AI 运行、Token 用量与执行记录') }}</span>
        <em v-if="autoRefreshHint" class="monitoring-refresh-hint">{{ autoRefreshHint }}</em>
        <a-space v-if="observabilityRuntime?.managed" size="small">
          <span>MLflow 高级观测</span>
          <a-switch :checked="observabilityRuntime.enabled" :loading="runtimeBusy" :disabled="!observabilityRuntime.agent_online" @change="toggleObservability" />
          <span>{{ !observabilityRuntime.agent_online ? '宿主控制器离线' : observabilityRuntime.enabled ? (observabilityRuntime.running ? '运行中' : '启动中') : (observabilityRuntime.running ? '停止中' : '已关闭') }}</span>
        </a-space>
      </div>

      <div class="monitoring-filter-row">
        <div class="range-presets" role="group" :aria-label="$t('时间窗口')">
          <button
            v-for="preset in rangePresets"
            :key="preset.key"
            type="button"
            class="range-preset"
            :class="{ active: presetKey === preset.key }"
            @click="applyPreset(preset)"
          >
            {{ preset.label }}
          </button>
        </div>
        <a-range-picker
          v-model:value="dateRange"
          :allow-clear="false"
          :show-time="true"
          format="MM-DD HH:mm"
          size="small"
          class="range-picker"
        />
        <a-select v-model:value="filters.project_id" allow-clear :placeholder="$t('全部项目')" :options="projectOptions" size="small" class="filter-select" />
        <a-select v-model:value="filters.model_name" allow-clear :placeholder="$t('全部模型')" :options="modelOptions" size="small" class="filter-select" />
        <button type="button" class="ghost-button" :class="{ active: advancedOpen }" @click="advancedOpen = !advancedOpen">
          {{ advancedOpen ? $t('收起筛选') : $t('更多筛选') }}
        </button>
        <a-tooltip :title="$t('刷新')">
          <button type="button" class="refresh-button" :aria-label="$t('刷新监测数据')" @click="loadAll"><ReloadOutlined :spin="loading" /></button>
        </a-tooltip>
      </div>

      <div v-if="advancedOpen" class="monitoring-filter-row advanced">
        <a-select v-model:value="filters.agent_role" allow-clear :placeholder="$t('全部 Agent')" :options="agentOptions" size="small" class="filter-select" />
        <a-select v-model:value="filters.call_kind" allow-clear :placeholder="$t('全部调用类型')" :options="callKindOptions" size="small" class="filter-select" />
        <a-select v-model:value="filters.status" allow-clear :placeholder="$t('全部状态')" :options="statusOptions" size="small" class="filter-select" />
        <a-select v-model:value="filters.observability_status" allow-clear :placeholder="$t('全部观测状态')" :options="observabilityOptions" size="small" class="filter-select" />
        <button v-if="hasActiveFilters" type="button" class="ghost-button" @click="resetFilters">{{ $t('重置筛选') }}</button>
      </div>
    </header>
    <a-alert v-if="runtimeError || observabilityRuntime?.error" type="warning" show-icon :message="runtimeError || observabilityRuntime.error" />
    <a-collapse v-if="executors.length" class="execution-runtime-panel">
      <a-collapse-panel key="executors" header="共享执行器进程">
        <a-space wrap><a-tag v-for="(depth, queue) in executorQueues" :key="queue">{{ queue }}：排队 {{ depth }}</a-tag></a-space>
        <div v-for="(executor, index) in executors" :key="index">
          <p>执行器 {{ index + 1 }} · 最近心跳 {{ new Date(executor.heartbeat_at * 1000).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai' }) }}</p>
          <a-table :data-source="Object.entries(executor.processes).map(([name, process]) => ({ name, ...process }))"
            row-key="name" size="small" :pagination="false" :columns="executorColumns" :scroll="{ x: 650 }" />
        </div>
      </a-collapse-panel>
    </a-collapse>

    <a-tabs v-model:active-key="activeTab" class="monitoring-tabs" size="small">
      <a-tab-pane key="overview" :tab="$t('运行总览')">
        <MonitoringOverview
          :summary="summary"
          :trend="trend"
          :health="health"
          :window-label="activePresetLabel"
          :bucket-seconds="bucketSeconds"
        />
      </a-tab-pane>
      <a-tab-pane key="usage" :tab="$t('用量分析')">
        <UsageAnalysis :breakdown="breakdown" :projects="projectUsage" :models="modelUsage" />
      </a-tab-pane>
      <a-tab-pane key="traces" :tab="$t('执行记录')">
        <TraceRecords :data="traceData" :loading="loading" @open="openTrace" @page-change="changeTracePage" />
      </a-tab-pane>
    </a-tabs>

    <div v-if="loadError" class="monitoring-error" role="alert">
      <span>{{ loadError }}</span><button type="button" @click="loadAll">{{ $t('重试') }}</button>
    </div>

    <AiExecutionChainModal
      v-model:open="executionModalOpen"
      :project-id="selectedTraceProjectId"
      :root-trace-id="selectedRootTraceId"
    />
  </div>
</template>

<script setup>
import { ReloadOutlined } from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { aiMonitoring } from '@/api'
import AiExecutionChainModal from '@/components/ai/AiExecutionChainModal.vue'
import MonitoringOverview from '@/components/ai-monitoring/MonitoringOverview.vue'
import TraceRecords from '@/components/ai-monitoring/TraceRecords.vue'
import UsageAnalysis from '@/components/ai-monitoring/UsageAnalysis.vue'

const observabilityRuntime = ref(null), runtimeBusy = ref(false), runtimeError = ref('')
const executors = ref([])
const executorQueues=ref({})
const executorColumns = [
  { title: '进程', dataIndex: 'name', width: 100 },
  { title: '状态', key: 'running', width: 90, customRender: ({ record }) => record.running ? '运行中' : record.name === 'scheduler' ? '待机' : '已停止' },
  { title: 'PID', dataIndex: 'pid', width: 75 },
  { title: '重启', dataIndex: 'restarts', width: 70 },
  { title: '并发', dataIndex: 'concurrency', width: 65 },
  { title: '主进程内存', key: 'rss', width: 100, customRender: ({ record }) => record.rss_bytes == null ? '-' : `${Math.round(record.rss_bytes / 1048576)} MB` },
  { title: '队列', key: 'queues', customRender: ({ record }) => (record.queues || []).join('、') },
  { title: '退出码', dataIndex: 'exit_code', width: 85 },
]
async function loadObservabilityRuntime() {
  try { observabilityRuntime.value = unwrap(await aiMonitoring.getRuntime()); runtimeError.value = '' }
  catch (error) { runtimeError.value = error?.message || '观测服务状态读取失败' }
}
async function toggleObservability(enabled) {
  runtimeBusy.value = true
  try { observabilityRuntime.value = unwrap(await aiMonitoring.setRuntime(enabled)); runtimeError.value = '' }
  catch (error) { runtimeError.value = error?.message || '观测服务启停失败' }
  finally { runtimeBusy.value = false }
}
import { granularityForBucketSeconds } from '@/utils/monitoringTrend.js'
import { t } from '@/i18n'

// 宿主（ProjectLayout）在右栏隐藏时会传 active=false：短窗口自动刷新必须跟着停。
const props = defineProps({
  active: { type: Boolean, default: true },
  projectId: { type: Number, default: 0 },
})

/**
 * 时间窗口预设（用户 2026-10-08：速度要能看"当前最紧迫"的情况）。
 *
 * 每个预设对应后端分桶阶梯的一档，因此预设本身就是"够细的粒度"：
 * 15/30 分钟 → 1 分钟桶；1 小时 → 5 分钟桶；6 小时 → 15 分钟桶；24 小时 → 小时桶；7/30 天 → 天桶。
 */
const RANGE_PRESETS = [
  { key: '15m', label: t('近 15 分钟'), minutes: 15, refreshSeconds: 20 },
  { key: '30m', label: t('近 30 分钟'), minutes: 30, refreshSeconds: 30 },
  { key: '1h', label: t('近 1 小时'), minutes: 60, refreshSeconds: 60 },
  { key: '6h', label: t('近 6 小时'), hours: 6, refreshSeconds: 120 },
  { key: '24h', label: t('近 24 小时'), hours: 24, refreshSeconds: 300 },
  { key: '7d', label: t('近 7 天'), days: 7 },
  { key: '30d', label: t('近 30 天'), days: 30 },
]
const rangePresets = RANGE_PRESETS.map(preset => ({ ...preset, refreshSeconds: preset.refreshSeconds || 0 }))

function presetRange(preset) {
  const now = dayjs()
  if (preset.minutes) return [now.subtract(preset.minutes, 'minute'), now]
  if (preset.hours) return [now.subtract(preset.hours, 'hour'), now]
  return [now.subtract(preset.days - 1, 'day').startOf('day'), now]
}

const defaultPreset = rangePresets.find(preset => preset.key === '24h') || rangePresets[0]
const presetKey = ref(defaultPreset.key)
const activeTab = ref('overview')
const dateRange = ref(presetRange(defaultPreset))
const advancedOpen = ref(false)
const filters = reactive({
  project_id: undefined,
  model_name: undefined,
  agent_role: undefined,
  call_kind: undefined,
  status: undefined,
  observability_status: undefined,
})
const loading = ref(false)
const loadError = ref('')
const summary = ref({})
const trend = ref({ items: [], granularity: 'day', bucket_seconds: 86_400 })
const breakdown = ref({ by_call_kind: [], by_agent_role: [] })
const projectUsage = ref({ items: [] })
const modelUsage = ref({ items: [] })
const health = ref({})
const traceData = ref({ items: [], total: 0, page: 1, page_size: 20 })
const tracePage = ref(1)
const projectCatalog = ref([])
const modelCatalog = ref([])
const executionModalOpen = ref(false)
const selectedRootTraceId = ref('')
const selectedTraceProjectId = ref(0)
let refreshTimer = null
let autoRefreshTimer = null

const projectOptions = computed(() => projectCatalog.value.map(item => ({ value: item.project_id, label: item.project_name || t('项目 {0}', [item.project_id]) })))
const modelOptions = computed(() => modelCatalog.value.map(item => ({ value: item.model_name, label: item.model_name })))
const agentOptions = [
  { value: 'primary', label: t('主 Agent') }, { value: 'quality', label: t('质检 Agent') },
  { value: 'lightweight', label: t('轻量任务') },
]
const callKindOptions = [
  { value: 'production', label: t('生产对话') }, { value: 'quality_review', label: t('质检审查') },
  { value: 'lightweight', label: t('轻量调用') },
]
const statusOptions = [
  { value: 'succeeded', label: t('已完成') }, { value: 'running', label: t('执行中') }, { value: 'failed', label: t('失败') },
]
const observabilityOptions = [
  { value: 'available', label: t('观测完整') },
  { value: 'degraded', label: t('降级重建') },
  { value: 'disabled', label: t('观测关闭') },
  { value: 'pending', label: t('等待观测') },
]
const hasActiveFilters = computed(() => Object.values(filters).some(value => value !== undefined && value !== null && value !== ''))
const activePreset = computed(() => rangePresets.find(preset => preset.key === presetKey.value) || null)
const activePresetLabel = computed(() => (presetKey.value === 'custom' ? t('自定义窗口') : activePreset.value?.label || ''))
// 桶宽由后端按窗口给（1/5/15 分钟 / 小时 / 天），前端只做展示与标签。
const bucketSeconds = computed(() => Number(trend.value?.bucket_seconds || 0))
const trendGranularity = computed(() => (
  bucketSeconds.value > 0 ? granularityForBucketSeconds(bucketSeconds.value) : String(trend.value?.granularity || 'day')
))
const autoRefreshHint = computed(() => {
  const seconds = activePreset.value?.refreshSeconds || 0
  return seconds && props.active ? t('自动刷新 {0}', [`${seconds}s`]) : ''
})

onMounted(async () => {
  await loadCatalogs()
  await loadAll()
  restartAutoRefresh()
})
onBeforeUnmount(() => {
  clearTimeout(refreshTimer)
  stopAutoRefresh()
})
watch([dateRange, () => filters.project_id, () => filters.model_name, () => filters.agent_role, () => filters.call_kind, () => filters.status, () => filters.observability_status], () => {
  clearTimeout(refreshTimer)
  tracePage.value = 1
  refreshTimer = setTimeout(() => { void loadAll() }, 250)
})
watch(() => props.active, value => { value ? restartAutoRefresh() : stopAutoRefresh() })
// 时间窗口由预设决定自动刷新频率：换了预设要重排定时器。
watch(() => activePreset.value?.refreshSeconds, () => restartAutoRefresh())
// 手动改时间范围 → 离开预设（保留自定义区间）。
watch(dateRange, (value) => {
  if (!value?.[0] || !value?.[1]) return
  const expected = presetRange(activePreset.value || defaultPreset)
  const same = Math.abs(value[0].diff(expected[0], 'minute')) < 1 && Math.abs(value[1].diff(expected[1], 'minute')) < 1
  if (!same && presetKey.value !== 'custom') presetKey.value = 'custom'
}, { deep: false })

function applyPreset(preset) {
  presetKey.value = preset.key
  dateRange.value = presetRange(preset)
  tracePage.value = 1
  void loadAll()
  restartAutoRefresh()
}

function resetFilters() {
  for (const key of Object.keys(filters)) filters[key] = undefined
}

function restartAutoRefresh() {
  stopAutoRefresh()
  const seconds = activePreset.value?.refreshSeconds || 0
  if (!props.active || !seconds) return
  autoRefreshTimer = globalThis.setInterval(() => { void loadAll() }, seconds * 1000)
}

function stopAutoRefresh() {
  if (autoRefreshTimer) globalThis.clearInterval(autoRefreshTimer)
  autoRefreshTimer = null
}

function queryParams() {
  const params = {}
  // 直接用选中区间的精确时刻：短窗口（近 30 分钟）不能被扩成"整天的起止"。
  if (dateRange.value?.[0]) params.start_at = dateRange.value[0].toISOString()
  if (dateRange.value?.[1]) params.end_at = dateRange.value[1].toISOString()
  for (const [key, value] of Object.entries(filters)) if (value !== undefined && value !== null && value !== '') params[key] = value
  return params
}

async function loadCatalogs() {
  try {
    const [projects, models] = await Promise.all([aiMonitoring.listProjects(), aiMonitoring.listModels()])
    projectCatalog.value = unwrap(projects)?.items || []
    modelCatalog.value = unwrap(models)?.items || []
  } catch (error) {
    console.warn('Failed to load monitoring catalogs:', error)
  }
}

async function loadAll() {
  void loadObservabilityRuntime()
  void aiMonitoring.getExecutors().then(value => { const data=unwrap(value);executors.value = data?.items || [];executorQueues.value=data?.queue_depths || {} }).catch(() => { executors.value = [];executorQueues.value={} })
  loading.value = true
  loadError.value = ''
  const params = queryParams()
  try {
    const [summaryData, trendData, breakdownData, projectsData, modelsData, tracesData, healthData] = await Promise.all([
      aiMonitoring.getSummary(params), aiMonitoring.getTrend(params), aiMonitoring.getBreakdown(params),
      aiMonitoring.listProjects(params), aiMonitoring.listModels(params),
      aiMonitoring.listTraces({ ...params, page: tracePage.value, page_size: 20 }), aiMonitoring.getHealth(params),
    ])
    summary.value = unwrap(summaryData) || {}
    trend.value = unwrap(trendData) || { items: [] }
    breakdown.value = unwrap(breakdownData) || { by_call_kind: [], by_agent_role: [] }
    projectUsage.value = unwrap(projectsData) || { items: [] }
    modelUsage.value = unwrap(modelsData) || { items: [] }
    traceData.value = unwrap(tracesData) || { items: [], total: 0, page: tracePage.value, page_size: 20 }
    health.value = unwrap(healthData) || {}
  } catch (error) {
    loadError.value = error?.message || t('监测数据加载失败')
  } finally {
    loading.value = false
  }
}

function changeTracePage(page) { tracePage.value = page; void loadAll() }
function openTrace(record) {
  const trace = record || {}
  if (!trace.root_trace_id || !trace.project_id) return
  selectedRootTraceId.value = trace.root_trace_id
  selectedTraceProjectId.value = Number(trace.project_id)
  executionModalOpen.value = true
}
function unwrap(value) { return value?.data?.data ?? value?.data ?? value }
</script>

<style scoped>
/* 宽度交给宿主（右栏标签只有 ~700px，不能再写 min-width: 1120px 把筛选挤没）。 */
.monitoring-page { position: relative; min-width: 0; min-height: 100%; display: flex; flex-direction: column; background: #fff; color: #344054;
  /* 用户 2026-09-30（布局规范）：页面留白统一 14/16/12（原来完全没有内边距，内容贴边）。 */
  padding: 14px 16px 12px; }
.monitoring-header { flex: 0 0 auto; display: flex; flex-direction: column; gap: 8px; padding: 12px 16px; border-bottom: 1px solid #e6eaf0; background: #fff; }
.monitoring-title { min-width: 0; display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; }
.monitoring-header h1 { margin: 0; color: #1d2939; font-size: 16px; font-weight: 600; }
.monitoring-title span { color: #98a2b3; font-size: 10px; }
.monitoring-refresh-hint { padding: 1px 6px; border-radius: 4px; background: #ecfdf3; color: #027a48; font-size: 9px; font-style: normal; }
.monitoring-filter-row { min-width: 0; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
/* 预设按钮：紧凑分段控件（不用左侧竖条，用底色表示选中）。 */
.range-presets { display: inline-flex; flex-wrap: wrap; gap: 4px; }
.range-preset { padding: 3px 8px; border: 1px solid #e0e6ee; border-radius: 999px; background: #fff; color: #475467; font-size: 11px; cursor: pointer; }
.range-preset:hover { border-color: #b9c7e4; color: #175cd3; }
.range-preset.active { border-color: #c7d7fe; background: #eef4ff; color: #175cd3; font-weight: 600; }
.ghost-button { padding: 3px 9px; border: 1px solid #e0e6ee; border-radius: 6px; background: #fff; color: #475467; font-size: 11px; cursor: pointer; }
.ghost-button:hover { border-color: #b9c7e4; color: #175cd3; }
.ghost-button.active { border-color: #c7d7fe; background: #f5f8ff; color: #175cd3; }
.refresh-button { width: 26px; height: 26px; display: grid; place-items: center; border: 1px solid #d0d5dd; border-radius: 5px; background: #fff; color: #667085; cursor: pointer; }
.refresh-button:hover { color: #175cd3; border-color: #84adff; }
/* 选择器在窄栏里按比例压缩，但保留最小可用宽度。 */
.monitoring-filter-row :deep(.range-picker) { width: 220px; min-width: 180px; }
.monitoring-filter-row :deep(.filter-select) { width: 132px; min-width: 110px; }
.monitoring-filter-row.advanced { padding-top: 2px; border-top: 1px dashed #eef1f6; }
.monitoring-tabs { min-height: 0; flex: 1; display: flex; flex-direction: column; }
.monitoring-tabs :deep(> .ant-tabs-nav) { flex: 0 0 auto; margin: 0; padding: 0 16px; border-bottom: 1px solid #e6eaf0; }
.monitoring-tabs :deep(> .ant-tabs-nav .ant-tabs-tab) { padding: 10px 0; font-size: 11px; }
.monitoring-tabs :deep(> .ant-tabs-content-holder) { min-height: 0; flex: 1; overflow: auto; }
.monitoring-error { position: fixed; z-index: 20; right: 20px; bottom: 18px; display: flex; align-items: center; gap: 12px; padding: 9px 12px; border: 1px solid #fecdca; border-radius: 5px; background: #fff8f7; color: #b42318; box-shadow: 0 8px 20px rgb(16 24 40 / 10%); font-size: 10px; }
.monitoring-error button { padding: 0; border: 0; background: transparent; color: #175cd3; cursor: pointer; }
</style>

