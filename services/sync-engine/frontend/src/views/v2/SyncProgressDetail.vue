<template>
  <section v-if="run" class="sync-progress-detail">
    <a-alert v-if="writeNotice" type="warning" show-icon :message="writeNotice" />
    <a-collapse v-if="schemaErrors.count" :bordered="false">
      <a-collapse-panel key="schema-errors" :header="`目标结构操作错误 ${schemaErrors.count} 项`">
        <p v-for="(problem, index) in schemaErrors.records" :key="index">{{ problem.message }}</p>
      </a-collapse-panel>
    </a-collapse>
    <IdentityConflictDetails v-for="report in conflictReports" :key="`${projectId}/${report.batchId}`"
      :project-id="projectId" :batch-id="report.batchId" :conflicts="report.filter" />
    <section v-if="runActive || progress.sourceRead !== null || progress.extraction" class="sync-live-progress" aria-label="同步进度">
      <header v-if="runActive">
        <span>当前阶段</span>
        <strong>{{ progress.label || (run.status === 'running' ? '等待执行进度' : '等待执行') }}</strong>
        <p v-if="progress.detail && progress.detail !== progress.label">{{ progress.detail }}</p>
      </header>
      <p v-if="progress.extraction" class="sync-source-position">{{ progress.extraction }}</p>
      <p v-if="progress.apiProgress" class="sync-source-position">{{ progress.apiProgress }}</p>
      <p v-if="progress.sourceTable" class="sync-source-position">
        源表 <template v-if="progress.sourceTable.index && progress.sourceTable.count">{{ progress.sourceTable.index }} / {{ progress.sourceTable.count }} · </template>{{ progress.sourceTable.name }}
        <template v-if="progress.sourceTable.read !== null"> · 本表已读取 {{ countText(progress.sourceTable.read) }} 行</template>
        <template v-if="progress.sourceTable.total !== null"> · {{ progress.sourceTable.estimated ? '预计' : '计划' }} {{ countText(progress.sourceTable.total) }} 行</template>
      </p>
      <dl class="sync-progress-metrics">
        <div><dt>源数据已读取</dt><dd>{{ countText(progress.sourceRead) }}<template v-if="progress.sourceRead !== null"> 行</template></dd></div>
        <div><dt>已转换并暂存</dt><dd>{{ outputCounts(progress.staged) }}</dd></div>
        <div v-if="runActive && (progress.released.objects !== null || progress.released.relations !== null)"><dt>已放行待目标确认</dt><dd>{{ outputCounts(progress.released) }}</dd></div>
        <div><dt>目标已确认写入</dt><dd>{{ outputCounts(progress.written) }}</dd></div>
      </dl>
    </section>
    <dl class="sync-timing" aria-label="同步耗时">
      <div><dt>{{ runActive ? '已耗时' : '总耗时' }}</dt><dd>{{ formatSyncDuration(timing.elapsed) }}</dd></div>
      <div v-if="runActive"><dt>预计剩余</dt><dd>暂无法估算</dd></div>
      <div v-if="progress.activityAt"><dt>最近进度更新</dt><dd>{{ formatTime(progress.activityAt) }}</dd></div>
    </dl>

    <section v-if="issueRows.length" class="sync-issue-panel">
      <header>
        <strong>发现 {{ issueRows.length }} 个问题</strong>
        <span>点击定位到对应表/关系；错误原文和日志过滤在下方。</span>
      </header>
      <button
        v-for="issue in issueRows"
        :key="issue.key"
        type="button"
        class="sync-issue-row"
        @click="focusIssue(issue)"
      >
        <span class="sync-issue-kind">{{ issue.kindLabel }}</span>
        <strong>{{ issue.label }}</strong>
        <em v-if="issue.failed">{{ issue.failed }} 行失败</em>
        <p v-if="issue.error">{{ issue.error }}</p>
      </button>
    </section>

    <a-collapse v-model:activeKey="activeKeys" ghost class="sync-progress-collapse">
      <a-collapse-panel key="detail">
        <template #header>
          <span class="sync-progress-title">同步明细</span>
          <span class="sync-progress-subtitle">
            对象表 {{ objectRows.length }} · 关系 {{ relationRows.length }}
          </span>
        </template>

        <a-tabs v-model:activeKey="activeTab" size="small" class="sync-progress-tabs">
          <a-tab-pane key="objects" :tab="`对象表 ${objectRows.length}`">
            <div v-if="objectRows.length" class="sync-class-list">
              <article
                v-for="row in objectRows"
                :key="row.key"
                :ref="el => setRowRef(row.key, el)"
                class="sync-class-row"
                :class="{ 'is-failed': rowHasIssue(row), 'is-focused': focusedRowKey === row.key }"
              >
                <div class="sync-class-row__head">
                  <div>
                    <strong>{{ row.sourceTable ? `${row.sourceTable} → ` : '' }}{{ row.label }}</strong>
                    <span>本体对象 {{ row.name }}</span>
                  </div>
                  <a-tag :color="rowMeta(row).color">{{ rowMeta(row).label }}</a-tag>
                </div>
                <SyncRecordProgress :row="row" :active="runActive" unit="个" />
                <div class="sync-class-row__meta">
                  <span>{{ countSummary(row) }}</span>
                  <span v-if="row.failed">失败 {{ row.failed }} 行</span>
                  <a-button v-if="rowHasIssue(row)" type="link" size="small" @click="openLogsFor(row)">在日志中定位</a-button>
                </div>
                <p v-if="row.error" class="sync-error-detail">{{ row.error }}</p>
              </article>
            </div>
            <a-empty v-else :description="emptyObjectText" />
          </a-tab-pane>

          <a-tab-pane key="relations" :tab="`关系 ${relationRows.length}`">
            <div v-if="relationRows.length" class="sync-class-list">
              <article
                v-for="row in relationRows"
                :key="row.key"
                :ref="el => setRowRef(row.key, el)"
                class="sync-class-row"
                :class="{ 'is-failed': rowHasIssue(row), 'is-focused': focusedRowKey === row.key }"
              >
                <div class="sync-class-row__head">
                  <div>
                    <strong>{{ row.label }}</strong>
                    <span v-if="row.from && row.to">{{ row.from }} → {{ row.to }}</span>
                  </div>
                  <a-tag :color="rowMeta(row).color">{{ rowMeta(row).label }}</a-tag>
                </div>
                <SyncRecordProgress :row="row" :active="runActive" unit="条" />
                <div class="sync-class-row__meta">
                  <span>{{ countSummary(row) }}</span>
                  <span v-if="row.failed">失败 {{ row.failed }} 条</span>
                  <a-button v-if="rowHasIssue(row)" type="link" size="small" @click="openLogsFor(row)">在日志中定位</a-button>
                </div>
                <p v-if="row.error" class="sync-error-detail">{{ row.error }}</p>
              </article>
            </div>
            <a-empty v-else :description="emptyRelationText" />
          </a-tab-pane>

          <!-- 2026-11-06：流式管道不展示静态 6 阶段清单；对象/关系/日志即真实过程。 -->
          <a-tab-pane key="logs" :tab="`日志 ${logRows.length}`">
            <a-input-search
              v-if="logRows.length || objectRows.length || relationRows.length"
              v-model:value="logKeyword"
              allow-clear
              placeholder="按表/关系名过滤日志"
              class="sync-log-search"
            />
            <div v-if="filteredRowSummaries.length || filteredLogRows.length" ref="logList" class="sync-log-list" :style="logHeight ? {maxHeight: `${logHeight}px`} : undefined">
              <div v-for="line in filteredRowSummaries" :key="line" class="sync-log-row"><span>当前明细</span><strong>{{ line }}</strong></div>

              <div v-for="log in filteredLogRows" :key="log.key" class="sync-log-row">
                <span>{{ formatTime(log.created_at) }}</span>
                <strong>{{ log.message }}<small v-if="stageActions[log.message]" class="stage-action">{{ stageActions[log.message] }}</small></strong>

              </div>
            </div>
            <a-empty v-else-if="!filteredRowSummaries.length" :description="logKeyword ? '没有匹配该表/关系的日志，请查看完整日志或执行器输出' : emptyLogText" />
          </a-tab-pane>
        </a-tabs>
      </a-collapse-panel>
    </a-collapse>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { formatSyncDuration, syncTiming } from '@/utils/syncTiming.js'
