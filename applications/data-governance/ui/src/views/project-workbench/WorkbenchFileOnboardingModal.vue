<template>
  <a-modal
    :open="open"
    :width="modalWidth"
    :footer="null"
    :mask-closable="false"
    wrap-class-name="workbench-file-onboarding-modal"
    @update:open="$emit('update:open', $event)"
  >
    <template #title>
      <div class="onboarding-title">
        <strong>{{ $t('文件接入') }}</strong>
        <span v-if="datasourceName">{{ datasourceName }}</span>
        <a-tooltip v-if="job?.job_id" :title="$t('复制任务 ID：\u007b0\u007d', [job.job_id])">
          <button
            type="button"
            class="onboarding-copy-btn"
            :aria-label="$t('复制任务 ID')"
            @click="copyJobId"
          >
            <CopyOutlined />
          </button>
        </a-tooltip>
        <span v-if="jobTimeText" class="onboarding-job-time">{{ jobTimeText }}</span>
      </div>
    </template>

    <a-spin :spinning="loading && !job">
      <div v-if="!job && loading" class="onboarding-state">{{ $t('正在读取接入任务…') }}</div>
      <div v-else-if="!job" class="onboarding-state">{{ $t('没有可展示的接入任务') }}</div>

      <template v-else>
        <div class="onboarding-gallery">
        <button
          v-if="pendingJobs.length > 1"
          type="button"
          class="onboarding-gallery-nav onboarding-gallery-nav--prev"
          :disabled="!hasPreviousJob"
          :aria-label="$t('上一个文件接入')"
          :title="$t('上一个文件接入')"
          @click="previousJob"
        >
          <LeftOutlined />
        </button>
        <div
          class="onboarding-body"
          :class="{ 'has-decision': hasDecision, 'is-ingestion-plan': isIngestionPlanDecision }"
        >
        <!-- 进行中文件接入画廊指示：第 X / N 个 + 当前文件名，左右箭头在弹框两侧切换 -->
        <div v-if="pendingJobs.length > 1" class="onboarding-job-switcher">
          <span class="onboarding-job-switcher-label"> {{ $t('第 \u007b0\u007d / \u007b1\u007d 个', [activeJobIndex >= 0 ? activeJobIndex + 1 : '-', pendingJobs.length]) }} </span>
          <span class="onboarding-job-switcher-name" :title="activeJobName">{{ activeJobName }}</span>
          <span class="onboarding-job-switcher-hint">{{ $t('可在弹框左右两侧箭头切换查看其它进行中的文件接入') }}</span>
        </div>
        <!-- 步骤时间线 -->
        <div class="onboarding-steps">
          <div class="onboarding-progress-row">
            <a-progress
              :percent="Number(job.progress || 0)"
              :status="job.status === 'failed' ? 'exception' : 'active'"
              :stroke-width="8"
              :show-info="false"
            />
            <span class="onboarding-status-label">{{ statusLabel }}</span>
          </div>
          <div class="onboarding-step-list">
            <div
              v-for="(step, index) in job.steps"
              :key="step.key"
              class="onboarding-step"
              :class="`is-${step.status}`"
            >
              <span class="onboarding-step-icon">
                <LoadingOutlined v-if="step.status === 'running'" spin />
                <CheckCircleFilled v-else-if="step.status === 'completed'" />
                <CloseCircleFilled v-else-if="step.status === 'failed'" />
                <QuestionCircleFilled v-else-if="step.status === 'awaiting_decision'" />
                <span v-else class="onboarding-step-dot">{{ index + 1 }}</span>
              </span>
              <span class="onboarding-step-copy">
                <strong>{{ step.label }}</strong>
                <small v-if="step.error" class="onboarding-step-error">{{ step.error }}</small>
                <small v-else-if="step.summary">{{ formatStepSummary(step.key, step.summary) }}</small>
                <small v-else>{{ step.description }}</small>
              </span>
            </div>
          </div>

          <!-- 未作为数据表导入的 Sheet：显式列出名字与原因，
               避免用户只看到「表少了一张」却无从判断是漏了还是被跳过了 -->
          <div
            v-if="skippedSheets.length"
            class="onboarding-skipped"
            :aria-label="$t('未导入的 Sheet')"
          >
            <strong>{{ $t('未作为数据表导入的 Sheet（\u007b0\u007d）', [skippedSheets.length]) }}</strong>
            <ul>
              <li
                v-for="item in skippedSheets"
                :key="item.sheet_name"
              >
                <span class="onboarding-skipped-name">{{ item.sheet_name }}</span>
                <span class="onboarding-skipped-reason">{{ item.reason }}</span>
              </li>
            </ul>
          </div>
        </div>

        <!-- 决策卡片（ask 契约渲染）：左右分栏右侧动态决策栏 -->
        <section
          v-if="hasDecision"
          class="onboarding-decision"
          :aria-label="$t('接入决策')"
        >
          <!-- 接入计划向导：Sheet/表头/字段/主键 可视化确认（一键采用 AI 草稿） -->
          <WorkbenchFileIngestionWizard
            v-if="isIngestionPlanDecision"
            :plan="ingestionPlan"
            :preview="ingestionPreview"
            :submitting="submitting"
            @submit="submitIngestionPlan"
          />

          <template v-else>
          <div class="onboarding-decision-head">
            <strong>{{ $t('需要您确认') }}</strong>
            <span>{{ decisionEvidenceText }}</span>
          </div>
          <div class="onboarding-decision-list">
          <article
            v-for="question in job.decision.questions"
            :key="question.id"
            class="onboarding-decision-card"
          >
            <header class="onboarding-decision-card-head">
              <span>{{ question.header || question.id }}</span>
              <em v-if="question.options?.length" :class="question.multi_select ? 'is-multi' : 'is-single'">{{ question.multi_select ? $t('可多选') : $t('单选') }}</em>
              <em v-if="question.required">{{ $t('必答') }}</em>
              <em v-if="question.suggestion || question.suggestion_selected?.length" class="is-suggested">{{ $t('AI 建议已预选') }}</em>
            </header>
            <p class="onboarding-decision-question">{{ question.question }}</p>
            <p v-if="question.detail" class="onboarding-decision-detail">{{ question.detail }}</p>
            <div
              v-if="question.options?.length"
              class="onboarding-decision-options"
              :role="question.multi_select ? 'group' : 'radiogroup'"
            >
              <button
                v-for="option in question.options"
                :key="option.value"
                type="button"
                class="onboarding-decision-option"
                :class="{ selected: answerFor(question).selected.includes(option.value) }"
                :role="question.multi_select ? 'checkbox' : 'radio'"
                :aria-checked="answerFor(question).selected.includes(option.value)"
                :disabled="submitting"
                @click="toggleOption(question, option.value)"
              >
                <span class="onboarding-decision-option-check" aria-hidden="true">
                  {{ answerFor(question).selected.includes(option.value) ? '✓' : '' }}
                </span>
                <span class="onboarding-decision-option-copy">
                  <span class="onboarding-decision-option-label">{{ option.label }}</span>
                  <span v-if="option.description" class="onboarding-decision-option-desc">{{ option.description }}</span>
                </span>
              </button>
            </div>
            <textarea
              v-else-if="question.input_kind !== 'number'"
              :value="answerFor(question).custom"
              class="onboarding-decision-input"
              rows="2"
              :placeholder="$t('请输入\u007b0\u007d', [question.header || $t('回答')])"
              :disabled="submitting"
              @input="event => setAnswer(question.id, { custom: event.target.value })"
            />
            <label
              v-if="!question.options?.length"
              class="onboarding-decision-skip"
            >
              <input
                type="checkbox"
                :checked="answerFor(question).skipped"
                :disabled="submitting"
                @change="event => setAnswer(question.id, { skipped: event.target.checked })"
              > {{ $t('暂不处理\u007b0\u007d', [question.required ? $t('（显式跳过本问题）') : '']) }}
            </label>
          </article>
          </div>
          <div class="onboarding-decision-actions">
            <a-button
              size="small"
              :disabled="submitting"
              @click="applyAllSuggestions"
            > {{ $t('全部按 AI 建议') }} </a-button>
            <a-button
              size="small"
              :disabled="submitting"
              @click="deferAll"
            > {{ $t('全部暂缓') }} </a-button>
            <a-button
              type="primary"
              :loading="submitting"
              @click="submitAnswers"
            > {{ $t('提交决策') }} </a-button>
            <span class="onboarding-decision-hint">{{ $t('已按 AI 建议预选，可直接提交；结果可在完成摘要中回看') }}</span>
          </div>
          </template>
        </section>

        <!-- 失败态 -->
        <section v-else-if="job.status === 'failed'" class="onboarding-failed">
          <div class="onboarding-failed-head">
            <CloseCircleFilled />
            <div class="onboarding-failed-copy">
              <strong>{{ $t('接入失败：\u007b0\u007d', [job.error || $t('未知错误')]) }}</strong>
              <span>{{ $t('可重试当前步骤。') }}</span>
            </div>
          </div>
          <div class="onboarding-failed-actions">
            <a-button type="primary" :loading="retrying" @click="retryJob">{{ $t('重试当前步骤') }}</a-button>
          </div>
        </section>

        <!-- 完成摘要 -->
        <section v-else-if="job.status === 'completed'" class="onboarding-done">
          <CheckCircleFilled class="onboarding-done-icon" />
          <div class="onboarding-done-copy">
            <strong>{{ $t('文件接入完成') }}</strong>
            <p>{{ completedSummaryText }}</p>
          </div>
          <a-button type="primary" @click="$emit('finish')">{{ $t('完成') }}</a-button>
        </section>

        <!-- 运行态提示 -->
        <p v-else class="onboarding-running-note">
          {{ job.status === 'cancelled' ? $t('任务已取消') : $t('接入流程正在执行，请稍候…') }}
        </p>

        <div class="onboarding-footer">
          <a-button
            v-if="['queued', 'running', 'awaiting_decision'].includes(job.status)"
            size="small"
            :loading="pausing"
            @click="pauseJob"
          > {{ $t('暂停') }} </a-button>
          <a-button
            v-else-if="job.status === 'paused'"
            size="small"
            type="primary"
            :loading="resuming"
            @click="resumeJob"
          > {{ $t('继续执行') }} </a-button>
          <a-button
            v-if="['queued', 'running', 'awaiting_decision', 'paused'].includes(job.status)"
            size="small"
            danger
            :loading="cancelling"
            @click="cancelJob"
          > {{ $t('取消接入') }} </a-button>
          <span class="onboarding-footer-note">{{ $t('关闭弹框后任务继续在后台执行，可从顶栏「后台任务」回看') }}</span>
        </div>
        </div>
        <button
          v-if="pendingJobs.length > 1"
          type="button"
          class="onboarding-gallery-nav onboarding-gallery-nav--next"
          :disabled="!hasNextJob"
          :aria-label="$t('下一个文件接入')"
          :title="$t('下一个文件接入')"
          @click="nextJob"
        >
          <RightOutlined />
        </button>
        </div>
      </template>
    </a-spin>
  </a-modal>
