<script setup>
/**
 * 同步任务弹框（用户 2026-10-11）。
 *
 * 入口：左栏「数据同步」行右侧的「同步任务」胶囊 —— 与「数据来源」行的「后台任务」同一套交互，
 * 有进行中/刚失败的同步时才出现，点开看清单、直接进某次同步的详情。
 *
 * 数据来源：主服务代理的 `GET /v1/data-sync/runs`（只读 release_batches + onn_sync_runs），
 * 事实源在 data-sync-service 的 ReleaseBatch / ReleaseTask 与 ONN 一键同步 run；
 * 浏览器不能直连那条链路。
 *
 * 2026-10-21：合并 ONN 一键同步（结构/ontomap/术语/知识步骤只写 `onn_sync_runs`，没有批次）。
 *
 * 边界：本组件只读，不提供重跑/取消（那些动作在数据同步插件里，避免造第二套写入口）。
 */
import { computed } from 'vue'
import { LoadingOutlined, SyncOutlined } from '@ant-design/icons-vue'
import { formatAppDateTime } from '@/utils/time.js'
import { normalizeSyncRunsSummary } from '@/utils/syncRunsSummary.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: '' },
  loading: { type: Boolean, default: false },
  /** { items, onn_items, active_count, onn_active_count, onn_failed_count, unavailable, ... } */
  summary: { type: Object, default: () => ({}) },
  /** ONN 一键同步（父级已从 summary 归一，显式传入便于复用） */
  onnItems: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:open', 'refresh', 'open-detail', 'open-module'])

const view = computed(() => normalizeSyncRunsSummary(props.summary))
const onnItems = computed(() => (
  props.onnItems.length ? props.onnItems : view.value.onnItems
))
/** 批次 / ONN 一键同步 / DAG 执行同列展示：进行中/失败在前，各自保持后端给的顺序。 */
const items = computed(() => [...onnItems.value, ...view.value.items, ...view.value.executionItems])
const unavailable = computed(() => Boolean(props.summary?.unavailable))
const activeCount = computed(() => view.value.activeCount)
const recentFailedCount = computed(() => view.value.recentFailedCount)

const ACTIVE_STATUSES = ['running', 'queued', 'pending']
const FAILED_STATUSES = ['failed', 'partially_completed']

const STATUS_LABELS = {
  draft: t('草稿'),
  pending: t('待执行'),
  queued: t('排队中'),
  running: t('执行中'),
  paused: t('已暂停'),
  completed: t('已完成'),
  partially_completed: t('部分成功'),
  partial: t('部分完成'),
  failed: t('失败'),
  cancelled: t('已取消'),
}

function statusLabel(status) {
  const key = String(status || '')
  return STATUS_LABELS[key] || key || t('已记录')
}

function statusTone(status) {
  const key = String(status || '')
  if (ACTIVE_STATUSES.includes(key)) return 'is-active'
  if (FAILED_STATUSES.includes(key)) return 'is-danger'
  if (key === 'completed') return 'is-done'
  return 'is-idle'
}

function isActive(run) {
  return ACTIVE_STATUSES.includes(String(run?.status || ''))
}

function runTitle(run) {
  if (String(run?.kind || '') === 'onn') return t('ONN 一键同步')
  if (String(run?.kind || '') === 'dag') return t('自定义流程执行')
  if (run?.scope_config?.api_source_dispatch_key || run?.scope_config?.api_source_sync) {
    return t('API 源派发')
  }
  return String(run?.name || run?.batch_code || t('数据同步批次'))
}

function runTarget(run) {
  if (String(run?.kind || '') === 'dag') return t('数据同步插件 · 同步开发')
  if (String(run?.kind || '') === 'onn') {
    const step = String(run?.current_step || '').trim()
    if (!step) return 'ONN'
    const stepPercent = Number(run?.current_step_progress || 0)
    return stepPercent > 0
      ? `${t('当前步骤：{0}', [step])} · ${stepPercent}%`
      : t('当前步骤：{0}', [step])
  }
  const summary = Array.isArray(run?.target_summary) ? run.target_summary : []
  const names = summary
    .map(item => String(item?.name || item?.target_type || '').trim())
    .filter(Boolean)
  return names.length ? names.join('、') : (run?.target_type || '-')
}

function runTime(run) {
  const value = run?.updated_at || run?.created_at
  return value ? formatAppDateTime(value) : '-'
}