import { isSyncActive, syncProgressView, syncStepPayload } from '@/utils/syncProgress.js'
import { formatTime } from './v2Utils.js'
import IdentityConflictDetails from './IdentityConflictDetails.vue'
import SyncRecordProgress from './SyncRecordProgress.vue'
import { runWriteNotice, runSchemaOperationErrors } from '../../utils/syncRunAccounting.js'

// Explain the stage contract separately from the measured per-run counters.
const stageActions = {
  '进入阶段：准备源数据': '按发布版本的血缘定位源表和字段，分批读取并转换属性、对象 ID 和关系引用。',
  '进入阶段：准备关系数据': '按关系两端的对象 ID 整理引用，核对身份冲突和关联约束。',
  '进入阶段：连接目标系统': '打开目标连接，按发布模型准备对象表、关系字段或连接表。',
  '进入阶段：写入对象数据': '按目标表分批提交对象，汇总目标写入回执。流式运行在读取期间即可提交。',
  '进入阶段：写入关系数据': '按模型回填外键或写连接表。实际条数见关系明细。',
  '进入阶段：校验并完成': '结束目标写入，汇总对象、关系、失败记录和写入回执。',
}

const props = defineProps({
  run: { type: Object, default: null },
  projectId: [Number, String],
  scope: { type: Array, default: () => [] },
  defaultOpen: { type: Boolean, default: true },
})

