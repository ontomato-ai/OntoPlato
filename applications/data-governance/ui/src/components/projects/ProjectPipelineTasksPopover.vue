<template>
  <div
    ref="rootEl"
    class="pipeline-tasks"
    :class="{ 'pipeline-tasks--modal': isModal }"
    @click.stop="toggleOpen"
  >
    <a-tooltip v-if="!isModal" :title="triggerTooltip">
      <button
        type="button"
        class="pipeline-tasks-trigger with-label"
        :class="{ open: open, 'is-active': activeCount > 0 }"
        :aria-label="$t('后台任务')"
      >
        <LoadingOutlined
          v-if="activeCount > 0"
          class="pipeline-tasks-trigger__spinner"
        />
        <PlayCircleOutlined v-else />
        <span class="pipeline-tasks-trigger__label">{{ $t('后台任务') }}</span>
        <span
          v-if="activeCount > 0"
          class="pipeline-tasks-trigger__count"
        >{{ activeCount > 99 ? '99+' : activeCount }}</span>
      </button>
    </a-tooltip>

    <!-- 两种外壳共用同一份内容：popover=局部面板（自带显隐），modal=a-modal（自带开关） -->
    <component
      :is="isModal ? 'a-modal' : 'div'"
      v-bind="menuShellProps"
      @click.stop
    >
      <div class="pipeline-tasks-menu-head">
        <strong>{{ $t('后台任务') }}</strong>
        <span>{{ $t('文件接入任务') }}</span>
        <a-button
          type="text"
          size="small"
          :aria-label="$t('刷新后台任务')"
          :loading="loading"
          @click="refresh(true)"
        >
          <ReloadOutlined />
        </a-button>
      </div>

      <!-- 2026-10-15（S6）：文件行准入待确认机器已退役，弹框只剩「文件接入任务」一类。
           知识提取由 Harness 会话承载、关系识别已收敛到 Harness，都不产生后台任务。 -->
      <a-spin :spinning="loading">
        <section class="pipeline-tasks-section">
          <div v-if="taskRows.length" class="pipeline-tasks-list">
            <!-- 文件接入任务（解析 → 结构 → 行物化） -->
            <article
              v-for="item in jobRows"
              :key="item.job_id"
              class="pipeline-tasks-row"
              :class="`tone-${item.status}`"
            >
              <div class="pipeline-tasks-row-line">
                <i class="pipeline-tasks-row-dot" />
                <strong :title="item.datasource_name || $t('数据来源 \u007b0\u007d', [item.datasource_id])">
                  {{ item.datasource_name || $t('数据来源 \u007b0\u007d', [item.datasource_id]) }}
                </strong>
                <em>{{ statusLabel(item.status) }}</em>
                <span class="pipeline-tasks-row-step">{{ item.current_step ? stepLabel(item.current_step) : '' }}</span>
              </div>
              <div class="pipeline-tasks-row-line pipeline-tasks-row-line--meta">
                <span class="pipeline-tasks-row-progress">
                  <i><b :style="{ width: `${item.progress || 0}%` }" /></i>
                  <em>{{ item.progress || 0 }}%</em>
                </span>
                <span class="pipeline-tasks-row-time">{{ taskTimeText(item) }}</span>
                <span class="pipeline-tasks-row-actions">
                  <a-button type="link" size="small" @click="openOnboarding(item)">{{ $t('打开') }}</a-button>
                  <a-button
                    v-if="['queued', 'running'].includes(item.status)"
                    type="link"
                    size="small"
                    @click="pauseOnboarding(item)"
                  >{{ $t('暂停') }}</a-button>
                  <a-button
                    v-else-if="item.status === 'paused'"
                    type="link"
                    size="small"
                    @click="resumeOnboarding(item)"
                  >{{ $t('继续') }}</a-button>
                  <a-button
                    v-if="['queued', 'running', 'paused'].includes(item.status)"
                    type="link"
                    size="small"
                    danger
                    @click="cancelOnboarding(item)"
                  >{{ $t('取消') }}</a-button>
                </span>
                <!-- 任务 ID 只需要复制，不展示给用户看 -->
                <a-tooltip :title="$t('复制任务 ID')">
                  <button
                    type="button"
                    class="pipeline-tasks-copy-btn"
                    :aria-label="$t('复制任务 ID')"
                    @click.stop="copyTaskId(item.job_id, $t('文件接入任务 ID'))"
                  >
                    <CopyOutlined />
                  </button>
                </a-tooltip>
              </div>
            </article>
          </div>
          <p v-else class="pipeline-tasks-empty">{{ $t('暂无文件接入任务') }}</p>
        </section>
      </a-spin>
    </component>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { message, notification } from 'ant-design-vue'
