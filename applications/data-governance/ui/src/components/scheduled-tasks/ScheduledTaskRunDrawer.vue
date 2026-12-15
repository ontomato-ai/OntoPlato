<template>
  <a-drawer
    :open="open"
    :title="$t('\u007b0\u007d · 运行历史', [plan?.name || $t('定时任务')])"
    width="760"
    root-class-name="scheduled-task-run-drawer"
    @close="emit('close')"
  >
    <div class="run-toolbar">
      <span>{{ $t('每次运行创建独立 AI 会话，可追溯执行链、产物与结果。') }}</span>
      <a-button size="small" :loading="loading" @click="reload"><ReloadOutlined />{{ $t('刷新') }}</a-button>
    </div>
    <a-spin :spinning="loading">
      <div v-if="runs.length" class="run-list">
        <article v-for="run in runs" :key="run.run_id" class="run-row">
          <div class="run-timeline-mark" :class="`tone-${runStatusMeta(run.status).tone}`" />
          <div class="run-main">
            <div class="run-heading">
              <div>
                <a-tag :color="statusTagColor(runStatusMeta(run.status).tone)">{{ runStatusMeta(run.status).label }}</a-tag>
                <strong>{{ triggerLabel(run.trigger_kind) }}</strong>
                <span>{{ formatTime(run.scheduled_for) }}</span>
              </div>
              <div class="run-actions">
                <a-button v-if="availableRunActions(run).includes('cancel')" size="small" danger @click="cancelRun(run)"><StopOutlined />{{ $t('取消本次运行') }}</a-button>
                <a-button v-if="availableRunActions(run).includes('retry')" size="small" @click="retryRun(run)"><RedoOutlined />{{ $t('重试') }}</a-button>
                <a-button v-if="availableRunActions(run).includes('result')" size="small" type="primary" ghost @click="openResult(run)"><ExportOutlined />{{ runResultActionLabel(run) }}</a-button>
              </div>
            </div>
            <div class="run-meta">
              <span>{{ $t('窗口：\u007b0\u007d - \u007b1\u007d', [formatTime(run.window_opens_at), formatTime(run.start_deadline_at)]) }}</span>
              <span>{{ $t('尝试：\u007b0\u007d/\u007b1\u007d', [run.attempt_count || 0, run.max_attempts || 1]) }}</span>
              <span v-if="run.started_at">{{ $t('开始：\u007b0\u007d', [formatTime(run.started_at)]) }}</span>
              <span v-if="run.finished_at">{{ $t('结束：\u007b0\u007d', [formatTime(run.finished_at)]) }}</span>
            </div>
            <p v-if="run.result_summary" class="run-result">{{ run.result_summary }}</p>
            <p v-if="run.error_summary" class="run-error"><WarningOutlined />{{ run.error_summary }}</p>
            <p v-if="['scheduled', 'dispatching', 'queued', 'running', 'retrying'].includes(String(run.status || '').toLowerCase())" class="run-progress-hint"> {{ $t('后台 Worker 正在处理，AI 会话已创建；完成后助手回复会出现在该会话中。') }} </p>
            <div v-if="run.artifact_refs?.length" class="run-artifacts">
              <a-tag v-for="artifact in run.artifact_refs" :key="artifact.id || artifact.uri || artifact.name">
                {{ artifact.name || artifact.label || artifact.id || $t('运行产物') }}
              </a-tag>
            </div>
          </div>
        </article>
      </div>
      <a-empty v-else :description="$t('暂无运行记录')" />
    </a-spin>
    <div v-if="pagination.total > pagination.page_size" class="run-pagination">
      <a-pagination
        size="small"
        :current="pagination.page"
        v-model:page-size="pagination.page_size"
        :total="pagination.total"
        @change="changePage"
      />
    </div>
  </a-drawer>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { ExportOutlined, RedoOutlined, ReloadOutlined, StopOutlined, WarningOutlined } from '@ant-design/icons-vue'
import { useScheduledTaskStore } from '@/stores/scheduled-task'
import { formatAppDateTime } from '@/utils/time.js'
import {
  buildScheduledResultTarget,
  runActionKeys,
  runResultActionLabel,
  runStatusMeta,
  statusTagColor,
} from './scheduledTaskModel.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], required: true },
  plan: { type: Object, default: null },
  canRun: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'result-opened'])