</template>

<script setup>
import { computed, onUnmounted, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  CheckCircleFilled,
  CloseCircleFilled,
  CopyOutlined,
  LeftOutlined,
  LoadingOutlined,
  QuestionCircleFilled,
  RightOutlined,
} from '@ant-design/icons-vue'
import api from '@/api'
import { copyText } from '@/utils/clipboard'
import { formatTaskClock, formatTaskDuration, taskDurationEndIso } from '@/utils/taskDuration'
import { onboardingDecisionActive } from './pipelineTaskState'
import WorkbenchFileIngestionWizard from './WorkbenchFileIngestionWizard.vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: '' },
  jobId: { type: String, default: '' },
  datasourceId: { type: [Number, String], default: '' },
  datasourceName: { type: String, default: '' },
})

const emit = defineEmits(['update:open', 'finish'])

const job = ref(null)
const loading = ref(false)
const submitting = ref(false)
const retrying = ref(false)
const cancelling = ref(false)
const pausing = ref(false)
const resuming = ref(false)
const answers = reactive({})
let pollTimer = null
let pollInFlight = false
let pollAttempt = 0
let pendingJobsTimer = null

// 项目下「进行中」的文件接入任务（queued/running/awaiting_decision/paused），
// 供弹框内画廊式切换浏览：不只待确认，任何阶段的进行中任务都能左右切换查看。
const ACTIVE_JOB_STATUSES = ['queued', 'running', 'awaiting_decision', 'paused']
const pendingJobs = ref([])
const activeJobId = ref('')

