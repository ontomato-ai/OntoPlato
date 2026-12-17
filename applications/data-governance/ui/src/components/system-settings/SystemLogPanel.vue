<script setup>
import { computed, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import dayjs from 'dayjs'
import { ReloadOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { t } from '@/i18n'
import { formatAppDateTime } from '@/utils/time.js'

defineProps({ embedded: Boolean })

const catalog = ref({ services: [], source: {} })
const catalogError = ref('')
const selectedService = ref('all')
const selectedLevel = ref('all')
const keyword = ref('')
const hideNoise = ref(true)
const limit = ref(300)
const timeRange = ref(null)
const realtime = ref(true)
const entries = ref([])
const result = ref({ level_counts: { info: 0, warning: 0, error: 0 } })
const loading = ref(false)
const hasLoadedLogs = ref(false)
const loadError = ref('')
const logViewport = ref(null)

let pollTimer = null
let keywordTimer = null
let requestSequence = 0
let requestController = null
const catalogController = new AbortController()
let disposed = false

const levelOptions = [
  { value: 'all', label: t('全部类型') },
  { value: 'error', label: t('错误') },
  { value: 'warning', label: t('告警') },
  { value: 'info', label: t('信息') },
]

const limitOptions = [
  { value: 100, label: t('最近 100 条') },
  { value: 300, label: t('最近 300 条') },
  { value: 500, label: t('最近 500 条') },
  { value: 1000, label: t('最近 1000 条') },
]

const sourceNote = computed(() => catalog.value?.source?.note || '')
const serviceOptions = computed(() => {
  const groups = (catalog.value.services || []).map(service => ({
    key: service.key,
    label: service.label || service.key,
    options: [
      { value: service.key, label: t('整个容器') },
      ...(service.roles || []).map(role => ({
        value: `${service.key}::${role.key}`,
        label: `${t('角色')} · ${role.label || role.key}`,
      })),
    ],
  }))
  return [
    { label: t('全部容器'), options: [{ value: 'all', label: t('全部容器') }] },
    ...groups,
  ]
})

function splitSelectedSource(value) {
  const [service, role = ''] = String(value || 'all').split('::', 2)
  return { service, role }
}

const selectedServiceLabel = computed(() => {
  const { service: serviceKey, role: roleKey } = splitSelectedSource(selectedService.value)
  if (serviceKey === 'all') return t('全部容器')
  const service = (catalog.value.services || []).find(item => item.key === serviceKey)
  if (!service) return serviceKey
  if (!roleKey) return service.label || serviceKey
  const role = (service.roles || []).find(item => item.key === roleKey)
  return `${service.label || serviceKey} / ${role?.label || roleKey}`
})

const windowLabel = computed(() => {
  const start = result.value?.window?.start
  const end = result.value?.window?.end
  if (!start || !end) return ''
  return `${formatLogTime(start)} - ${formatLogTime(end)}`
})

const statusText = computed(() => {
  if (!hasLoadedLogs.value && !loadError.value) return t('正在读取日志…')
  if (loadError.value) return t('读取失败')
  if (realtime.value) return t('实时更新中')
  return t('已暂停实时更新')
})

function formatLogTime(value) {
  if (!value) return '-'
  return formatAppDateTime(value, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
}

function levelLabel(level) {
  if (level === 'ERROR') return t('错误')
  if (level === 'WARNING') return t('告警')
  return t('信息')
}

function levelClass(level) {
  if (level === 'ERROR') return 'is-error'
  if (level === 'WARNING') return 'is-warning'
  return 'is-info'
}

function levelColor(level) {
  if (level === 'ERROR') return 'red'
  if (level === 'WARNING') return 'orange'
  return 'blue'
}

function shortLogger(value) {
  const text = String(value || '')
  if (!text) return ''
  const parts = text.split('.')
  return parts.slice(-2).join('.')
}

function isNearBottom() {
  const node = logViewport.value
  if (!node) return true
  return node.scrollHeight - node.scrollTop - node.clientHeight < 80
}

function scrollToBottom() {
  nextTick(() => {
    const node = logViewport.value
    if (node) node.scrollTop = node.scrollHeight
  })
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function startPolling() {
  stopPolling()
  if (!realtime.value) return
  pollTimer = setInterval(() => {
    void loadLogs({ fromPolling: true })
  }, 4000)
}

function currentWindow() {
  if (!realtime.value && timeRange.value?.length === 2) {
    return [timeRange.value[0], timeRange.value[1]]
  }
  return [dayjs().subtract(30, 'minute'), dayjs()]
}

async function loadCatalog() {
  try {
    const data = await api.systemLogs.getCatalog(catalogController.signal)
    if (disposed) return
    catalog.value = data || { services: [], source: {} }
  } catch (error) {
    if (disposed) return
    catalogError.value = error?.message || t('日志服务目录读取失败')
  }
}

async function loadLogs({ fromPolling = false, forceScroll = false } = {}) {
  if (disposed || (fromPolling && (requestController || document.hidden))) return
  const [start, end] = currentWindow()
  const shouldStick = isNearBottom()
  const sequence = ++requestSequence
  requestController?.abort()
  const controller = new AbortController()
  requestController = controller
  loading.value = !fromPolling
  try {
    const { service: serviceKey, role: roleKey } = splitSelectedSource(selectedService.value)
    const data = await api.systemLogs.list({
      service: serviceKey,
      role: roleKey || undefined,
      level: selectedLevel.value,
      start: start.toISOString(),
      end: end.toISOString(),
      keyword: keyword.value.trim() || undefined,
      hide_noise: hideNoise.value,
      limit: limit.value,
    }, controller.signal)
    if (sequence !== requestSequence) return
    entries.value = Array.isArray(data?.entries) ? data.entries : []
    result.value = data || result.value
    hasLoadedLogs.value = true
    loadError.value = ''
    if (forceScroll || (realtime.value && shouldStick)) scrollToBottom()
  } catch (error) {
    if (sequence !== requestSequence) return
    loadError.value = error?.message || t('日志读取失败')
  } finally {
    if (sequence === requestSequence) {
      requestController = null
      loading.value = false
    }
  }
}

function resumeRealtime() {
  realtime.value = true
  timeRange.value = null
  startPolling()
  void loadLogs()
}

function freezeWithRange(value) {
  timeRange.value = value?.length === 2 ? value : null
  realtime.value = false
  stopPolling()
  void loadLogs({ forceScroll: true })
}

function selectPreset(minutes) {
  freezeWithRange([dayjs().subtract(minutes, 'minute'), dayjs()])
}

function handleRangeChange(value) {
  if (value?.length === 2) {
    freezeWithRange(value)
  } else {
    resumeRealtime()
  }
}

function refreshNow() {
  void loadLogs()
}

watch(selectedService, () => { void loadLogs() })
watch(selectedLevel, () => { void loadLogs() })
watch(hideNoise, () => { void loadLogs() })
watch(limit, () => { void loadLogs() })
watch(keyword, () => {
  if (keywordTimer) clearTimeout(keywordTimer)
  keywordTimer = setTimeout(() => { void loadLogs() }, 350)
})

onMounted(async () => {
  void loadCatalog()
  await loadLogs({ forceScroll: true })
  if (disposed) return
  startPolling()
})

onBeforeUnmount(() => {
  disposed = true
  requestSequence += 1
  catalogController.abort()
  requestController?.abort()
  stopPolling()
  if (keywordTimer) clearTimeout(keywordTimer)
})
</script>

<template>
  <section class="system-log-panel" :class="{ 'is-embedded': embedded }">
    <header class="panel-heading">
      <div>
        <h2>{{ t('日志管理') }}</h2>
        <p>{{ t('按服务和日志级别查看治数容器运行情况；选择时间范围后会自动暂停实时更新。') }}</p>
      </div>
      <div class="live-state" :class="{ paused: !realtime || !hasLoadedLogs, 'is-failed': loadError }" role="status">
        <span class="live-dot" aria-hidden="true" />
        <span>{{ statusText }}</span>
      </div>
    </header>

    <div class="filter-card">
      <div class="filter-row primary">
        <label class="filter-field service-field">
          <span>{{ t('容器 / 角色') }}</span>
          <a-select
            v-model:value="selectedService"
            :options="serviceOptions"
            :placeholder="t('全部容器')"
            show-search
            option-filter-prop="label"
          />
        </label>
        <label class="filter-field level-field">
          <span>{{ t('类型') }}</span>
          <a-select v-model:value="selectedLevel" :options="levelOptions" />
        </label>
        <label class="filter-field search-field">
          <span>{{ t('关键词') }}</span>
          <a-input
            v-model:value="keyword"
            allow-clear
            :placeholder="t('搜索功能、接口、模块或报错内容')"
          />
        </label>
        <label class="filter-field range-field">
          <span>{{ t('时间段') }}</span>
          <a-range-picker
            :value="timeRange"
            show-time
            format="YYYY-MM-DD HH:mm:ss"
            :allow-clear="true"
            @change="handleRangeChange"
          />
        </label>
      </div>

      <div class="filter-row secondary">
        <div class="quick-ranges">
          <span class="muted">{{ t('快捷时间') }}</span>
          <a-button size="small" @click="selectPreset(15)">{{ t('近 15 分钟') }}</a-button>
          <a-button size="small" @click="selectPreset(60)">{{ t('近 1 小时') }}</a-button>
          <a-button size="small" @click="selectPreset(360)">{{ t('近 6 小时') }}</a-button>
          <a-button size="small" @click="selectPreset(1440)">{{ t('近 24 小时') }}</a-button>
          <a-button size="small" @click="selectPreset(10080)">{{ t('近 7 天') }}</a-button>
          <a-button v-if="!realtime" size="small" type="primary" ghost @click="resumeRealtime">
            {{ t('恢复实时') }}
          </a-button>
        </div>
        <div class="filter-actions">
          <label class="noise-toggle">
            <a-switch v-model:checked="hideNoise" size="small" />
            <span>{{ t('隐藏健康检查/静态资源') }}</span>
          </label>
          <a-select v-model:value="limit" :options="limitOptions" size="small" class="limit-select" />
          <a-button :loading="loading" size="small" @click="refreshNow">
            <template #icon><ReloadOutlined /></template>
            {{ t('刷新') }}
          </a-button>
        </div>
      </div>
    </div>

    <div class="summary-strip">
      <div class="summary-item service">
        <span>{{ t('当前服务') }}</span>
        <strong>{{ selectedServiceLabel }}</strong>
      </div>
      <div class="summary-item count info">
        <span>{{ t('信息') }}</span>
        <strong>{{ result.level_counts?.info || 0 }}</strong>
      </div>
      <div class="summary-item count warning">
        <span>{{ t('告警') }}</span>
        <strong>{{ result.level_counts?.warning || 0 }}</strong>
      </div>
      <div class="summary-item count error">
        <span>{{ t('错误') }}</span>
        <strong>{{ result.level_counts?.error || 0 }}</strong>
      </div>
      <div class="summary-item window">
        <span>{{ t('显示区间') }}</span>
        <strong>{{ windowLabel }}</strong>
      </div>
    </div>

    <div v-if="sourceNote" class="source-note">
      <span>{{ sourceNote }}</span>
      <span v-if="result.hidden_noise > 0">{{ t('已隐藏 {0} 条低价值日志', [result.hidden_noise]) }}</span>
      <span v-if="result.truncated">{{ t('结果较多，当前显示区间内最近 {0} 条', [limit]) }}</span>
    </div>

    <a-alert
      v-if="loadError || catalogError"
      class="log-error"
      :type="loadError ? 'error' : 'warning'"
      show-icon
      :message="loadError || catalogError"
    />

    <div ref="logViewport" class="log-viewport">
      <div v-if="loading && !entries.length" class="log-empty">
        <a-spin />
        <span>{{ t('正在读取日志…') }}</span>
      </div>
      <a-empty
        v-else-if="!entries.length"
        class="log-empty"
        :description="t('当前筛选条件下没有日志')"
      />
      <article
        v-for="(entry, index) in entries"
        :key="`${entry.time}-${entry.service}-${index}`"
        class="log-entry"
        :class="levelClass(entry.level)"
      >
        <div class="log-meta">
          <time :datetime="entry.time">{{ formatLogTime(entry.time) }}</time>
          <a-tag :color="levelColor(entry.level)" class="level-tag">{{ levelLabel(entry.level) }}</a-tag>
          <a-tag class="service-tag">{{ entry.service_label || entry.service }}</a-tag>
          <a-tag v-if="entry.role && entry.role !== entry.service" class="role-tag">
            {{ entry.role_label || entry.role }}
          </a-tag>
          <span v-if="entry.event" class="event-label" :title="entry.event">{{ entry.event }}</span>
          <span v-if="entry.logger" class="module-tag" :title="entry.logger">
            {{ t('模块') }} · {{ entry.module_label || shortLogger(entry.logger) }}
          </span>
          <span v-if="entry.request_id" class="request-label">req {{ entry.request_id }}</span>
          <span v-if="entry.container" class="container-label">{{ entry.container }}</span>
        </div>
        <pre class="log-message">{{ entry.message }}</pre>
        <details v-if="entry.traceback" class="traceback">
          <summary>{{ t('查看异常堆栈') }}</summary>
          <pre>{{ entry.traceback }}</pre>
        </details>
      </article>
    </div>
  </section>
</template>

<style scoped>
.system-log-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  min-height: 0;
  container-type: inline-size;
}

.system-log-panel.is-embedded {
  flex: 1 1 0;
  width: 100%;
  box-sizing: border-box;
  padding: 14px 16px 12px;
  background: #f8fafc;
  overflow: auto;
}

.system-log-panel.is-embedded > :not(.log-viewport) {
  flex: none;
}

.panel-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 16px;
}

.panel-heading > div:first-child {
  flex: 1 1 220px;
  min-width: 0;
}

.panel-heading h2 {
  margin: 0;
  color: #182230;
  font-size: 20px;
  font-weight: 650;
}

.panel-heading p {
  margin: 6px 0 0;
  color: #667085;
  font-size: 13px;
}

.live-state {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
  padding: 7px 11px;
  border: 1px solid #b7ebd0;
  border-radius: 999px;
  background: #f0fdf4;
  color: #067647;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  margin-inline-start: auto;
}

.live-state.paused {
  border-color: #d0d5dd;
  background: #f9fafb;
  color: #667085;
}

.live-state.is-failed {
  border-color: #fed7aa;
  background: #fff7ed;
  color: #9a3412;
}

.live-dot {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}

.filter-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid #e4e7ec;
  border-radius: 12px;
  background: #fff;
}

.filter-row {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}

.filter-row.secondary {
  justify-content: space-between;
}

.filter-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  color: #475467;
  font-size: 12px;
  font-weight: 600;
}