import { CopyOutlined, LoadingOutlined, PlayCircleOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { copyText } from '@/utils/clipboard'
import { formatTaskClock, formatTaskDuration, taskDurationEndIso } from '@/utils/taskDuration'
import {
  onboardingDecisionActive,
  requestOpenOnboardingTask,
} from '@/views/project-workbench/pipelineTaskState'
import {
  buildPipelineTaskRows,
  pipelineTaskTriggerSummary,
} from '@/components/projects/pipelineTaskView'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], default: '' },
  // 当前处于项目工作台时允许自动弹出接入任务的进度弹框；
  // 其他页面只发右上角提醒 + 徽标提示，不打断用户
  autoOpenDecisions: { type: Boolean, default: false },
  // 'popover'（默认，自带触发按钮 + 局部面板）| 'modal'（不渲染触发按钮，
  // 由外部入口控制，内容放在 a-modal 里）——用户 2026-09-25：
  // 后台任务入口挪到左栏「数据来源」行右侧的小图标，点开是弹框而不是旧的顶栏气泡。
  mode: { type: String, default: 'popover' },
  // modal 模式下受控开关（配合 v-model:open 使用）
  open: { type: Boolean, default: false },
})

const emit = defineEmits(['navigate-project', 'update:open', 'counts'])

const open = ref(false)
const isModal = computed(() => props.mode === 'modal')
const modalOpen = computed(() => (isModal.value ? props.open : open.value))

/** 面板内容的两种外壳：popover 用局部 div（自带显隐），modal 用 a-modal（自带开关）。 */
const menuShellProps = computed(() => (isModal.value
  ? {
    open: modalOpen.value,
    title: t('后台任务'),
    footer: null,
    width: 'min(760px, 92vw)',
    destroyOnClose: true,
    onCancel: () => emit('update:open', false),
  }
  : {
    class: 'pipeline-tasks-menu',
    style: open.value ? undefined : 'display: none',
  }))
const loading = ref(false)
const onboardingItems = ref([])
const rootEl = ref(null)
const nowTick = ref(Date.now())
// 已提示过的「待确认」任务 id（用于去重，别再重复弹同一个）。
// 2026-10-15 最小修复：这里原本漏了声明，下面 `{ immediate: true }` 的 watch 一挂载就抛
// ReferenceError（真机 console：`seenAwaitingIds is not defined`），导致它后面的
// `refresh()` / `startPolling()` 全都不会执行（后台任务徽标不刷新、轮询不启动）。
const seenAwaitingIds = ref(new Set())
let pollTimer = null
let tickTimer = null

function onDocumentClick(event) {
  if (rootEl.value && !rootEl.value.contains(event.target)) {
    open.value = false
  }
}

// 合并列表 + 计数（纯函数，见 pipelineTaskView.js）。
// 2026-10-15（S6）：文件行准入待确认机器已退役，弹框只剩「文件接入任务」一类。
const taskView = computed(() => buildPipelineTaskRows({
  onboardingItems: onboardingItems.value,
}))
const taskRows = computed(() => taskView.value.rows)
const jobRows = computed(() => taskView.value.jobRows)

const activeCount = computed(() => taskView.value.activeCount)

const triggerTooltip = computed(() => {
  const summary = pipelineTaskTriggerSummary({ activeCount: activeCount.value })
  if (summary.tone === 'active') return t('共 {0} 个任务进行中（文件接入）', [summary.activeCount])
  return t('后台任务：文件接入任务')
})

const STATUS_LABELS = {
  queued: t('排队中'), running: t('执行中'), paused: t('已暂停'),
  completed: t('已完成'), failed: t('失败'), cancelled: t('已取消'),
}
const STEP_LABELS = {
  parse_workbook: t('解析工作簿'), build_ingestion_plan: t('接入计划'), classify_sheets: t('Sheet 分类'),
  write_structure: t('结构写入'), write_structure_template: t('结构写入'), materialize_rows: t('数据行入库'),
  translate_semantics: t('语义翻译'), analyze_relationships: t('关系识别'),
  identify_primary_keys: t('主键识别'), finalize_verify: t('完成校验'),
}
function statusLabel(status = '') { return STATUS_LABELS[status] || status || '-' }
function stepLabel(step = '') { return STEP_LABELS[step] || step }

