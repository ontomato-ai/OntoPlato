<template>
  <a-modal
    :open="open"
    :width="'min(720px, calc(100vw - 32px))'"
    :footer="null"
    :mask-closable="false"
    :keyboard="false"
    title="导出 SQL"
    @cancel="requestClose"
  >
    <div class="sql-export-progress">
      <header class="sql-export-head">
        <div>
          <span>目标系统</span>
          <strong>{{ target?.name || target?.target_key || '-' }}</strong>
        </div>
        <a-tag :color="includeData ? 'blue' : 'default'">{{ includeData ? '结构和数据' : '仅结构' }}</a-tag>
      </header>

      <div class="sql-export-overall">
        <a-progress
          :percent="percent"
          :status="progressStatus"
          :show-info="false"
          size="small"
        />
        <div class="sql-export-summary">
          <strong>{{ phaseText }}</strong>
          <span>表 {{ doneCount }} / {{ tables.length }}</span>
          <span>{{ rowsTotal.toLocaleString() }} 行</span>
          <span>{{ bytesText }}</span>
        </div>
      </div>

      <a-alert
        v-if="error"
        type="error"
        show-icon
        class="sql-export-alert"
        :message="error"
      />

      <a-alert
        v-else-if="done && failedCount"
        type="warning"
        show-icon
        class="sql-export-alert"
        :message="`导出完成，但有 ${failedCount} 张表失败`"
        description="失败表已在下方的表清单中标红；下载文件末尾也会标记 DATAGOV_EXPORT_INCOMPLETE。"
      />

      <div v-if="tables.length" ref="listRef" class="sql-export-tables">
        <article
          v-for="table in tables"
          :key="table.name"
          class="sql-export-table"
          :class="{
            'is-running': table.status === 'running',
            'is-done': table.status === 'done',
            'is-failed': table.status === 'failed',
          }"
        >
          <div class="sql-export-table-main">
            <span class="sql-export-dot" />
            <strong :title="table.name">{{ table.name }}</strong>
            <em>{{ tableStatusText(table) }}</em>
          </div>
          <div class="sql-export-table-meta">
            <span v-if="table.planned">计划表 · 目标未物化</span>
            <span v-else-if="table.rows !== null">{{ table.rows.toLocaleString() }} 行</span>
            <span v-if="table.error" class="sql-export-table-error">{{ table.error }}</span>
          </div>
        </article>
      </div>
      <a-empty v-else-if="!running" description="还没有解析到表结构" />
      <p v-else class="sql-export-waiting">正在连接目标、读取表结构…</p>

      <div v-if="done" class="sql-export-result">
        <div>
          <strong>{{ filename }}</strong>
          <span>{{ doneCount }} 张表 · {{ rowsTotal.toLocaleString() }} 行 · {{ bytesText }}</span>
        </div>
        <a-button type="primary" size="small" @click="downloadFile">重新下载</a-button>
      </div>

      <footer class="sql-export-actions">
        <a-button v-if="running" danger :loading="cancelling" @click="cancelExport">取消导出</a-button>
        <a-button v-if="!running" @click="close">关闭</a-button>
      </footer>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  buildPluginRuntimeContextUrl,
} from '@/utils/projectRequestContext.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  target: { type: Object, default: null },
  includeData: { type: Boolean, default: true },
  dataFormat: { type: String, default: 'insert' },
})
const emit = defineEmits(['update:open', 'completed'])

const running = ref(false)
const done = ref(false)
const cancelling = ref(false)
const error = ref('')
const tables = ref([])
const rowsTotal = ref(0)
const bytes = ref(0)
const filename = ref('')
const blob = ref(null)
const percent = ref(0)
const currentTable = ref('')
const listRef = ref(null)
let controller = null
let tableMap = new Map()

const doneCount = computed(() => tables.value.filter(table => table.status === 'done').length)
const failedCount = computed(() => tables.value.filter(table => table.status === 'failed').length)
const progressStatus = computed(() => {
  if (error.value) return 'exception'
  if (failedCount.value) return 'warning'
  return done.value ? 'success' : undefined
})
const phaseText = computed(() => {
  if (error.value) return '导出失败'
  if (done.value) return failedCount.value ? '导出完成，部分表失败' : '导出完成'
  if (currentTable.value) return `正在导出：${currentTable.value}`
  if (tables.value.length) return '正在准备表数据…'
  return '正在连接目标、读取表结构…'
})
const bytesText = computed(() => {
  if (bytes.value < 1024) return `${bytes.value} B`
  if (bytes.value < 1024 * 1024) return `${(bytes.value / 1024).toFixed(1)} KB`
  return `${(bytes.value / 1024 / 1024).toFixed(1)} MB`
})