.service-field { width: 240px; }
.level-field { width: 128px; }
.search-field { flex: 1 1 260px; min-width: 220px; }
.range-field :deep(.ant-picker) { width: 350px; }

.quick-ranges,
.filter-actions,
.noise-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.noise-toggle {
  color: #475467;
  font-size: 12px;
  font-weight: 500;
}

.limit-select { width: 116px; }
.muted { color: #667085; font-size: 12px; }

.summary-strip {
  display: grid;
  grid-template-columns: minmax(150px, 1.5fr) repeat(3, minmax(78px, 0.6fr));
  gap: 8px;
}

.summary-item {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 4px;
  min-width: 0;
  min-height: 62px;
  padding: 9px 12px;
  border: 1px solid #e4e7ec;
  border-radius: 10px;
  background: #fff;
}

.summary-item span {
  color: #667085;
  font-size: 12px;
  line-height: 1.35;
  white-space: normal;
}

.summary-item strong {
  max-width: 100%;
  color: #101828;
  font-size: 14px;
  line-height: 1.35;
  overflow-wrap: anywhere;
  white-space: normal;
}

.summary-item.count { align-items: center; }
.summary-item.count strong { font-size: 22px; line-height: 1; }
.summary-item.count.info strong { color: #175cd3; }
.summary-item.count.warning strong { color: #b54708; }
.summary-item.count.error strong { color: #b42318; }
.summary-item.window {
  grid-column: 1 / -1;
  flex-direction: row;
  align-items: center;
  min-height: auto;
  gap: 12px;
  padding-block: 8px;
}
.summary-item.window span { flex: 0 0 auto; }
.summary-item.window strong { font-size: 12px; font-weight: 600; }

.source-note {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  padding: 8px 11px;
  border-radius: 8px;
  background: #f8fafc;
  color: #667085;
  font-size: 12px;
}

.source-note span:last-child:not(:first-child) {
  color: #475467;
}

.log-error { margin: 0; }

.log-viewport {
  flex: 1;
  min-height: 430px;
  max-height: calc(100vh - 430px);
  overflow: auto;
  border: 1px solid #1e293b;
  border-radius: 12px;
  background: #0b1220;
  box-shadow: inset 0 1px 0 rgb(255 255 255 / 3%);
}

.system-log-panel.is-embedded > .log-viewport {
  min-height: 240px;
  max-height: none;
}

.log-entry {
  padding: 10px 12px 11px;
  border-bottom: 1px solid rgb(148 163 184 / 12%);
  color: #dbeafe;
  font-family: "Cascadia Code", Consolas, "SFMono-Regular", Menlo, monospace;
  font-size: 12px;
  line-height: 1.55;
}

.log-entry:last-child { border-bottom: 0; }
.log-entry.is-error { background: rgb(180 35 24 / 9%); }
.log-entry.is-warning { background: rgb(181 71 8 / 7%); }

.log-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  margin-bottom: 5px;
}

.log-meta time {
  min-width: 160px;
  color: #94a3b8;
  font-variant-numeric: tabular-nums;
}

.level-tag,
.service-tag,
.role-tag { margin-inline-end: 0; }

.role-tag {
  border-color: rgb(167 139 250 / 35%);
  background: rgb(109 40 217 / 18%);
  color: #ddd6fe;
}

.event-label {
  max-width: 46%;
  overflow: hidden;
  padding: 1px 7px;
  border: 1px solid rgb(96 165 250 / 30%);
  border-radius: 5px;
  background: rgb(37 99 235 / 14%);
  color: #93c5fd;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.module-tag,
.request-label,
.container-label {
  max-width: 260px;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.module-tag {
  padding: 0 6px;
  border: 1px solid rgb(34 211 238 / 26%);
  border-radius: 5px;
  color: #a5f3fc;
  font-size: 11px;
}
.request-label { color: #c4b5fd; }
.container-label { margin-left: auto; color: #64748b; }

.log-message {
  margin: 0;
  color: #e2e8f0;
  font: inherit;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.is-error .log-message { color: #fecaca; }
.is-warning .log-message { color: #fed7aa; }

.traceback {
  margin-top: 7px;
  color: #94a3b8;
}

.traceback summary {
  cursor: pointer;
  user-select: none;
}

.traceback pre {
  max-height: 260px;
  overflow: auto;
  margin: 6px 0 0;
  padding: 9px;
  border-radius: 6px;
  background: rgb(2 6 23 / 65%);
  color: #cbd5e1;
  font: inherit;
  white-space: pre-wrap;
}

.log-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  height: 100%;
  min-height: 300px;
  color: #94a3b8;
}

.log-empty :deep(.ant-empty-description) { color: #94a3b8; }

@container (max-width: 660px) {
  .summary-strip { grid-template-columns: repeat(3, minmax(90px, 1fr)); }
  .summary-item.service { grid-column: 1 / -1; }
  .summary-item.window { grid-column: 1 / -1; }
  .range-field :deep(.ant-picker) { width: 310px; }
}

@container (max-width: 420px) {
  .service-field,
  .level-field,
  .range-field,
  .range-field :deep(.ant-picker) { width: 100%; }
  .search-field { min-width: 0; }
  .summary-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .summary-item.service,
  .summary-item.window { grid-column: 1 / -1; }
  .log-viewport { max-height: 60vh; }
  .container-label { margin-left: 0; }
}
</style>