// 加载项目下进行中的文件接入任务，供弹框内左右切换
async function loadPendingJobs() {
  if (!props.projectId) {
    pendingJobs.value = []
    return
  }
  try {
    const response = await api.fileOnboarding.listJobs({ project_id: Number(props.projectId) })
    const items = (response?.items || response || [])
    pendingJobs.value = items
      .filter(item => item?.job_id && ACTIVE_JOB_STATUSES.includes(item.status))
      .slice(0, 50)
  } catch (error) {
    console.error('Failed to list active onboarding jobs:', error)
    pendingJobs.value = []
  }
}

function switchOnboardingJob(jobId) {
  if (!jobId || jobId === activeJobId.value) return
  activeJobId.value = jobId
  Object.keys(answers).forEach(key => delete answers[key])
  void loadJob(jobId).then(startPolling)
}

// 当前任务在「进行中任务」画廊里的位置（用于「第 X / N 个」指示与左右切换）
const activeJobIndex = computed(() => {
  const id = currentJobId.value
  return pendingJobs.value.findIndex(item => item?.job_id === id)
})
const activeJobName = computed(() => {
  const id = currentJobId.value
  const item = pendingJobs.value.find(entry => entry?.job_id === id)
  return item?.datasource_name || job.value?.datasource_name || datasourceName || ''
})
const hasPreviousJob = computed(() => activeJobIndex.value > 0)
// 当前任务不在「进行中」列表（例如点开的是已完成任务）时，允许向右切到第一个进行中任务
const hasNextJob = computed(() => (
  activeJobIndex.value === -1
    ? pendingJobs.value.length > 0
    : activeJobIndex.value < pendingJobs.value.length - 1
))

function previousJob() {
  if (!hasPreviousJob.value) return
  switchOnboardingJob(pendingJobs.value[activeJobIndex.value - 1]?.job_id)
}

function nextJob() {
  if (!hasNextJob.value) return
  const nextIndex = activeJobIndex.value === -1 ? 0 : activeJobIndex.value + 1
  switchOnboardingJob(pendingJobs.value[nextIndex]?.job_id)
}

// 决策提交后推进到下一个待确认文件：先刷新待确认队列（含后台仍在解析、刚
// 进入 awaiting_decision 的任务），若存在其它 awaiting_decision 任务则切换过去。
// 返回是否已切换；未切换说明当前已是最后一个待确认文件，由调用方恢复进度轮询。
async function advanceToNextPendingJob(afterJobId) {
  await loadPendingJobs()
  const next = pendingJobs.value.find(
    item => item?.job_id && item.job_id !== afterJobId && item.status === 'awaiting_decision',
  )
  if (!next?.job_id) return false
  switchOnboardingJob(next.job_id)
  return true
}

// 决策模式下轮询待确认队列：多文件解析有先后，刚解析完成的任务会陆续进入
// awaiting_decision，需要周期性刷新切换器清单；只刷新队列，不重载当前任务
// 数据，避免打断用户正在编辑的接入计划。
function startPendingJobsPolling() {
  stopPendingJobsPolling()
  pendingJobsTimer = setInterval(() => {
    if (!props.open || !props.projectId) return
    void loadPendingJobs()
  }, 3000)
}

function stopPendingJobsPolling() {
  if (pendingJobsTimer) {
    clearInterval(pendingJobsTimer)
    pendingJobsTimer = null
  }
}

// 当前激活的接入任务 ID（支持弹框内多文件切换）
const currentJobId = computed(() => activeJobId.value || props.jobId || '')

function copyJobId() {
  void copyText(job.value?.job_id || currentJobId.value, t('任务 ID'))
}

const STEP_LABELS = {}
const statusLabel = computed(() => ({
  queued: t('排队中'),
  running: t('执行中'),
  awaiting_decision: t('等待决策'),
  paused: t('已暂停'),
  completed: t('已完成'),
  failed: t('失败'),
  cancelled: t('已取消'),
}[job.value?.status] || job.value?.status || ''))

// 任务开始时间与耗时（运行中随轮询刷新）
const jobTimeText = computed(() => {
  const jobValue = job.value || {}
  const created = jobValue.created_at || jobValue.started_at || ''
  const clock = formatTaskClock(created)
  if (clock === '-') return ''
  return t('开始 {0} · 耗时 {1}', [clock, formatTaskDuration(created, taskDurationEndIso(jobValue, Date.now()))])
})