function tableStatusText(table) {
  if (table.status === 'done') return '已完成'
  if (table.status === 'failed') return '失败'
  if (table.status === 'running') return '导出中'
  return '等待'
}

function reset() {
  controller?.abort()
  controller = null
  running.value = false
  done.value = false
  cancelling.value = false
  error.value = ''
  tables.value = []
  tableMap = new Map()
  rowsTotal.value = 0
  bytes.value = 0
  filename.value = ''
  blob.value = null
  percent.value = 0
  currentTable.value = ''
}

function ensureTable(name) {
  const key = String(name || '').trim()
  if (!key) return null
  if (!tableMap.has(key)) {
    // 必须让 Map 与数组持有同一个响应式对象：只把原始对象放进 Map 再改它，
    // 数组里的 Proxy 不会收到变更，doneCount/failedCount 会一直停在 0。
    const item = reactive({ name: key, status: 'waiting', rows: null, error: '', planned: false })
    tableMap.set(key, item)
    tables.value.push(item)
  }
  return tableMap.get(key)
}

function updatePercent() {
  if (!tables.value.length) return
  const finished = tables.value.filter(table => ['done', 'failed'].includes(table.status)).length
  percent.value = done.value ? 100 : Math.min(99, Math.round((finished / tables.value.length) * 100))
}

function consumeLine(rawLine) {
  const line = String(rawLine || '').trimEnd()
  if (!line.startsWith('--')) return
  let match = /^-- table (.+)$/.exec(line)
  if (match) {
    ensureTable(match[1])
    updatePercent()
    return
  }
  match = /^-- planned table not materialized in target: (.+)$/.exec(line)
  if (match) {
    const table = ensureTable(match[1])
    if (table) {
      table.planned = true
      table.status = 'done'
    }
    updatePercent()
    return
  }
  match = /^-- data (.+)$/.exec(line)
  if (match) {
    const table = ensureTable(match[1])
    if (table) {
      table.status = 'running'
      currentTable.value = table.name
    }
    return
  }
  match = /^-- rows exported (.+): (\d+)$/.exec(line)
  if (match) {
    const table = ensureTable(match[1])
    if (table) {
      table.status = 'done'
      table.rows = Number(match[2] || 0)
      rowsTotal.value += table.rows
      currentTable.value = ''
    }
    updatePercent()
    return
  }
  match = /^-- table data failed (.+?) after (\d+) rows: (.*)$/.exec(line)
  if (match) {
    const table = ensureTable(match[1])
    if (table) {
      table.status = 'failed'
      table.rows = Number(match[2] || 0)
      table.error = String(match[3] || '').trim()
      rowsTotal.value += table.rows
      currentTable.value = ''
    }
    updatePercent()
    return
  }
  if (/^-- DATAGOV_EXPORT_INCOMPLETE=/.test(line)) {
    // 最终状态由流结束统一收口，这里只作为成功标记。
  }
}

function finishExport() {
  currentTable.value = ''
  for (const table of tables.value) {
    if (table.status === 'waiting') table.status = 'done'
    if (table.status === 'running') table.status = 'done'
  }
  updatePercent()
  percent.value = 100
  done.value = true
  running.value = false
  blob.value = new Blob(blobParts, { type: 'application/sql;charset=utf-8' })
  filename.value = buildFilename()
  downloadFile()
  if (failedCount.value) {
    message.warning(`SQL 已下载，${failedCount.value} 张表读取失败，请查看文件末尾`)
  } else {
    message.success('SQL 导出完成，已开始下载')
  }
  emit('completed')
}

let blobParts = []