const activeKeys = ref(props.defaultOpen ? ['detail'] : [])
const activeTab = ref('objects')
const logList = ref(null)
const logHeight = ref(0)
watch(logList, (el, _, cleanup) => {
  const drawer = el?.closest('.ant-drawer-body')
  if (!drawer) return
  const measure = () => {
    logHeight.value = Math.max(100, drawer.getBoundingClientRect().bottom - el.getBoundingClientRect().top - 24)
  }
  const observer = new ResizeObserver(measure)
  observer.observe(drawer)
  observer.observe(el.closest('.sync-progress-detail'))
  measure()
  cleanup(() => { observer.disconnect(); logHeight.value = 0 })
}, { flush: 'post' })
const logKeyword = ref('')
const focusedRowKey = ref('')
const rowRefs = new Map()

const steps = computed(() => (Array.isArray(props.run?.steps) ? props.run.steps : []))
const writeNotice = computed(() => runWriteNotice(props.run || {}))
const schemaErrors = computed(() => runSchemaOperationErrors(props.run || {}))
const runActive = computed(() => isSyncActive(props.run))
const emptyObjectText = computed(() => (
  runActive.value
    ? '等待对象写入结果'
    : '还没有对象表进度；运行开始后会按表出现'
))
const emptyRelationText = computed(() => (
  runActive.value
    ? '正在读取关系进度，请稍候…'
    : '还没有关系进度；写入关系数据后会按关系出现'
))
const emptyLogText = computed(() => (
  runActive.value ? '正在读取运行日志，请稍候…' : '还没有运行日志'
))