const decisionEvidenceText = computed(() => {
  const evidence = job.value?.decision?.evidence || {}
  const parts = []
  if (evidence.auto_confirmed_count) parts.push(t('已自动确认 {0} 条', [evidence.auto_confirmed_count]))
  if (evidence.candidate_count != null) parts.push(t('候选 {0} 条', [evidence.candidate_count]))
  if (evidence.cross_source_candidate_count) parts.push(t('跨数据来源 {0} 条', [evidence.cross_source_candidate_count]))
  if (evidence.composite_candidate_count) parts.push(t('组合键候选 {0} 条', [evidence.composite_candidate_count]))
  if (evidence.composite_evidence_gap) parts.push(t('组合键探测：行还没生成数据，暂缺依据'))
  if (evidence.long_name_skipped_count) parts.push(t('超长名称跳过 {0} 条', [evidence.long_name_skipped_count]))
  if (Array.isArray(evidence.ambiguous_sheets) && evidence.ambiguous_sheets.length) {
    parts.push(t('歧义 Sheet：{0}', [evidence.ambiguous_sheets.join('、')]))
  }
  if (Array.isArray(evidence.candidates)) parts.push(t('涉及 {0} 张表', [Object.keys(evidence.candidates).length]))
  return parts.join(' · ')
})

const hasDecision = computed(() => (
  job.value?.status === 'awaiting_decision'
  && Array.isArray(job.value?.decision?.questions)
  && job.value.decision.questions.length > 0
))

// 接入计划向导：仅在「等待决策」且决策类型为 ingestion_plan 时展示；
// 确认后任务转为 queued/running 但 decision.kind 仍保留 ingestion_plan（后端
// answer 后只置 answered=true、status=queued），必须同时判断 status，否则确认后
// 仍停留在三栏向导，右侧字段配置栏一直宽着不关。
const isIngestionPlanDecision = computed(() => (
  job.value?.status === 'awaiting_decision'
  && job.value?.decision?.kind === 'ingestion_plan'
))
const ingestionPlan = computed(() => job.value?.decision?.evidence?.ingestion_plan || { sheets: [] })
const ingestionPreview = computed(() => job.value?.decision?.evidence?.preview || {})

// 弹框宽度按内容/状态动态：决策向导宽、运行中/完成态窄，避免右侧大片空白
const modalWidth = computed(() => {
  if (isIngestionPlanDecision.value) {
    const sheets = ingestionPlan.value?.sheets || []
    const maxFields = Math.max(0, ...sheets.map(sheet => (sheet?.fields || []).length))
    // 字段列数少（≤ 10）时预览区不宽，收窄弹框，避免右侧留白
    return maxFields <= 10 ? 'min(1120px, calc(100vw - 48px))' : 'min(1440px, calc(100vw - 48px))'
  }
  // 标准决策：左右分栏，保留中等宽度
  if (hasDecision.value) {
    return 'min(900px, calc(100vw - 48px))'
  }
  // 运行中 / 完成 / 失败：只有步骤时间线与提示，收窄
  return 'min(720px, calc(100vw - 48px))'
})

// 模板接入：被跳过的说明/报告类 Sheet（名字 + 原因），来自校验/结构写入步骤的 summary
const skippedSheets = computed(() => {
  const steps = job.value?.steps || []
  for (const key of ['write_structure_template', 'validate_template_format']) {
    const summary = steps.find(step => step.key === key)?.summary || {}
    const list = summary.skipped_sheets
    if (Array.isArray(list) && list.length) {
      return list.filter(item => item?.sheet_name)
    }
  }
  return []
})

const completedSummaryText = computed(() => {
  const result = job.value?.result || {}
  const final = result.final || {}
  const parts = []
  if (final.tables_total != null) parts.push(t('接入 {0} 张表', [final.tables_total]))
  else if (final.rows_pending) parts.push(t('数据行正在后台入库，问题行自动排除并如实报告'))
  const rel = final.relationship_candidates || {}
  if (rel.verified_count) parts.push(t('关系候选 {0} 条（含跨源 {1} 条）', [rel.verified_count, rel.cross_source_candidate_count || 0]))
  const keys = result.identify_primary_keys || {}
  if (keys.plan_confirmed_table_count) parts.push(t('接入计划确认 {0} 张表业务键', [keys.plan_confirmed_table_count]))
  if (keys.confirmed_table_count) parts.push(t('已确认 {0} 张表业务键', [keys.confirmed_table_count]))
  if (keys.auto_confirmed_table_count) parts.push(t('AI 预确认 {0} 张表业务键', [keys.auto_confirmed_table_count]))
  if (keys.auto_suggested_table_count) parts.push(t('AI 建议自动应用 {0} 张表业务键', [keys.auto_suggested_table_count]))
  if (keys.fallback_applied_table_count) parts.push(t('确定性兜底 {0} 张表业务键', [keys.fallback_applied_table_count]))
  return parts.join('；') || t('接入结果已写入数据来源。')
})

// 计算某问题的 AI 建议默认选择：
// 优先 suggestion / suggestion_selected；旧版决策没有建议字段时，
// 单选默认选第一个选项、多选默认全选（保证提交时每个问题都有合法回答）
function suggestedValuesFor(question) {
  if (question?.suggestion) return [String(question.suggestion)]
  if (Array.isArray(question?.suggestion_selected) && question.suggestion_selected.length) {
    return question.suggestion_selected.map(String)
  }
  const options = Array.isArray(question?.options) ? question.options : []
  if (!options.length) return []
  if (question?.multi_select) return options.map(option => String(option.value))
  return [String(options[0].value)]
}

