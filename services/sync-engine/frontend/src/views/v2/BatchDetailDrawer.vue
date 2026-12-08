<template>
  <a-drawer
    :open="open"
    title="同步详情"
    :width="720"
    :body-style="{ padding: '16px 20px' }"
    @close="close"
  >
    <a-spin :spinning="loading">
      <template v-if="batch">
        <div class="batch-detail-head">
          <a-tag :color="runStatusMeta(batch.status, batch).color">{{ runStatusMeta(batch.status, batch).label }}</a-tag>
          <strong>{{ batch.batch_code || `批次 #${batch.id}` }}</strong>
          <a-tag v-if="typeLabel" :color="typeColor">{{ typeLabel }}</a-tag>
          <span class="batch-detail-time">{{ formatTime(batch.created_at) }}</span>
        </div>
        <SyncOverallProgress :run="batch" />

        <SyncErrorDetail :text="batch.error_message || ''" :default-open="true" />

        <section v-if="fusionReadOnly" class="batch-detail-section">
          <h4>任务与回执</h4>
          <p v-if="!tasks.length && !batch.results?.length">尚未产生任务或回执</p>
          <p v-for="task in tasks" :key="task.id">任务 #{{ task.id }} · {{ runStatusMeta(task.status, task).label }}</p>
          <p v-for="receipt in batch.results" :key="receipt.id">回执 #{{ receipt.id }} · {{ receipt.success === true ? '成功' : receipt.success === false ? '失败' : '结果未知' }}</p>
        </section>
        <section v-else class="batch-detail-grid">
          <div><span>目标</span><strong>{{ targetText }}</strong></div>
          <div><span>对象</span><strong>{{ Number(batch.object_write_total || 0) }}</strong></div>
          <div><span>关系</span><strong>{{ Number(batch.relation_write_total || 0) }}</strong></div>
          <div><span>记录问题（次）</span><strong>{{ failureCount }}</strong></div>
          <div v-if="batch?.source_issue_rows != null"><span>受影响的来源行</span><strong>{{ batch.source_issue_rows.toLocaleString() }}</strong></div>
          <div v-if="batch?.target_failed_rows != null"><span>目标写入失败</span><strong>{{ batch.target_failed_rows.toLocaleString() }}</strong></div>
          <div v-if="Object.keys(batch?.absent_objects || {}).length"><span>尚未产生的对象</span><strong>{{ Object.entries(batch.absent_objects).map(([name, count]) => name + ' ' + count.toLocaleString()).join(' · ') }}</strong></div>
          <div v-if="schemaErrors.count"><span>结构操作错误</span><strong>{{ schemaErrors.count }}</strong></div>
        </section>

        <section v-if="failureReasons.length" class="batch-detail-section">
          <h4>失败明细</h4>
          <SyncErrorDetail v-for="(reason, index) in failureReasons" :key="index"
            :text="reason" :title="`补充原因 ${index + 1}`" />
        </section>

        <section v-if="failureDetails.length" class="batch-detail-section">
          <h4>具体问题</h4>
          <article v-for="(item, index) in failureDetails" :key="`${item.code}-${index}`" class="batch-detail-failure">
            <strong>{{ item.title }}</strong>
            <p>{{ item.message }}</p>
            <span v-if="item.context">{{ item.context }}</span>
          </article>
        </section>

        <SyncProgressDetail v-if="!fusionReadOnly" :project-id="projectId" :run="batch" />


      </template>
      <a-empty v-else-if="!loading" description="没有读取到同步详情，请刷新重试" />
    </a-spin>
    <template #footer>
        <div class="batch-detail-actions">
          <SyncBatchAction v-if="!fusionReadOnly" :project-id="projectId" :batch="batch" @changed="onChanged" />
          <a-button :loading="loading" @click="load()">刷新</a-button>
          <a-button @click="close">关闭</a-button>
        </div>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import api from '@/api'
import SyncBatchAction from './SyncBatchAction.vue'
import { readFusionSync } from '@/utils/fusionSyncRead.js'
import SyncOverallProgress from './SyncOverallProgress.vue'
import { isSyncActive } from '@/utils/syncProgress.js'
import SyncProgressDetail from './SyncProgressDetail.vue'
import SyncErrorDetail from '@/components/sync/SyncErrorDetail.vue'
import { formatTime, runStatusMeta, unwrap } from './v2Utils.js'
import { runCounts, runSchemaOperationErrors } from '../../utils/syncRunAccounting.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  fusionReadOnly: Boolean,
  projectId: { type: [Number, String], default: null },
  batchId: { type: [Number, String], default: null },
  typeLabel: { type: String, default: '' },
  typeColor: { type: String, default: 'blue' },
})
const emit = defineEmits(['update:open', 'changed'])
function onChanged() {
  emit('changed')
  void load()
}