const payloads = computed(() => steps.value.length ? steps.value.map(syncStepPayload) : [props.run || {}])
const conflictReports = computed(() => {
  const reports = new Map()
  for (const payload of payloads.value) {
    const filter = payload.data_quality_bypass?.quality_filter || payload.quality_filter
    const batchId = payload.batch_id || (!steps.value.length && props.run?.id)
    if (batchId && filter?.excluded_object_count) reports.set(batchId, { batchId, filter })
  }
  return Array.from(reports.values())
})
const progress = computed(() => syncProgressView(props.run, payloads.value))
const progressData = computed(() => progress.value.recordProgress)

function countText(value) {
  return value == null ? '—' : Number(value).toLocaleString('zh-CN')
}

function outputCounts({ objects, relations }) {
  return [objects !== null && `${countText(objects)} 个对象`, relations !== null && `${countText(relations)} 条关系`]
    .filter(Boolean).join(' · ') || '—'
}

function countSummary(row) {
  const counting = runActive.value && row.total == null
  const total = counting ? (row.processed == null ? '统计中' : `统计中（已发现 ${countText(row.processed)}）`) : countText(row.total)
  const synced = row.synced == null ? '暂无回执' : countText(row.synced)
  const remaining = runActive.value && row.remaining == null ? (counting ? '待总数确定' : '待核对') : countText(row.remaining)
  let note = row.receipt_note || (runActive.value && row.wait_reason) || ''
  if (!runActive.value && !row.error && !note && !row.synced) {
    if (row.failed > 0) note = `写入失败 ${countText(row.failed)} 条，详见问题清单`
    else if (row.total === 0) note = '没有待写数据'
    else note = '未收到该类的目标写入回执'
  }
  return `可写总数 ${total} · 已暂存 ${countText(row.processed)} · 目标已确认 ${synced} · 剩余 ${remaining}${note ? ` · ${note}` : ''}`
}

function displayStatus(row) {
  if (!runActive.value && props.run.status !== 'completed' && ['writing', 'preparing', 'queued', 'staged', 'awaiting_source', 'awaiting_commit'].includes(row.status)) return 'stopped'
  return row.status || (props.run.status === 'completed' ? 'completed' : 'unknown')
}

function rowsFor(kind) {
  const live = progressData.value?.[kind === 'object' ? 'objects' : 'relations']
  if (Array.isArray(live)) return live.map(row => ({
    ...row, name: row.key, status: displayStatus(row),
  }))
  return payloads.value.flatMap((payload, index) => (payload.class_progresses || [])
    .filter(row => row.class_type === kind)
    .map(row => ({
      key: `${index}-${row.id || row.class_name}`,
      label: row.relationship_label || row.class_name_zh || row.class_label || row.class_name,
      name: row.class_name,
      from: row.from_class_name || row.from_class_key,
      to: row.to_class_name || row.to_class_key,
      total: row.total_rows ?? null,
      processed: row.processed_rows ?? null,
      synced: row.synced_rows ?? null,
      remaining: row.remaining_rows ?? null,
      failed: row.failed_rows,
      status: row.status,
      error: row.error_message,
    })))
}

const objectRows = computed(() => {
  const rows = rowsFor('object')
  const scope = new Map(props.scope.map(item => [item.class_name, item]))
  const seen = new Set(rows.map(row => row.name))
  const result = rows.map(row => ({ ...row, sourceTable: scope.get(row.name)?.table_name }))
  if (runActive.value) {
    for (const [name, item] of scope) {
      if (!seen.has(name)) result.push({ key: name, name, label: item.class_alias || name,
        sourceTable: item.table_name, status: 'queued', processed: null, synced: null })
    }
  }
  return result
})
const relationRows = computed(() => rowsFor('relation'))
const now = ref(Date.now())
let timer
onMounted(() => { timer = window.setInterval(() => { if (runActive.value) now.value = Date.now() }, 1000) })
onBeforeUnmount(() => window.clearInterval(timer))
const timing = computed(() => syncTiming(props.run, now.value))

const issueRows = computed(() => [
  ...objectRows.value.filter(rowHasIssue).map(row => ({ ...row, kindLabel: '对象表' })),
  ...relationRows.value.filter(rowHasIssue).map(row => ({ ...row, kindLabel: '关系' })),
])