function answerFor(question) {
  if (!answers[question.id]) {
    answers[question.id] = { selected: suggestedValuesFor(question), custom: '', skipped: false }
  }
  return answers[question.id]
}

function setAnswer(questionId, patch = {}) {
  Object.assign(answerFor({ id: questionId }), patch)
}

function toggleOption(question, value) {
  const answer = answerFor(question)
  if (question.multi_select) {
    const next = answer.selected.includes(value)
      ? answer.selected.filter(item => item !== value)
      : [...answer.selected, value]
    setAnswer(question.id, { selected: next, skipped: false })
  } else {
    setAnswer(question.id, { selected: [value], skipped: false })
  }
}

// 批量操作：一键按 AI 建议预选全部问题，或全部暂缓
function applyAllSuggestions() {
  const questions = job.value?.decision?.questions || []
  for (const question of questions) {
    setAnswer(question.id, { selected: suggestedValuesFor(question), custom: '', skipped: false })
  }
  message.success(t('已按 AI 建议预选，可直接提交'))
}

function deferAll() {
  const questions = job.value?.decision?.questions || []
  for (const question of questions) {
    setAnswer(question.id, { selected: [], custom: '', skipped: true })
  }
  message.success(t('已全部暂缓，可提交继续接入'))
}

async function loadJob(jobId, { silent = false } = {}) {
  if (!jobId || !props.projectId) {
    if (!silent) job.value = null
    return
  }
  loading.value = true
  try {
    // request 拦截器已解包 BaseResponse.data：此处 response 即 {job, ...}
    const response = await api.fileOnboarding.getJob(jobId)
    job.value = response?.job || response || null
  } catch (error) {
    console.error('Failed to load file onboarding job:', error)
    job.value = null
    if (!silent) {
      message.error(error?.response?.data?.detail || error?.message || t('接入任务读取失败'))
    }
  } finally {
    loading.value = false
  }
}

function startPolling() {
  stopPolling()
  if (!currentJobId.value) return
  // 决策/准入面板打开期间（awaiting_decision）不轮询，避免页面持续刷新
  // 打断用户操作；提交决策/准入确认后再恢复轮询跟进执行进度
  if (job.value && !['queued', 'running'].includes(job.value.status)) return
  const pollDelays = [1500, 2000, 3000, 5000]
  const scheduleNext = () => {
    if (!props.open || !currentJobId.value || (job.value && !['queued', 'running'].includes(job.value.status))) return
    const delay = pollDelays[Math.min(pollAttempt, pollDelays.length - 1)]
    pollTimer = setTimeout(async () => {
      pollTimer = null
      if (pollInFlight || !props.open || !currentJobId.value) return scheduleNext()
      pollInFlight = true
      try {
        await loadJob(currentJobId.value, { silent: true })
        pollAttempt = Math.min(pollAttempt + 1, pollDelays.length - 1)
      } finally {
        pollInFlight = false
      }
      if (job.value && !['queued', 'running'].includes(job.value.status)) return
      scheduleNext()
    }, delay)
  }
  pollAttempt = 0
  scheduleNext()
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  pollInFlight = false
  pollAttempt = 0
}

watch(() => props.open, (nextOpen) => {
  if (nextOpen) {
    Object.keys(answers).forEach(key => delete answers[key])
    activeJobId.value = props.jobId || ''
    void loadPendingJobs()
    void loadJob(props.jobId).then(startPolling)
  } else {
    stopPolling()
    stopPendingJobsPolling()
    onboardingDecisionActive.value = false
  }
})

// 弹框打开且当前任务进入「等待决策」时，通知后台任务轮询不要再自动重开弹框；
// 退出决策态（已提交/运行中/关闭）时解除，让后台任务重新接管后续新任务的自动打开。
// 决策态同时启动待确认队列轮询，接住后台陆续解析完成的新文件。
watch(
  () => [props.open, job.value?.status],
  ([open, status]) => {
    const deciding = Boolean(open && status === 'awaiting_decision')
    onboardingDecisionActive.value = deciding
    if (deciding) {
      startPendingJobsPolling()
    } else {
      stopPendingJobsPolling()
    }
  },
  { immediate: true },
)

watch(() => props.jobId, (nextJobId) => {
  if (props.open) {
    Object.keys(answers).forEach(key => delete answers[key])
    void loadJob(nextJobId).then(startPolling)
  }
})

async function submitAnswers() {
  const decision = job.value?.decision
  // 用当前显示任务的 job_id 提交，保证 job_id 与 decision.decision_id 一致，
  // 避免多任务切换时 activeJobId 已变而 job.value 尚未刷新导致的「决策不存在」。
  const jobId = job.value?.job_id || currentJobId.value
  if (!decision?.decision_id || !jobId) return
  const questions = decision.questions || []
  const payloadAnswers = questions.map(question => {
    const answer = answerFor(question)
    return {
      id: question.id,
      selected: answer.selected,
      ...(answer.custom ? { custom: answer.custom } : {}),
      skipped: answer.skipped,
    }
  })
  submitting.value = true
  try {
    await api.fileOnboarding.answerDecision(jobId, decision.decision_id, { answers: payloadAnswers })
    Object.keys(answers).forEach(key => delete answers[key])
    const advanced = await advanceToNextPendingJob(jobId)
    if (advanced) {
      message.success(t('决策已记录，已切换到下一个待确认文件'))
    } else {
      message.success(t('决策已记录，接入流程继续执行'))
      await loadJob(jobId)
      startPolling()
    }
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('决策提交失败'))
  } finally {
    submitting.value = false
  }
}