const loading = ref(false)
const batch = ref(null)
const tasks = computed(() => batch.value?.tasks || [])
const targetText = computed(() => {
  const targets = Array.isArray(batch.value?.target_summary) ? batch.value.target_summary : []
  const names = targets.map(item => String(item?.name || item?.target_type || '').trim()).filter(Boolean)
  return names.length ? names.join('、') : '-'
})
const accountingRun = computed(() => ({ steps: [{ result_payload: batch.value || {} }] }))
const failureCount = computed(() => runCounts(accountingRun.value).failures)
const schemaErrors = computed(() => runSchemaOperationErrors(accountingRun.value))
const failureReasons = computed(() => {
  const batchError = String(batch.value?.error_message || '').trim()
  const reasons = []
  for (const problem of schemaErrors.value.records) {
    if (problem.message && !reasons.includes(problem.message)) reasons.push(problem.message)
  }
  for (const task of tasks.value) {
    const value = String(task.error_message || '').trim()
    if (value && value !== batchError && !reasons.includes(value)) reasons.push(value)
  }
  const results = Array.isArray(batch.value?.results) ? batch.value.results : []
  for (const row of results) {
    const value = String(row?.error_summary?.message || row?.verification_summary?.error || '').trim()
    if (value && value !== batchError && !reasons.includes(value)) reasons.push(value)
  }
  return reasons
})
const failureDetails = computed(() => {
  const results = Array.isArray(batch.value?.results) ? batch.value.results : []
  const details = []
  for (const row of results) {
    const samples = [
      ...(Array.isArray(row?.summary?.records?.failures) ? row.summary.records.failures : []),
      ...(Array.isArray(row?.verification_summary?.failure_samples) ? row.verification_summary.failure_samples : []),
    ]
    for (const sample of samples) {
      const code = String(sample?.code || '').trim()
      const message = String(sample?.message || '').trim()
      if (!code && !message) continue
      const classes = Array.isArray(sample?.details?.planned_object_classes)
        ? sample.details.planned_object_classes.map(item => String(item || '').trim()).filter(Boolean)
        : []
      const key = `${code}:${message}:${classes.join(',')}`
      if (details.some(item => item.key === key)) continue
      details.push({
        key,
        code,
        title: code === 'object_materialization_empty' ? '读取到了数据，但没有生成可写入对象' : '数据检查未通过',
        message: message || '本次同步没有通过数据检查，请查看执行日志。',
        context: classes.length ? `本次发布计划同时包含对象：${classes.join('、')}` : '',
      })
    }
  }
  return details
})

function close() {
  emit('update:open', false)
}

let pollTimer
let requestVersion = 0

async function load(silent = false) {
  clearTimeout(pollTimer)
  if (!props.open || !props.projectId || !props.batchId) return
  const version = ++requestVersion
  if (!silent) loading.value = true
  try {
    if (props.fusionReadOnly) {
      const payload = await readFusionSync('detail', String(props.batchId))
      if (version === requestVersion) batch.value = payload
      return
    }
    const args = [props.projectId, props.batchId]
    const update = silent && batch.value ? unwrap(await api.application.getReleaseBatchProgress(...args)) : null
    if (version !== requestVersion) return
    if (isSyncActive(update)) {
      batch.value = { ...batch.value, ...update }
    } else {
      const payload = unwrap(await api.application.getReleaseBatch(...args))
      if (version === requestVersion) batch.value = payload || null
    }
  } catch {
    if (version === requestVersion && !silent) batch.value = null
  } finally {
    if (version === requestVersion) {
      loading.value = false
      if (props.open && ['pending', 'queued', 'running'].includes(batch.value?.status)) {
        pollTimer = setTimeout(() => load(true), 2500)
      }
    }
  }
}

function stopPolling() {
  clearTimeout(pollTimer)
  requestVersion++
}

watch(() => [props.open, props.projectId, props.batchId], ([open]) => {
  stopPolling()
  batch.value = null
  loading.value = false
  if (open) load()
}, { immediate: true })
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.batch-detail-stage { margin-top: 10px; padding: 10px 12px; border-radius: 10px; background: #f8fafc; }
.batch-detail-stage strong { color: #334155; font-size: 12px; }
.batch-detail-stage p { margin: 4px 0 0; color: #64748b; font-size: 11px; line-height: 1.6; }
.batch-detail-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.batch-detail-head strong {
  color: #111827;
  font-size: 14px;
}
.batch-detail-head .batch-detail-time {
  margin-left: auto;
  color: #94a3b8;
  font-size: 11px;
}
.batch-detail-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin: 14px 0;
}
.batch-detail-grid div {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 9px 10px;
  border-radius: 9px;
  background: #f8fafc;
}
.batch-detail-grid span {
  color: #94a3b8;
  font-size: 10.5px;
}
.batch-detail-grid strong {
  color: #111827;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.batch-detail-section {
  margin-top: 16px;
}
.batch-detail-section h4 {
  margin: 0 0 8px;
  color: #334155;
  font-size: 12px;
}
.batch-detail-task {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 2px;
  border-bottom: 1px solid #f1f5f9;
}
.batch-detail-task div {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.batch-detail-task strong {
  color: #334155;
  font-size: 12px;
}
.batch-detail-failure {
  padding: 11px 12px;
  border: 1px solid #fecdd3;
  border-radius: 9px;
  background: #fff7f8;
}
.batch-detail-failure + .batch-detail-failure {
  margin-top: 8px;
}
.batch-detail-failure strong {
  display: block;
  color: #9f1239;
  font-size: 12px;
}
.batch-detail-failure p {
  margin: 6px 0 0;
  color: #475569;
  font-size: 12px;
  line-height: 1.65;
}
.batch-detail-failure span {
  display: block;
  margin-top: 5px;
  color: #64748b;
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.batch-detail-class-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.batch-detail-class {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 10px;
  border: 1px solid #e8ecf3;
  border-radius: 9px;
}
.batch-detail-class div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.batch-detail-class strong {
  color: #334155;
  font-size: 11.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.batch-detail-class span {
  color: #94a3b8;
  font-size: 10.5px;
}
.batch-detail-logs {
  max-height: 220px;
  overflow-y: auto;
}
.batch-detail-log {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 6px 2px;
  border-bottom: 1px solid #f8fafc;
}
.batch-detail-log span {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 10px;
  white-space: nowrap;
}
.batch-detail-log strong {
  min-width: 0;
  white-space: pre-wrap;
  color: #475569;
  font-size: 11px;
  font-weight: 400;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.batch-detail-log strong.is-error {
  color: #be123c;
}
.batch-detail-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 18px;
}
@media (max-width: 560px) {
  .batch-detail-grid,
  .batch-detail-class-list {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