const filteredRowSummaries = computed(() => [...objectRows.value, ...relationRows.value]
  .map(row => [row.sourceTable, row.label, row.name !== row.label && row.name].filter(Boolean).join(' → ')
    + ` · ${rowMeta(row).label} · ${countSummary(row)}${row.error ? ` · ${row.error}` : ''}`)
  .filter(line => line.toLowerCase().includes(logKeyword.value.trim().toLowerCase())))

const filteredLogRows = computed(() => {
  const keyword = logKeyword.value.trim().toLowerCase()
  if (!keyword) return logRows.value
  return logRows.value.filter(log => String(log.message || '').toLowerCase().includes(keyword))
})

const logRows = computed(() => {
  const merged = []
  for (const [index, payload] of payloads.value.entries()) {
    const logs = payload.logs?.length ? payload.logs : Array.isArray(payload.recent_activity)
      ? payload.recent_activity
      : (Array.isArray(payload.logs) ? payload.logs : [])
    for (const log of logs) {
      if (!log?.message) continue
      merged.push({ ...log, key: `${index}-${log.id || `${log.created_at}-${log.message}`}` })
    }
  }
  return merged
    .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
    .slice(0, 100)
})

function rowHasIssue(row) {
  return Number(row?.failed || 0) > 0 || String(row?.status || '') === 'failed' || Boolean(row?.error)
}

function setRowRef(key, el) {
  if (el) rowRefs.set(key, el)
  else rowRefs.delete(key)
}

function focusIssue(issue) {
  activeTab.value = issue.kindLabel === '关系' ? 'relations' : 'objects'
  focusedRowKey.value = issue.key
  nextTick(() => {
    rowRefs.get(issue.key)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  })
}

function openLogsFor(row) {
  logKeyword.value = String(row.name || row.label || '').trim()
  activeTab.value = 'logs'
}

function rowMeta(row) {
  const states = {
    unverified: ['待核对', 'warning'], unwritten: ['无写入回执', 'warning'],
    queued: ['排队中', 'default'], preparing: ['读取来源', 'processing'], writing: ['正在写入', 'processing'],
    staged: ['等待写入', 'default'], awaiting_source: ['等待后续来源', 'default'],
    awaiting_commit: ['等待提交', 'default'], stopped: ['已停止', 'default'], unknown: ['未记录', 'default'],
  }
  if (states[row.status]) return { label: states[row.status][0], color: states[row.status][1] }
  if (row.status === 'failed') return { label: '失败', color: 'red' }
  if (row.status === 'running') return { label: '同步中', color: 'processing' }
  if (row.status === 'pending') return { label: '等待中', color: 'default' }
  if (row.status === 'completed') return { label: '已完成', color: 'green' }
  return { label: '—', color: 'default' }
}
</script>