function close() {
  emit('update:open', false)
}
</script>

<template>
  <a-modal
    :open="open"
    :footer="null"
    :width="560"
    :title="$t('同步任务')"
    class="sync-runs-modal"
    @cancel="close"
  >
    <div class="sync-runs">
      <header class="sync-runs__head">
        <span>
          {{ $t('进行中 \u007b0\u007d · 最近失败 \u007b1\u007d', [activeCount, recentFailedCount]) }}
        </span>
        <a-button
          type="text"
          size="small"
          :loading="loading"
          @click="emit('refresh')"
        >
          {{ $t('刷新') }}
        </a-button>
      </header>

      <a-alert
        v-if="unavailable"
        type="warning"
        show-icon
        :message="$t('数据同步服务当前不可用，暂时读不到同步任务')"
        :description="summary.unavailable_reason || ''"
      />

      <a-spin :spinning="loading && !items.length">
        <div
          v-if="items.length"
          class="sync-runs__list"
        >
          <article
            v-for="run in items"
            :key="`${run.kind || 'batch'}-${run.id}`"
            class="sync-runs__row"
            :class="statusTone(run.status)"
          >
            <div class="sync-runs__row-main">
              <LoadingOutlined v-if="isActive(run)" />
              <SyncOutlined v-else />
              <strong :title="runTitle(run)">{{ runTitle(run) }}</strong>
              <em class="sync-runs__status">{{ statusLabel(run.status) }}</em>
              <span class="sync-runs__progress">{{ Number(run.progress_percent || 0) }}%</span>
            </div>
            <div class="sync-runs__row-meta">
              <span class="sync-runs__target" :title="runTarget(run)">{{ runTarget(run) }}</span>
              <span class="sync-runs__time">{{ runTime(run) }}</span>
              <a-button
                type="link"
                size="small"
                @click="emit('open-detail', run)"
              >
                {{ $t('查看详情') }}
              </a-button>
            </div>
          </article>
        </div>

        <p
          v-else-if="!loading"
          class="sync-runs__empty"
        >
          {{ $t('当前项目还没有同步记录。到「数据同步」里选择目标系统后发起一次一键同步即可。') }}
        </p>
      </a-spin>

      <footer class="sync-runs__foot">
        <a-button
          type="primary"
          size="small"
          @click="emit('open-module')"
        >
          {{ $t('打开数据同步') }}
        </a-button>
      </footer>
    </div>
  </a-modal>
</template>

<style scoped>
.sync-runs {
  display: grid;
  gap: 10px;
}

.sync-runs__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--text-tertiary, #94a3b8);
  font-size: 12px;
}

.sync-runs__list {
  display: grid;
  gap: 8px;
}

.sync-runs__row {
  display: grid;
  gap: 6px;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--color-border, #e2e8f0);
  border-radius: 10px;
  background: #fff;
}

.sync-runs__row.is-active {
  border-color: var(--color-accent-border, #c7d2fe);
  background: var(--color-accent-soft, #eef2ff);
}

.sync-runs__row.is-danger {
  border-color: #fecaca;
  background: #fff7f7;
}

.sync-runs__row-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  color: var(--text-secondary, #475569);
}

.sync-runs__row-main strong {
  min-width: 0;
  overflow: hidden;
  color: var(--text-primary, #020617);
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sync-runs__status {
  flex: 0 0 auto;
  padding: 1px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: var(--color-accent-hover, #4338ca);
  font-size: 11px;
  font-style: normal;
  white-space: nowrap;
}

.sync-runs__row.is-danger .sync-runs__status {
  background: #fee2e2;
  color: #b91c1c;
}

.sync-runs__progress {
  flex: 0 0 auto;
  margin-left: auto;
  color: var(--color-accent-hover, #4338ca);
  font-size: 12px;
  font-weight: 600;
}

.sync-runs__row-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  color: var(--text-tertiary, #94a3b8);
  font-size: 12px;
}

.sync-runs__target {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sync-runs__time {
  flex: 0 0 auto;
  margin-left: auto;
  white-space: nowrap;
}

.sync-runs__empty {
  margin: 0;
  padding: 24px 8px;
  color: var(--text-tertiary, #94a3b8);
  font-size: 13px;
  line-height: 20px;
  text-align: center;
}

.sync-runs__foot {
  display: flex;
  justify-content: flex-end;
}
</style>