function buildFilename() {
  const prefix = String(props.target?.target_type || '').toLowerCase() === 'dm' ? 'dm' : 'postgresql'
  const name = String(props.target?.name || props.target?.id || 'target').replace(/[\\/:*?"<>|]/g, '_')
  return `${prefix}-${name}.sql`
}

function downloadFile() {
  if (!blob.value) return
  const url = URL.createObjectURL(blob.value)
  const link = document.createElement('a')
  link.href = url
  link.download = filename.value || 'export.sql'
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function cancelExport() {
  cancelling.value = true
  controller?.abort()
}

function requestClose() {
  if (running.value) {
    cancelExport()
    return
  }
  close()
}

function close() {
  controller?.abort()
  controller = null
  emit('update:open', false)
}

async function startExport() {
  if (!props.projectId || !props.target?.id) return
  reset()
  blobParts = []
  running.value = true
  controller = new AbortController()
  const base = import.meta.env.VITE_API_BASE_URL || '/api'
  const params = new URLSearchParams({
    project_id: String(props.projectId),
    include_data: String(Boolean(props.includeData)),
    data_format: String(props.dataFormat || 'insert'),
  })
  const token = sessionStorage.getItem('standaloneAccessToken') || localStorage.getItem('accessToken')
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  headers['X-Project-Id'] = String(props.projectId)
  const contextUrl = buildPluginRuntimeContextUrl(props.projectId, window.location)
  if (contextUrl) headers['X-Plugin-Runtime-Context-Url'] = contextUrl

  try {
    const response = await fetch(`${base}/v1/application/targets/${props.target.id}/export-sql?${params.toString()}`, {
      method: 'GET',
      headers,
      signal: controller.signal,
    })
    if (!response.ok) {
      const text = await response.text().catch(() => '')
      let detail = text
      try {
        const payload = JSON.parse(text)
        detail = payload.detail || payload.message || text
      } catch {
        // 保持原始文本
      }
      throw new Error(detail || `导出失败（HTTP ${response.status}）`)
    }
    if (!response.body) {
      const buffer = await response.arrayBuffer()
      blobParts.push(new Uint8Array(buffer))
      finishExport()
      return
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let lineBuffer = ''
    while (true) {
      const { done: streamDone, value } = await reader.read()
      if (streamDone) break
      if (!value) continue
      blobParts.push(value)
      bytes.value += value.byteLength
      lineBuffer += decoder.decode(value, { stream: true })
      let newlineIndex = lineBuffer.indexOf('\n')
      while (newlineIndex >= 0) {
        consumeLine(lineBuffer.slice(0, newlineIndex))
        lineBuffer = lineBuffer.slice(newlineIndex + 1)
        newlineIndex = lineBuffer.indexOf('\n')
      }
    }
    lineBuffer += decoder.decode()
    if (lineBuffer.trim()) consumeLine(lineBuffer)
    finishExport()
  } catch (err) {
    if (err?.name === 'AbortError') {
      error.value = '已取消导出'
    } else {
      error.value = err?.message || 'SQL 导出失败'
      message.error(error.value)
    }
    running.value = false
    cancelling.value = false
    percent.value = 0
  }
}

watch(currentTable, async name => {
  if (!name) return
  await nextTick()
  const active = listRef.value?.querySelector('.sql-export-table.is-running')
  active?.scrollIntoView({ block: 'nearest' })
})

watch(() => props.open, value => {
  if (value) startExport()
  else {
    controller?.abort()
    controller = null
  }
})

onBeforeUnmount(() => {
  controller?.abort()
})
</script>

<style scoped>
.sql-export-progress {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.sql-export-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.sql-export-head > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.sql-export-head span {
  color: #94a3b8;
  font-size: 10.5px;
}
.sql-export-head strong {
  color: #111827;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.sql-export-overall {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 9px 10px;
  border-radius: 9px;
  background: #f8fafc;
}
.sql-export-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 12px;
  color: #64748b;
  font-size: 10.5px;
}
.sql-export-summary strong {
  color: #334155;
  font-size: 11.5px;
  font-weight: 600;
}
.sql-export-alert {
  margin: 0;
}
.sql-export-tables {
  display: grid;
  gap: 5px;
  max-height: 280px;
  overflow-y: auto;
  padding-right: 2px;
}
.sql-export-table {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 9px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #fff;
}
.sql-export-table.is-running {
  border-color: #bfdbfe;
  background: #eff6ff;
}
.sql-export-table.is-done {
  border-color: #dcfce7;
}
.sql-export-table.is-failed {
  border-color: #fecdd3;
  background: #fff7f8;
}
.sql-export-table-main {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.sql-export-dot {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #cbd5e1;
}
.sql-export-table.is-running .sql-export-dot {
  background: #3b82f6;
}
.sql-export-table.is-done .sql-export-dot {
  background: #22c55e;
}
.sql-export-table.is-failed .sql-export-dot {
  background: #ef4444;
}
.sql-export-table-main strong {
  min-width: 0;
  flex: 1;
  color: #334155;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sql-export-table-main em {
  flex: 0 0 auto;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
}
.sql-export-table-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 8px;
  color: #94a3b8;
  font-size: 10px;
  line-height: 1.4;
}
.sql-export-table-error {
  color: #be123c;
  overflow-wrap: anywhere;
}
.sql-export-waiting {
  margin: 0;
  padding: 12px;
  color: #94a3b8;
  font-size: 11px;
  text-align: center;
}
.sql-export-result {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #ecfdf5;
}
.sql-export-result > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.sql-export-result strong {
  overflow: hidden;
  color: #065f46;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sql-export-result span {
  color: #047857;
  font-size: 10px;
}
.sql-export-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 2px;
}
</style>