function taskTimeText(item = {}) {
  const created = item.created_at || item.createdAt || item.started_at || item.startedAt || ''
  const clock = formatTaskClock(created)
  if (clock === '-') return ''
  const duration = formatTaskDuration(created, taskDurationEndIso(item, nowTick.value), nowTick.value)
  return t('{0} · 耗时 {1}', [clock, duration])
}

function copyTaskId(value, label) {
  void copyText(value, label)
}

function toggleOpen() {
  if (isModal.value) {
    emit('update:open', !props.open)
    if (!props.open) {
      void refresh()
    }
    return
  }
  open.value = !open.value
  if (open.value) {
    void refresh()
  }
}

async function refresh(force = false) {
  if (!props.projectId) return
  if (loading.value && !force) return
  loading.value = true
  try {
    const onboarding = await api.fileOnboarding
      .listJobs({ project_id: Number(props.projectId) })
      .catch(() => null)
    onboardingItems.value = (onboarding?.items || onboarding || [])
      .filter(item => item?.job_id)
      .slice(0, 8)
  } catch (error) {
    console.error('Failed to load pipeline tasks:', error)
  } finally {
    loading.value = false
  }
}

function startPolling() {
  stopPolling()
  pollTimer = setInterval(() => {
    if (!props.projectId) return
    void refresh()
  }, 10000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

// 浮框打开期间每秒推进 nowTick，让进行中任务的「耗时」实时跳动
function startTick() {
  stopTick()
  tickTimer = setInterval(() => {
    nowTick.value = Date.now()
  }, 1000)
}

function stopTick() {
  if (tickTimer) {
    clearInterval(tickTimer)
    tickTimer = null
  }
}

watch(() => props.projectId, (nextId) => {
  seenAwaitingIds.value = new Set()
  if (nextId) void refresh()
  // 徽标不依赖浮框是否打开：持续轮询，新任务出现即更新
  startPolling()
}, { immediate: true })

watch(modalOpen, (nextOpen) => {
  if (nextOpen) {
    void refresh()
    startTick()
  } else {
    stopTick()
  }
})

/** 徽标计数外发：左栏「数据来源」行右侧的小图标靠它显示进行中的文件接入任务。 */
watch(activeCount, (active) => {
  emit('counts', { active, awaiting: 0 })
}, { immediate: true })

function closeMenu() {
  open.value = false
  if (isModal.value) emit('update:open', false)
}

function openOnboarding(item) {
  closeMenu()
  requestOpenOnboardingTask(item.job_id, item.datasource_name || '')
  emit('navigate-project')
}

async function pauseOnboarding(item) {
  try {
    await api.fileOnboarding.pauseJob(item.job_id)
    message.success(t('接入任务已暂停'))
    await refresh(true)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('暂停失败'))
  }
}

async function resumeOnboarding(item) {
  try {
    await api.fileOnboarding.resumeJob(item.job_id)
    message.success(t('接入任务已恢复，从断点继续'))
    await refresh(true)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('恢复失败'))
  }
}

async function cancelOnboarding(item) {
  try {
    await api.fileOnboarding.cancelJob(item.job_id)
    message.success(t('接入任务已取消'))
    await refresh(true)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('取消失败'))
  }
}

onMounted(() => document.addEventListener('click', onDocumentClick))
onUnmounted(() => document.removeEventListener('click', onDocumentClick))
onUnmounted(() => {
  stopPolling()
  stopTick()
})
</script>

<style scoped>
.pipeline-tasks { position: relative; }

.pipeline-tasks-trigger {
  position: relative;
  height: 30px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 9px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  box-shadow: none;
  color: #64748b;
  cursor: pointer;
  font-size: 12px;
  font-weight: 500;
  transition: border-color .16s ease, box-shadow .16s ease, background .16s ease, color .16s ease;
}
.pipeline-tasks-trigger:hover,
.pipeline-tasks-trigger.open {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #334155;
}
.pipeline-tasks-trigger__label { line-height: 16px; }
.pipeline-tasks-trigger__count {
  min-width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 4px;
  border: 2px solid #fff;
  border-radius: 8px;
  background: #ef4444;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
}
.pipeline-tasks-trigger__count.is-awaiting {
  background: #f59e0b;
  border-color: #fef3c7;
  color: #fff;
}
.pipeline-tasks-trigger.has-awaiting {
  border-color: #fcd34d;
  background: #fffbeb;
  color: #b45309;
}
/* 有进行中后台任务时：图标转圈（LoadingOutlined 自带旋转），整体高亮主题色 */
.pipeline-tasks-trigger__spinner {
  color: #4f46e5;
}
.pipeline-tasks-trigger.is-active {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4f46e5;
}