// 接入计划向导提交：把（可能编辑过的）计划作为自定义回答整体回传
async function submitIngestionPlan(plan = {}) {
  const decision = job.value?.decision
  // 用当前显示任务的 job_id 提交，保证与 decision.decision_id 一致
  const jobId = job.value?.job_id || currentJobId.value
  if (!decision?.decision_id || !jobId) return
  const custom = JSON.stringify(plan || {})
  submitting.value = true
  try {
    await api.fileOnboarding.answerDecision(jobId, decision.decision_id, {
      answers: [{ id: 'ingestion_plan', selected: [], custom, skipped: false }],
    })
    Object.keys(answers).forEach(key => delete answers[key])
    const advanced = await advanceToNextPendingJob(jobId)
    if (advanced) {
      message.success(t('接入计划已确认，已切换到下一个待确认文件'))
    } else {
      message.success(t('接入计划已确认，接入流程继续执行'))
      await loadJob(jobId)
      startPolling()
    }
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('接入计划提交失败'))
  } finally {
    submitting.value = false
  }
}

async function retryJob() {
  if (!currentJobId.value) return
  retrying.value = true
  try {
    await api.fileOnboarding.retryJob(currentJobId.value)
    message.success(t('已重新排队，将从失败步骤继续'))
    await loadJob(currentJobId.value)
    startPolling()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('重试失败'))
  } finally {
    retrying.value = false
  }
}

async function cancelJob() {
  if (!currentJobId.value) return
  cancelling.value = true
  try {
    await api.fileOnboarding.cancelJob(currentJobId.value)
    message.success(t('接入任务已取消'))
    await loadJob(currentJobId.value)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('取消失败'))
  } finally {
    cancelling.value = false
  }
}

async function pauseJob() {
  if (!currentJobId.value) return
  pausing.value = true
  try {
    await api.fileOnboarding.pauseJob(currentJobId.value)
    message.success(t('接入任务已暂停'))
    await loadJob(currentJobId.value)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('暂停失败'))
  } finally {
    pausing.value = false
  }
}

async function resumeJob() {
  if (!currentJobId.value) return
  resuming.value = true
  try {
    await api.fileOnboarding.resumeJob(currentJobId.value)
    message.success(t('接入任务已恢复，从断点继续'))
    await loadJob(currentJobId.value)
    startPolling()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('恢复失败'))
  } finally {
    resuming.value = false
  }
}

function formatStepSummary(key, summary = {}) {
  if (!summary || typeof summary !== 'object') return ''
  const skippedCount = Array.isArray(summary.skipped_sheets) ? summary.skipped_sheets.length : 0
  const pick = {
    parse_workbook: () => t('共 {0} 个 Sheet', [summary.sheet_count ?? '-']),
    // 表头类型回显在步骤里：用户能立刻确认「这次究竟按哪种表头解析」
    validate_template_format: () => summary.valid
      ? t('校验通过 · {0} 张表', [summary.table_count ?? '-'])
        + `${summary.layout_label ? ` · ${summary.layout_label}` : ''}`
        + t('{0}', [summary.warning_count ? t(' · {0} 项提示', [summary.warning_count]) : ''])
      : t('格式校验失败'),
    write_structure_template: () => [
      t('{0} 张表 · {1}', [summary.tables_total ?? '-', summary.storage_mode || t('确定性写入')]),
      summary.layout_label || summary.layout ? t('表头：{0}', [summary.layout_label || summary.layout]) : '',
      skippedCount ? t('跳过 {0} 个 Sheet', [skippedCount]) : '',
    ].filter(Boolean).join(' · '),
    build_ingestion_plan: () => [
      t('业务 {0}', [summary.business_sheet_count ?? 0]),
      t('语义语料 {0}', [summary.semantic_corpus_sheet_count ?? 0]),
      summary.discarded_sheet_count ? t('丢弃 {0}', [summary.discarded_sheet_count]) : '',
      summary.primary_key_table_count ? t('主键 {0} 表', [summary.primary_key_table_count]) : '',
    ].filter(Boolean).join(' · ') || t('已生成接入计划'),
    classify_sheets: () => [
      t('业务 {0}', [summary.business_sheet_count ?? 0]),
      t('辅助 {0}', [summary.auxiliary_sheet_count ?? 0]),
      summary.skipped_sheet_count ? t('跳过 {0}', [summary.skipped_sheet_count]) : '',
    ].filter(Boolean).join(' · '),
    write_structure: () => [
      t('{0} 张表 · {1}', [summary.tables_total ?? '-', summary.storage_mode || '']),
      summary.skipped_sheet_count ? t('跳过无用 Sheet {0}', [summary.skipped_sheet_count]) : '',
    ].filter(Boolean).join(' · '),
    materialize_rows: () => summary.queued ? t('已提交后台物化') : (summary.message || ''),
    translate_semantics: () => t('字段 {0}/{1} 已有业务语义', [summary.translated_field_count ?? 0, summary.field_count ?? '-']),
    analyze_relationships: () => [
      summary.semantic_candidate_count ? t('候选 {0}', [summary.semantic_candidate_count]) : '',
      summary.auto_confirmed_count ? t('AI 预确认 {0}', [summary.auto_confirmed_count]) : '',
      summary.verified_count ? t('核验通过 {0}', [summary.verified_count]) : '',
      summary.cross_source_candidate_count ? t('跨源 {0}', [summary.cross_source_candidate_count]) : '',
      summary.confirmed_count ? t('已确认 {0}', [summary.confirmed_count]) : '',
      summary.composite_candidate_count ? t('组合键候选 {0}', [summary.composite_candidate_count]) : '',
      summary.composite_confirmed_count ? t('组合键确认 {0}', [summary.composite_confirmed_count]) : '',
      summary.composite_persisted_count ? t('组合键落事实 {0}', [summary.composite_persisted_count]) : '',
      summary.business_question_count ? t('业务问题 {0}', [summary.business_question_count]) : '',
      summary.long_name_skipped_count ? t('超长名称跳过 {0}', [summary.long_name_skipped_count]) : '',
    ].filter(Boolean).join(' · ') || t('无候选'),
    identify_primary_keys: () => [
      summary.plan_confirmed_table_count ? t('接入计划确认 {0} 表', [summary.plan_confirmed_table_count]) : '',
      summary.auto_confirmed_table_count ? t('AI 预确认 {0} 表', [summary.auto_confirmed_table_count]) : '',
      summary.auto_suggested_table_count ? t('AI 建议自动应用 {0} 表', [summary.auto_suggested_table_count]) : '',
      summary.fallback_applied_table_count ? t('确定性兜底 {0} 表', [summary.fallback_applied_table_count]) : '',
      summary.confirmed_table_count ? t('已确认 {0} 张表业务键', [summary.confirmed_table_count]) : '',
      summary.skipped_table_count ? t('暂缓 {0} 表', [summary.skipped_table_count]) : '',
      t('可在数据质量中心修改'),
    ].filter(Boolean).join(' · ') || (summary.candidate_count ? t('{0} 张表候选待确认', [summary.candidate_count]) : t('无候选')),
    finalize_verify: () => summary.rows_pending ? t('结构一致 · 数据行入库后台进行中') : t('契约校验通过'),
  }
  const formatter = pick[key]
  return formatter ? formatter() : ''
}