<style scoped>
.sync-progress-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 14px;
}
.sync-live-progress { padding: 10px 12px; border: 1px solid #e2e8f0; border-radius: 8px; }
.sync-live-progress header { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 8px; }
.sync-live-progress header > span, .sync-progress-metrics dt { color: #64748b; font-size: 12px; }
.sync-live-progress header > strong { color: #0f172a; font-size: 14px; }
.sync-live-progress header p, .sync-source-position { margin: 0; color: #475569; font-size: 12px; overflow-wrap: anywhere; }
.sync-live-progress header p { flex-basis: 100%; }
.sync-source-position { margin-top: 6px; }
.sync-progress-metrics { display: flex; flex-wrap: wrap; gap: 8px 16px; margin: 8px 0 0; }
.sync-progress-metrics > div { flex: 1 1 120px; }
.sync-progress-metrics dd { margin: 2px 0 0; color: #0f172a; font-weight: 600; font-variant-numeric: tabular-nums; }
.sync-timing { display: flex; flex-wrap: wrap; gap: 8px; margin: 0; }
.sync-timing > div { flex: 1 1 130px; background: #f8fafc; padding: 8px 12px; border-radius: 8px; }
.sync-timing dt { color: #64748b; font-size: 12px; }
.sync-timing dd { margin: 2px 0 0; color: #0f172a; font-weight: 600; font-variant-numeric: tabular-nums; }
.sync-progress-collapse :deep(.ant-collapse-header) {
  padding: 8px 4px;
}
.sync-progress-title {
  color: #334155;
  font-size: 12.5px;
  font-weight: 600;
}
.sync-progress-subtitle {
  margin-left: 8px;
  color: #94a3b8;
  font-size: 10.5px;
}
.sync-progress-tabs :deep(.ant-tabs-nav) {
  margin-bottom: 8px;
}
.sync-progress-tabs :deep(.ant-tabs-content-holder) {
  min-width: 0;
}
.sync-progress-tabs :deep(.ant-tabs-tab) {
  font-size: 11.5px;
}
.sync-class-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  align-content: start;
  gap: 8px;
}
.sync-issue-panel {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border: 1px solid #fecdd3;
  border-radius: 10px;
  background: #fff1f2;
}
.sync-issue-panel > header {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.sync-issue-panel > header strong {
  color: #9f1239;
  font-size: 12px;
}
.sync-issue-panel > header span {
  color: #be123c;
  font-size: 10.5px;
  line-height: 1.5;
}
.sync-issue-row {
  display: flex;
  align-items: baseline;
  gap: 7px;
  flex-wrap: wrap;
  padding: 7px 8px;
  border: 1px solid #fecdd3;
  border-radius: 8px;
  background: #fff;
  text-align: left;
  cursor: pointer;
}
.sync-issue-row:hover {
  border-color: #fda4af;
}
.sync-issue-kind {
  padding: 1px 6px;
  border-radius: 999px;
  background: #ffe4e6;
  color: #be123c;
  font-size: 10px;
}
.sync-issue-row strong {
  color: #881337;
  font-size: 11.5px;
}
.sync-issue-row em {
  color: #be123c;
  font-size: 10.5px;
  font-style: normal;
}
.sync-issue-row p {
  flex: 1 1 100%;
  margin: 1px 0 0;
  color: #9f1239;
  font-size: 10.5px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.sync-log-search {
  margin-bottom: 7px;
}
.sync-class-row {
  min-width: 0;
  padding: 9px 10px;
  border: 1px solid #eef2f7;
  border-radius: 9px;
  background: #fff;
}
.sync-class-row.is-failed {
  border-color: #fecdd3;
  background: #fff7f8;
}
.sync-class-row.is-focused {
  outline: 2px solid #f43f5e;
  outline-offset: 1px;
}
.sync-error-detail {
  margin: 5px 0 0;
  color: #be123c;
  font-size: 10.5px;
  line-height: 1.55;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.sync-log-search {
  margin-bottom: 7px;
}
.sync-class-row__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 5px;
}
.sync-class-row__head > div {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.sync-class-row__head strong {
  color: #111827;
  font-size: 12px;
}
.sync-class-row__head span {
  color: #94a3b8;
  font-size: 10.5px;
}
.sync-class-row__meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 2px;
  color: #64748b;
  font-size: 10.5px;
}
.sync-progress-error {
  color: #be123c;
}
@media (max-width: 520px) {
  .sync-class-list {
    grid-template-columns: 1fr;
  }
}
.sync-log-list {
  display: flex;
  flex-direction: column;
  max-height: 50vh;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}
.sync-log-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 7px 2px;
  border-bottom: 1px solid #f1f5f9;
}
.sync-log-row span {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 10px;
  white-space: nowrap;
}
.stage-action { display: block; font-weight: normal; }
.sync-log-row strong {
  color: #475569;
  font-size: 10.5px;
  font-weight: 400;
  line-height: 1.5;
}
</style>