.pipeline-tasks-menu {
  position: absolute;
  top: 40px;
  left: 0;
  width: 560px;
  max-height: 520px;
  overflow-y: auto;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  box-shadow: 0 14px 36px rgba(15, 23, 42, 0.12);
  padding: 12px;
  z-index: 300;
}

/* 弹框形态（mode="modal"）：内容放进 a-modal，不再需要浮层定位/白底/阴影/滚动条上限 */
.pipeline-tasks--modal .pipeline-tasks-menu {
  position: static;
  top: auto;
  left: auto;
  width: auto;
  max-height: none;
  overflow: visible;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
  padding: 0;
}

.pipeline-tasks-menu-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}
.pipeline-tasks-menu-head strong { color: #0f172a; font-size: 13px; }
.pipeline-tasks-menu-head span { color: #64748b; font-size: 11px; flex: 1; }

/* 分类 TAB 已删除（用户 2026-09-30：合并成单一列表，不再需要 TAB 栏与自写分段样式） */

.pipeline-tasks-section {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 8px 10px;
  margin-bottom: 10px;
}
.pipeline-tasks-section:last-child { margin-bottom: 0; }
.pipeline-tasks-list { display: grid; gap: 6px; }

/* 任务行两行排布：第一行名称/状态/步骤，第二行进度/操作/复制 ID，不再一行挤满 */
.pipeline-tasks-row {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.pipeline-tasks-row-line {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}
.pipeline-tasks-row-line--meta { gap: 10px; }
.pipeline-tasks-row-line--meta .pipeline-tasks-row-step {
  flex: 1;
  min-width: 0;
}
.pipeline-tasks-row-dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #cbd5e1;
}
.pipeline-tasks-row.tone-running .pipeline-tasks-row-dot,
.pipeline-tasks-row.tone-queued .pipeline-tasks-row-dot,
.pipeline-tasks-row.tone-pending .pipeline-tasks-row-dot,
.pipeline-tasks-row.tone-parsing .pipeline-tasks-row-dot,
.pipeline-tasks-row.tone-extracting .pipeline-tasks-row-dot,
.pipeline-tasks-row.tone-merging .pipeline-tasks-row-dot { background: #4f46e5; }
.pipeline-tasks-row.tone-paused .pipeline-tasks-row-dot { background: #94a3b8; }
.pipeline-tasks-row.tone-completed .pipeline-tasks-row-dot { background: #16a34a; }
.pipeline-tasks-row.tone-failed .pipeline-tasks-row-dot { background: #dc2626; }

.pipeline-tasks-row-line > strong {
  flex: 0 1 auto;
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pipeline-tasks-row-line > em {
  flex: 0 0 auto;
  padding: 0 6px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #475569;
  font-size: 10px;
  font-style: normal;
  white-space: nowrap;
}
.pipeline-tasks-row-line .pipeline-tasks-row-step {
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pipeline-tasks-copy-btn {
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 5px;
  background: none;
  color: #94a3b8;
  cursor: pointer;
  font-size: 11px;
  line-height: 1;
  transition: color .14s ease, background .14s ease, border-color .14s ease;
}
.pipeline-tasks-copy-btn:hover {
  color: #4f46e5;
  background: #eef2ff;
  border-color: #e0e7ff;
}

.pipeline-tasks-row-progress {
  flex: 1;
  min-width: 60px;
  display: flex;
  align-items: center;
  gap: 6px;
}
.pipeline-tasks-row-progress i {
  flex: 1;
  height: 4px;
  overflow: hidden;
  border-radius: 999px;
  background: #e2e8f0;
}
.pipeline-tasks-row-progress b {
  height: 100%;
  display: block;
  border-radius: 999px;
  background: #4f46e5;
}
.pipeline-tasks-row-progress em { color: #94a3b8; font-size: 10px; font-style: normal; }

.pipeline-tasks-row-actions { flex: 0 0 auto; display: flex; align-items: center; gap: 2px; }
.pipeline-tasks-row-actions :deep(.ant-btn) { padding: 0 4px; height: auto; font-size: 11px; }

.pipeline-tasks-row-time {
  flex: 0 0 auto;
  margin-right: auto;
  color: #94a3b8;
  font-size: 10px;
  white-space: nowrap;
}

.pipeline-tasks-empty {
  margin: 0;
  padding: 12px 0;
  color: #94a3b8;
  font-size: 11px;
  text-align: center;
}
</style>