onUnmounted(() => {
  stopPolling()
  stopPendingJobsPolling()
  onboardingDecisionActive.value = false
})
</script>

<style scoped>
.onboarding-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
}
.onboarding-title strong { font-size: 16px; color: #0f172a; }
.onboarding-title span { font-size: 12px; color: #64748b; }

.onboarding-job-time {
  color: #94a3b8;
  font-size: 11px;
}
.onboarding-copy-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 2px;
  border: none;
  background: none;
  color: #94a3b8;
  cursor: pointer;
  font-size: 11px;
  line-height: 1;
}
.onboarding-copy-btn:hover { color: #4f46e5; }

.onboarding-state {
  padding: 32px;
  text-align: center;
  color: #94a3b8;
  font-size: 13px;
}

/* 左右分栏：决策出现时右侧动态新增决策栏，左侧保留步骤时间线 */
.onboarding-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.onboarding-body.has-decision {
  grid-template-columns: minmax(0, 1fr) minmax(300px, 380px);
}
.onboarding-body.has-decision .onboarding-steps { grid-column: 1; grid-row: 1; }
.onboarding-body.has-decision .onboarding-decision {
  grid-column: 2;
  grid-row: 1;
  max-height: 58vh;
  overflow-y: auto;
  position: sticky;
  top: 0;
}
.onboarding-body.has-decision .onboarding-footer { grid-column: 1 / -1; }
/* 进行中文件接入画廊指示器：横跨整行，展示当前位置与文件名 */
.onboarding-job-switcher {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border: 1px solid #dbeafe;
  border-radius: 8px;
  background: #f0f7ff;
}
.onboarding-job-switcher-label {
  flex: 0 0 auto;
  color: #1e3a8a;
  font-size: 12px;
  font-weight: 600;
}
.onboarding-job-switcher-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #334155;
  font-size: 12px;
  font-weight: 500;
}
.onboarding-job-switcher-hint { color: #64748b; font-size: 11px; }

/* 画廊式左右切换：箭头悬浮在白色弹框外两侧（定位见下方全局样式） */
.onboarding-gallery-nav {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 3;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1px solid #e2e8f0;
  background: #fff;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.18);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #334155;
  font-size: 14px;
  padding: 0;
}
.onboarding-gallery-nav:hover:not(:disabled) { border-color: #1677ff; color: #1677ff; }
.onboarding-gallery-nav:disabled { opacity: 0.35; cursor: not-allowed; }
/* 接入计划向导：左侧步骤时间线收窄为单列，右侧向导占满（宽弹框） */
.onboarding-body.is-ingestion-plan {
  grid-template-columns: minmax(180px, 220px) minmax(0, 1fr);
}
.onboarding-body.is-ingestion-plan .onboarding-steps {
  grid-column: 1;
  grid-row: 1;
  align-self: start;
  position: sticky;
  top: 0;
}
.onboarding-body.is-ingestion-plan .onboarding-step-list {
  grid-template-columns: 1fr;
}
.onboarding-body.is-ingestion-plan .onboarding-decision {
  grid-column: 2;
  grid-row: 1;
  max-height: none;
  overflow: visible;
  position: static;
  background: #fff;
  border-color: #e2e8f0;
  padding: 0;
  margin-bottom: 0;
}

.onboarding-steps {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 14px;
  background: #fff;
}

.onboarding-progress-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.onboarding-progress-row :deep(.ant-progress) { flex: 1; }
.onboarding-status-label {
  flex: 0 0 auto;
  color: #64748b;
  font-size: 12px;
}

.onboarding-step-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 18px;
}

.onboarding-step {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 8px;
}

.onboarding-step-icon {
  flex: 0 0 auto;
  width: 18px;
  margin-top: 1px;
  color: #94a3b8;
  font-size: 14px;
  display: inline-flex;
  justify-content: center;
}

.onboarding-step.is-completed .onboarding-step-icon { color: #16a34a; }
.onboarding-step.is-running .onboarding-step-icon { color: #4f46e5; }
.onboarding-step.is-failed .onboarding-step-icon { color: #dc2626; }
.onboarding-step.is-awaiting_decision .onboarding-step-icon { color: #d97706; }

.onboarding-step.is-running { background: #eef2ff; }
.onboarding-step.is-failed { background: #fef2f2; }
.onboarding-step.is-awaiting_decision { background: #fffbeb; }

.onboarding-step-dot {
  width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: #e2e8f0;
  color: #64748b;
  font-size: 10px;
  font-weight: 600;
}

.onboarding-step-copy {
  min-width: 0;
  display: grid;
  gap: 1px;
}
.onboarding-step-copy strong { color: #334155; font-size: 12px; font-weight: 600; }
.onboarding-step-copy small {
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}
.onboarding-step-copy small.onboarding-step-error { color: #b91c1c; }

.onboarding-decision {
  border: 1px solid #fde68a;
  border-radius: 10px;
  background: #fffbeb;
  padding: 12px 14px;
  margin-bottom: 14px;
}

.onboarding-decision-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
}
.onboarding-decision-head strong { color: #92400e; font-size: 13px; }
.onboarding-decision-head span { color: #a16207; font-size: 11px; }

.onboarding-decision-card {
  border: 1px solid #fde68a;
  border-radius: 8px;
  background: #fff;
  padding: 10px 12px;
  margin-bottom: 8px;
}
.onboarding-decision-card:last-of-type { margin-bottom: 0; }

.onboarding-decision-card-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.onboarding-decision-card-head span { color: #78350f; font-size: 12px; font-weight: 600; }
.onboarding-decision-card-head em {
  padding: 0 6px;
  border-radius: 4px;
  background: #fef3c7;
  color: #b45309;
  font-size: 10px;
  font-style: normal;
}
.onboarding-decision-card-head em.is-suggested {
  background: #e0e7ff;
  color: #4338ca;
}
.onboarding-decision-card-head em.is-single {
  background: #dbeafe;
  color: #1d4ed8;
}
.onboarding-decision-card-head em.is-multi {
  background: #ede9fe;
  color: #6d28d9;
}

.onboarding-decision-list {
  display: grid;
  gap: 8px;
}

.onboarding-decision-question {
  margin: 0 0 4px;
  color: #334155;
  font-size: 12px;
  line-height: 18px;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.onboarding-decision-detail {
  margin: 0 0 8px;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
  white-space: pre-line;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.onboarding-decision-options {
  display: grid;
  gap: 6px;
  margin-bottom: 8px;
}

.onboarding-decision-option {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  cursor: pointer;
  text-align: left;
  font: inherit;
  transition: border-color .14s ease, background .14s ease;
}
.onboarding-decision-option:hover { border-color: #c7d2fe; }
.onboarding-decision-option.selected { border-color: #818cf8; background: #eef2ff; }

.onboarding-decision-option-check {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid #cbd5e1;
  border-radius: 4px;
  color: #fff;
  font-size: 11px;
  margin-top: 1px;
}
.onboarding-decision-option.selected .onboarding-decision-option-check {
  border-color: #4f46e5;
  background: #4f46e5;
}

.onboarding-decision-option-copy { min-width: 0; display: grid; gap: 1px; }
.onboarding-decision-option-label {
  color: #1e293b;
  font-size: 12px;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.onboarding-decision-option-desc { color: #94a3b8; font-size: 11px; line-height: 16px; }

.onboarding-decision-input {
  width: 100%;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  font-size: 12px;
  margin-bottom: 8px;
  resize: vertical;
  box-sizing: border-box;
}

.onboarding-decision-skip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #64748b;
  font-size: 11px;
  cursor: pointer;
}

.onboarding-decision-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 4px;
}
.onboarding-decision-hint { color: #94a3b8; font-size: 11px; }

.onboarding-failed {
  display: grid;
  gap: 12px;
  padding: 14px;
  border: 1px solid #fecaca;
  border-radius: 10px;
  background: #fef2f2;
  margin-bottom: 14px;
}
.onboarding-failed-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}
.onboarding-failed-head > .anticon { color: #dc2626; font-size: 18px; margin-top: 2px; }
.onboarding-failed-copy { min-width: 0; display: grid; gap: 4px; }
.onboarding-failed-copy strong {
  color: #7f1d1d;
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.onboarding-failed-copy span { color: #b91c1c; font-size: 12px; }
.onboarding-failed-actions { display: flex; justify-content: flex-end; gap: 8px; }

.onboarding-done {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px;
  border: 1px solid #bbf7d0;
  border-radius: 10px;
  background: #f0fdf4;
  margin-bottom: 14px;
}
.onboarding-done-icon { color: #16a34a; font-size: 22px; }
.onboarding-done-copy { flex: 1; min-width: 0; }
.onboarding-done-copy strong { color: #14532d; font-size: 13px; }
.onboarding-done-copy p { margin: 2px 0 0; color: #166534; font-size: 12px; line-height: 18px; }

.onboarding-running-note { margin: 0; color: #64748b; font-size: 12px; }

.onboarding-footer {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid #f1f5f9;
}
.onboarding-footer-note {
  flex: 1;
  color: #94a3b8;
  font-size: 11px;
  text-align: right;
}
</style>

<style>
/* 画廊式左右切换：箭头定位到白色弹框外两侧，留出与弹框之间的间隙 */
.workbench-file-onboarding-modal .ant-modal { position: relative; }
.workbench-file-onboarding-modal .onboarding-gallery-nav--prev { left: -60px; }
.workbench-file-onboarding-modal .onboarding-gallery-nav--next { right: -60px; }
</style>