const router = useRouter()
const store = useScheduledTaskStore()
const loading = ref(false)
const page = ref(1)
const runs = computed(() => store.stateFor(props.projectId).runsByPlan[props.plan?.plan_id] || [])
const pagination = computed(() => store.stateFor(props.projectId).runPaginationByPlan[props.plan?.plan_id] || { total: 0, page: 1, page_size: 20 })

function triggerLabel(kind) {
  return { schedule: t('按计划触发'), scheduled: t('按计划触发'), manual: t('立即运行'), retry: t('手动重试') }[kind] || t('任务触发')
}

function availableRunActions(run) {
  return runActionKeys(run).filter(action => action === 'result' || props.canRun)
}

function formatTime(value) {
  return formatAppDateTime(value, { year: 'numeric', hour12: false }) || '-'
}

async function reload() {
  if (!props.open || !props.plan?.plan_id) return
  loading.value = true
  try {
    await store.fetchRuns(props.projectId, props.plan.plan_id, { page: page.value, page_size: 20 })
  } catch (error) {
    message.error(error?.message || t('加载运行历史失败'))
  } finally {
    loading.value = false
  }
}

function changePage(nextPage) {
  page.value = nextPage
  void reload()
}

function cancelRun(run) {
  Modal.confirm({
    title: t('取消本次运行？'),
    content: t('排队中的运行会立即取消；正在执行的运行会收到终止请求。'),
    okText: t('取消运行'),
    okType: 'danger',
    cancelText: t('返回'),
    async onOk() {
      await store.cancelRun(props.projectId, props.plan.plan_id, run.run_id, { reason: '用户从运行历史取消' })
      message.success(t('取消请求已处理'))
      await reload()
    },
  })
}

async function retryRun(run) {
  await store.retryRun(props.projectId, props.plan.plan_id, run.run_id, { reason: '用户从运行历史重试' })
  message.success(t('重试运行已创建'))
  await reload()
}

async function openResult(run) {
  const target = buildScheduledResultTarget(run)
  if (!target) return
  await router.push(target)
  emit('result-opened', target)
  emit('close')
}

watch(() => [props.open, props.plan?.plan_id], ([open]) => {
  if (!open) return
  page.value = 1
  void reload()
}, { immediate: true })
</script>

<style scoped>
.run-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 14px; color: #64748b; font-size: 12px; }
.run-list { display: grid; }
.run-row { position: relative; display: grid; grid-template-columns: 18px minmax(0, 1fr); gap: 10px; min-height: 104px; }
.run-row:not(:last-child)::before { position: absolute; top: 18px; bottom: -4px; left: 6px; width: 1px; background: #dfe6ee; content: ''; }
.run-timeline-mark { position: relative; z-index: 1; width: 13px; height: 13px; margin-top: 5px; border: 3px solid #fff; border-radius: 50%; background: #94a3b8; box-shadow: 0 0 0 1px #cbd5e1; }
.run-timeline-mark.tone-success { background: #16a34a; }.run-timeline-mark.tone-processing { background: #2563eb; }.run-timeline-mark.tone-warning { background: #d97706; }.run-timeline-mark.tone-danger { background: #dc2626; }
.run-main { min-width: 0; padding: 0 0 16px; }
.run-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.run-heading > div:first-child { min-width: 0; display: flex; align-items: center; gap: 7px; }
.run-heading strong { color: #172033; font-size: 13px; }.run-heading span { color: #64748b; font-size: 12px; }
.run-actions { flex: 0 0 auto; display: flex; gap: 6px; }
.run-meta { display: flex; flex-wrap: wrap; gap: 5px 14px; margin-top: 7px; color: #7a8599; font-size: 11px; }
.run-result, .run-error { margin: 8px 0 0; padding: 7px 9px; border-radius: 5px; font-size: 12px; line-height: 18px; }
.run-result { background: #f3f7fb; color: #40516a; }.run-error { display: flex; gap: 6px; background: #fff4f4; color: #b42318; }
.run-progress-hint { margin: 8px 0 0; color: #2563eb; font-size: 12px; line-height: 18px; }
.run-artifacts { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 7px; }
.run-pagination { display: flex; justify-content: flex-end; padding-top: 14px; border-top: 1px solid #edf1f5; }
</style>

