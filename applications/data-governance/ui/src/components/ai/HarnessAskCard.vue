<!-- eslint-disable vue/component-tags-order -->
<template>
  <section
    class="harness-ask-card"
    :class="{ 'is-active': isInteractive, 'is-busy': busy }"
    :data-ask-id="requestId"
    :aria-label="requestTitle"
  >
    <header class="ask-header">
      <div class="ask-heading">
        <span class="ask-title">{{ title }}</span>
        <span class="ask-status" :class="`status-${askStatus}`">
          {{ statusLabel }}
        </span>
        <time v-if="timestamp" class="ask-time">{{ timestamp }}</time>
      </div>
      <button
        v-if="isInteractive"
        class="ask-cancel"
        type="button"
        :disabled="busy || submitted || !isInteractive"
        @click="cancel"
      > {{ $t('取消本次提问') }} </button>
    </header>

    <!-- 用户 2026-09-30：进度条改为**可点击的步骤条** —— 提交前可以随时点回任意一题修改答案
         （对齐 deepseek-harness：答案按题保存，回退即看到原来的选择/文字，未提交不锁定）。 -->
    <div
      v-if="!isResolved && questions.length > 1"
      class="ask-progress"
      role="tablist"
      :aria-label="$t('问题进度')"
    >
      <button
        v-for="(q, i) in questions"
        :key="`step-${i}`"
        type="button"
        class="ask-step"
        :class="{ 'is-current': i === currentIndex, 'is-answered': isQuestionAnswered(i) }"
        role="tab"
        :aria-selected="i === currentIndex"
        :title="isQuestionAnswered(i) ? $t('已作答，点击可修改') : $t('点击跳到这一题')"
        :disabled="busy || submitted"
        @click="goToQuestion(i)"
      >
        <span class="ask-step-index">{{ i + 1 }}</span>
      </button>
      <span class="ask-progress-text">{{ $t('问题 \u007b0\u007d / \u007b1\u007d', [currentIndex + 1, questions.length]) }}</span>
    </div>

    <div v-if="!isResolved" class="ask-body">
      <div v-if="currentQuestion.header" class="ask-question-header">
        {{ currentQuestion.header }}
        <span
          v-if="currentQuestion.options.length"
          class="ask-choice-tag"
          :class="currentQuestion.multi_select ? 'is-multi' : 'is-single'"
        >
          {{ currentQuestion.multi_select ? $t('可多选') : $t('单选') }}
        </span>
      </div>
      <div class="ask-question markdown-body" v-html="markdown(currentQuestion.question)" />
      <div v-if="currentQuestion.detail" class="ask-detail markdown-body" v-html="markdown(currentQuestion.detail)" />

      <div
        v-if="currentQuestion.options.length"
        class="ask-options"
        :role="currentQuestion.multi_select ? 'group' : 'radiogroup'"
        :aria-label="$t('问题选项')"
      >
        <button
          v-for="option in currentQuestion.options"
          :key="option.value"
          class="ask-option"
          :class="{ selected: selectedValues.includes(option.value) }"
          type="button"
          :role="currentQuestion.multi_select ? 'checkbox' : 'radio'"
          :aria-checked="selectedValues.includes(option.value)"
          :disabled="busy || submitted || !isInteractive"
          @click="toggleOption(option.value)"
        >
          <!-- 用户 2026-09-30：选中标记改为**正式图标**（Ant Design 的 CheckOutlined），
               不再用文字「✓」充当图标。 -->
          <span class="ask-option-indicator" :class="{ 'is-radio': !currentQuestion.multi_select }" aria-hidden="true"><CheckOutlined v-if="selectedValues.includes(option.value)" /></span>
          <span class="ask-option-copy">
            <span class="ask-option-label">
              {{ option.label }}
              <span v-if="option.recommended" class="ask-option-recommended">{{ $t('推荐') }}</span>
            </span>
            <span v-if="option.description" class="ask-option-description">{{ option.description }}</span>
          </span>
        </button>
      </div>

      <div v-if="acceptFiles" class="ask-file-upload">
        <input
          ref="fileInputRef"
          class="ask-file-input"
          type="file"
          multiple
          :aria-label="$t('上传文件回答')"
          @change="onFilesSelected"
        >
        <button
          class="ask-file-pick"
          type="button"
          :disabled="busy || submitted || !isInteractive"
          @click="pickFiles"
        >
          <PaperClipOutlined /> {{ $t('选择文件') }} </button>
        <span class="ask-file-hint">{{ $t('可上传数据文件或文档，也可在下方补充文字说明') }}</span>
        <ul v-if="selectedFiles.length" class="ask-file-list">
          <li v-for="(file, index) in selectedFiles" :key="`${file.name}-${file.size}-${index}`" class="ask-file-item">
            <span class="ask-file-name">{{ file.name }}</span>
            <button
              class="ask-file-remove"
              type="button"
              :disabled="busy || submitted || !isInteractive"
              :aria-label="$t('移除 \u007b0\u007d', [file.name])"
              @click="removeFile(index)"
            > {{ $t('移除') }} </button>
          </li>
        </ul>
      </div>

      <input
        v-if="currentQuestion.is_secret"
        :value="currentDraft"
        class="ask-input ask-secret-input"
        :aria-label="$t('填写敏感回答')"
        type="password"
        :placeholder="$t('填写敏感回答...')"
        :disabled="busy || submitted || !isInteractive"
        @input="updateDraft"
        @keydown="handleKeydown"
      >
      <textarea
        v-else-if="currentQuestion.input_kind !== 'number'"
        :value="currentDraft"
        class="ask-input"
        :class="{ secret: currentQuestion.is_secret }"
        :aria-label="$t('填写自定义回答')"
        :placeholder="placeholder"
        :disabled="busy || submitted || !isInteractive"
        rows="3"
        @input="updateDraft"
        @keydown="handleKeydown"
      />
      <input
        v-else
        :value="currentDraft"
        class="ask-input ask-number-input"
        :aria-label="$t('填写数值回答')"
        type="number"
        :placeholder="placeholder"
        :disabled="busy || submitted || !isInteractive"
        @input="updateDraft"
        @keydown="handleKeydown"
      >

      <div v-if="displayError" class="ask-error" role="alert">{{ displayError }}</div>
      <footer class="ask-footer">
        <span class="ask-hint">{{ currentQuestion.options.length ? $t('选项和文字说明可以同时提交') : $t('请填写文字说明后继续') }}</span>
        <div class="ask-actions">
              <!-- 用户 2026-09-30：提交前可随时回退修改上一题（对齐 deepseek-harness）。 -->
              <button
                class="ask-prev"
                type="button"
                :disabled="busy || submitted || !isInteractive || currentIndex === 0"
                @click="prevQuestion"
              >
                {{ $t('上一题') }}
              </button>
          <button
            class="ask-skip"
            type="button"
            :disabled="busy || submitted || !isInteractive"
            @click="skipQuestion"
          > {{ $t('跳过') }} </button>
          <button
            class="ask-submit"
            type="button"
            :disabled="busy || submitted || !isInteractive || !canContinue"
            @click="continueQuestion"
          >
            {{ submitted ? $t('已提交') : busy ? $t('处理中') : currentIndex < questions.length - 1 ? $t('下一题') : $t('提交并继续') }}
          </button>
        </div>
      </footer>
    </div>

    <div v-else class="ask-resolved">
      <ul v-if="resolvedRows.length" class="ask-resolved-qa">
        <li
          v-for="row in resolvedRows"
          :key="row.id"
          class="ask-resolved-qa-row"
        >
          <span class="ask-resolved-qa-question">{{ row.label }}</span>
          <span
            class="ask-resolved-qa-answer"
            :class="{ 'is-skipped': row.skipped }"
          >{{ row.value || $t('（未填写）') }}</span>
        </li>
      </ul>
      <span v-else class="ask-resolved-qa-answer">{{ resolvedAnswerContent || $t('回答已确认，任务已继续。') }}</span>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { CheckOutlined, PaperClipOutlined } from '@ant-design/icons-vue'
import { normalizeAskStatus } from '@/utils/runtimeEvents.js'
import { resolveAskAnswerRows } from '@/utils/askAnswer.js'
import { buildAskAnswers } from '@/utils/askSubmission.js'
import { t } from '@/i18n'

const props = defineProps({
  active: { default: false, type: Boolean },
  busy: { default: false, type: Boolean },
  item: { required: true, type: Object },
  renderMarkdown: {
    default: value => String(value || '').replace(/[&<>]/g, character => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
    })[character] || character),
    type: Function,
  },
  formatTimestamp: {
    default: value => String(value || '').trim(),
    type: Function,
  },
  submitError: { default: '', type: String },
})

const emit = defineEmits(['cancel', 'submit'])
const currentIndex = ref(0)
const drafts = ref({})
const selections = ref({})
const skipped = ref({})

/* 用户 2026-09-30：ASK 支持**提交前随时回退修改** —— 三件事：
   ①isQuestionAnswered(i)：这一题是否已作答（选项或文字或已跳过）；
   ②goToQuestion(i) / prevQuestion()：跳到任意一题（进度条可点，另有「上一题」按钮）；
   ③答案本来就按题存在 drafts/selections/skipped 里，回退即恢复原答案，未提交前不锁定。 */
function questionAt(i) { return questions.value[i] || null }
function isQuestionAnswered(i) {
  const q = questionAt(i)
  if (!q) return false
  // 键必须是**问题 id**（与提交/校验同一套键）：历史实现用数组下标读，进度点会显示错。
  if (skipped.value[q.id]) return true
  if ((selections.value[q.id] || []).length) return true
  if ((filesByQuestion.value[q.id] || []).length) return true
  return Boolean(String(drafts.value[q.id] || '').trim())
}
function goToQuestion(i) {
  const total = questions.value.length
  if (!total || submitted.value || props.busy) return
  currentIndex.value = Math.max(0, Math.min(Number(i) || 0, total - 1))
}
function prevQuestion() { goToQuestion(currentIndex.value - 1) }
const submitted = ref(false)
const error = ref('')
const filesByQuestion = ref({})
const fileInputRef = ref(null)

const raw = computed(() => ({
  ...(props.item && typeof props.item === 'object' ? props.item : {}),
  ...(props.item?.raw && typeof props.item.raw === 'object' ? props.item.raw : {}),
}))
// The projected event id remains stable when the server later enriches the
// same ask with an ask_request_id or interrupt_id. Do not reset a local
// submitted state just because one alias became available during replay.
const requestId = computed(() => String(
  props.item?.id
  || raw.value.ask_request_id
  || raw.value.request_id
  || raw.value.interrupt_id
  || 'user-input',
))
const askStatus = computed(() => normalizeAskStatus(raw.value.ask_status || 'pending') || 'pending')
const isResolved = computed(() => ['resolved', 'cancelled', 'superseded', 'timed_out'].includes(askStatus.value))
const isInteractive = computed(() => Boolean(props.active && !isResolved.value))
const submitError = computed(() => String(props.submitError || '').trim())
const displayError = computed(() => submitError.value || error.value)
const statusLabel = computed(() => {
  if (askStatus.value === 'resolved') return t('已回复')
  if (askStatus.value === 'cancelled') return t('已取消')
  if (askStatus.value === 'superseded') return t('已失效')
  if (askStatus.value === 'timed_out') return t('已超时')
  if (submitted.value) return t('已提交')
  if (askStatus.value === 'submitting') return t('提交中')
  if (props.busy) return t('处理中')
  return t('待回复')
})
const resolvedAnswerContent = computed(() => String(raw.value.answer_content || '').trim())
const resolvedRows = computed(() => resolveAskAnswerRows({
  answer: raw.value.answer,
  questions: raw.value.questions,
}))
const title = computed(() => {
  const raw_title = String(props.item?.title || raw.value.header || '').trim()
  // 投影时的标题是按当时状态写死的「等待用户输入/回复」；用户已经回复后还挂着这句话
  // 就是"已回复还显示等待用户回复"（用户 2026-09-28）。已解决态统一收敛成中性标题。
  if (isResolved.value && (!raw_title || /等待用户(输入|回复)/.test(raw_title))) return t('AI 提问')
  return raw_title || t('等待用户输入')
})
const timestamp = computed(() => props.formatTimestamp(
  props.item?.timestamp || raw.value.timestamp || '',
))
const questionList = computed(() => {
  const source = Array.isArray(raw.value.questions) && raw.value.questions.length
    ? raw.value.questions
    : [{
        id: raw.value.param_name || 'user_input',
        header: raw.value.header || '',
        question: raw.value.question || raw.value.summary || t('需要你的输入'),
        detail: raw.value.context || '',
        input_kind: raw.value.param_type || 'text',
        multi_select: String(raw.value.param_type || '').includes('multiple'),
        required: true,
        is_secret: false,
        options: raw.value.options || [],
      }]
  return source.map((question, index) => {
    const inputKind = String(question?.input_kind || question?.param_type || 'text').toLowerCase()
    const options = Array.isArray(question?.options) ? question.options.map(option => ({
      description: String(option?.description || '').trim(),
      label: String(option?.label ?? option?.value ?? option ?? '').trim(),
      value: String(option?.value ?? option?.label ?? option ?? '').trim(),
      recommended: option?.recommended === true,
    })).filter(option => option.value) : []
    return {
      detail: String(question?.detail || question?.context || '').trim(),
      header: String(question?.header || '').trim(),
      id: String(question?.id || `question_${index + 1}`),
      input_kind: inputKind,
      is_secret: question?.is_secret === true,
      multi_select: question?.multi_select === true || inputKind.includes('multiple'),
      accept_files: question?.accept_files === true || inputKind === 'file',
      options,
      question: String(question?.question || question?.prompt || '').trim(),
      required: question?.required !== false,
    }
  }).filter(question => question.question)
})
const questions = computed(() => questionList.value.length ? questionList.value : [{
  id: 'user_input', header: '', question: t('需要你的输入'), detail: '', input_kind: 'text', is_secret: false, multi_select: false, options: [], required: true,
}])
const currentQuestion = computed(() => questions.value[Math.min(currentIndex.value, questions.value.length - 1)])
const selectedValues = computed(() => selections.value[currentQuestion.value.id] || [])
const currentDraft = computed(() => drafts.value[currentQuestion.value.id] || '')
const acceptFiles = computed(() => currentQuestion.value.accept_files === true)
const selectedFiles = computed(() => filesByQuestion.value[currentQuestion.value.id] || [])
const canContinue = computed(() => Boolean(currentDraft.value.trim() || selectedValues.value.length || skipped.value[currentQuestion.value.id] || selectedFiles.value.length))
const placeholder = computed(() => {
  if (currentQuestion.value.input_kind === 'number') return t('输入数值...')
  if (currentQuestion.value.options.length) return t('可补充文字说明，Shift+Enter 换行...')
  return t('填写你的回答，Shift+Enter 换行...')
})
const requestTitle = computed(() => `${title.value}：${currentQuestion.value.question}`)

function markdown(value) {
  return props.renderMarkdown?.(value) || ''
}

function resetDraft() {
  currentIndex.value = 0
  drafts.value = {}
  selections.value = {}
  skipped.value = {}
  filesByQuestion.value = {}
  submitted.value = false
  error.value = ''
}

watch(requestId, resetDraft, { immediate: true })
watch(askStatus, status => {
  if (['resolved', 'cancelled', 'superseded', 'timed_out'].includes(status)) {
    submitted.value = false
    error.value = ''
  }
})
watch(() => props.active, active => {
  if (active) error.value = ''
})
watch(submitError, value => {
  if (!value) return
  submitted.value = false
  error.value = ''
})

function updateDraft(event) {
  const value = event.target.value
  drafts.value = { ...drafts.value, [currentQuestion.value.id]: value }
  skipped.value = { ...skipped.value, [currentQuestion.value.id]: false }
  error.value = ''
}

function toggleOption(value) {
  const current = selectedValues.value
  const next = currentQuestion.value.multi_select
    ? (current.includes(value) ? current.filter(item => item !== value) : [...current, value])
    : [value]
  selections.value = { ...selections.value, [currentQuestion.value.id]: next }
  skipped.value = { ...skipped.value, [currentQuestion.value.id]: false }
  error.value = ''
}

function pickFiles() {
  fileInputRef.value?.click()
}

function onFilesSelected(event) {
  const files = Array.from(event?.target?.files || [])
  if (!files.length) return
  const existing = filesByQuestion.value[currentQuestion.value.id] || []
  filesByQuestion.value = { ...filesByQuestion.value, [currentQuestion.value.id]: [...existing, ...files] }
  skipped.value = { ...skipped.value, [currentQuestion.value.id]: false }
  error.value = ''
  if (event?.target) event.target.value = ''
}

function removeFile(index) {
  const current = filesByQuestion.value[currentQuestion.value.id] || []
  filesByQuestion.value = {
    ...filesByQuestion.value,
    [currentQuestion.value.id]: current.filter((_, itemIndex) => itemIndex !== index),
  }
}

function handleKeydown(event) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  continueQuestion()
}

function skipQuestion() {
  skipped.value = { ...skipped.value, [currentQuestion.value.id]: true }
  drafts.value = { ...drafts.value, [currentQuestion.value.id]: '' }
  selections.value = { ...selections.value, [currentQuestion.value.id]: [] }
  error.value = ''
  if (currentIndex.value < questions.value.length - 1) {
    currentIndex.value += 1
    return
  }
  // 最后一题点「跳过」＝同意放弃本轮剩余问题：**仍未作答的题一并按跳过提交**，
  // 否则后端会因 answers 缺项整批拒绝（见 utils/askSubmission.js 的 2026-10-12 真机说明）。
  submitAnswers({ declineUnanswered: true })
}

function continueQuestion() {
  if (!canContinue.value) {
    error.value = t('请填写回答、选择选项，或跳过本题。')
    return
  }
  advanceOrSubmit()
}

function advanceOrSubmit() {
  if (currentIndex.value < questions.value.length - 1) {
    currentIndex.value += 1
    error.value = ''
    return
  }
  // 「提交并继续」不替用户默认放弃未作答的题：跳回第一道未作答的题并要求明确作答或跳过。
  submitAnswers({ declineUnanswered: false })
}

function submitAnswers({ declineUnanswered = false } = {}) {
  const { answers, unansweredIds } = buildAskAnswers({
    questions: questions.value,
    drafts: drafts.value,
    selections: selections.value,
    skipped: skipped.value,
    filesByQuestion: filesByQuestion.value,
    declineUnanswered,
  })
  if (!declineUnanswered && unansweredIds.length) {
    const targetIndex = questions.value.findIndex(question => question.id === unansweredIds[0])
    if (targetIndex >= 0) currentIndex.value = targetIndex
    error.value = t('第 {0} 题还没有作答：请作答，或点「跳过」。', [targetIndex + 1])
    return
  }
  submitted.value = true
  error.value = ''
  emit('submit', {
    answers,
    files: Object.values(filesByQuestion.value).flat(),
  })
}

function cancel() {
  if (!props.busy && !submitted.value) emit('cancel')
}
</script>

<style scoped>
.harness-ask-card { display: grid; gap: 8px; min-width: 0; margin: 4px 0; padding: 10px 12px; border: 1px solid #e9eef5; border-radius: 14px; background: #fbfcfe; color: #1f2937; }
.harness-ask-card.is-active { border-color: #dfe4ff; background: #fafbff; }
.harness-ask-card.is-busy { opacity: .82; }
.ask-header, .ask-heading, .ask-footer, .ask-actions { display: flex; align-items: center; min-width: 0; }
.ask-header { justify-content: space-between; gap: 8px; }
.ask-heading { flex-wrap: wrap; gap: 6px; }
.ask-title, .ask-question-header { color: #1e293b; font-weight: 600; font-size: 13px; }
.ask-question-header { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.ask-choice-tag { flex-shrink: 0; padding: 1px 7px; border-radius: 999px; font-size: 11px; line-height: 17px; font-weight: 500; white-space: nowrap; }
.ask-choice-tag.is-single { color: #4f46e5; background: #eef2ff; border: 1px solid #e3e8ff; }
.ask-choice-tag.is-multi { color: #4f46e5; background: #f2f0ff; border: 1px solid #e6e2ff; }
.ask-status, .ask-cancel, .ask-skip { min-height: 26px; padding: 3px 8px; border: 1px solid transparent; border-radius: 6px; font: inherit; font-size: 12px; white-space: nowrap; }
/* 状态色（用户 2026-09-28）：需要用户动作＝靛蓝（平台强调色）；已完成＝中性灰（安静下来）；
   取消/失效＝更浅的灰。原来"已回复"用绿色、待回复用蓝色，都不在平台配色里。 */
.status-pending { color: #4f46e5; background: #eef2ff; }
.status-submitting { color: #b45309; background: #fffbeb; }
.status-resolved { color: #64748b; background: #f1f5f9; }
.status-cancelled, .status-superseded, .status-timed_out { color: #94a3b8; background: #f8fafc; }
.ask-cancel, .ask-skip { border-color: #cbd5e1; background: #fff; color: #64748b; cursor: pointer; }
.ask-cancel:hover:not(:disabled), .ask-skip:hover:not(:disabled) { border-color: #94a3b8; color: #334155; }
.ask-time, .ask-hint, .ask-detail, .ask-option-description, .ask-progress { color: #94a3b8; font-size: 11.5px; }
.ask-progress { padding: 4px 0; border-top: 1px solid rgba(226, 232, 240, .7); }
.ask-body { display: grid; gap: 8px; min-width: 0; }
.ask-question { color: #1f2937; line-height: 1.55; overflow-wrap: anywhere; }
.ask-detail { line-height: 1.5; overflow-wrap: anywhere; }
.ask-options { display: grid; gap: 6px; }
.ask-option { min-width: 0; display: grid; grid-template-columns: 20px minmax(0, 1fr); gap: 8px; align-items: start; padding: 8px 10px; border: 1px solid #e9eef5; border-radius: 10px; background: #fff; color: #334155; cursor: pointer; text-align: left; font-size: 13px; transition: border-color .16s ease, background-color .16s ease; }
.ask-option:hover:not(:disabled) { border-color: #dfe4ff; background: #fafbff; }
.ask-option.selected { border-color: #c7d2fe; background: #eef2ff; color: #3730a3; }
.ask-option-indicator { display: grid; place-items: center; width: 18px; height: 18px; border: 1px solid #cbd5e1; border-radius: 5px; font-size: 11px; color: #fff; }
.ask-option-indicator.is-radio { border-radius: 50%; }
.ask-option.selected .ask-option-indicator { background: #4f46e5; border-color: #4f46e5; }
.ask-option-copy { display: grid; gap: 2px; min-width: 0; }
.ask-option-label, .ask-option-description { overflow-wrap: anywhere; }
.ask-option-label { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.ask-option-recommended {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
  line-height: 16px;
  color: #4f46e5;
  background: #eef2ff;
  border: 1px solid #e3e8ff;
}
.ask-input { width: 100%; min-height: 72px; resize: vertical; padding: 8px 10px; border: 1px solid #e9eef5; border-radius: 10px; background: #fff; color: #1f2937; font: inherit; font-size: 13px; line-height: 1.55; outline: none; transition: border-color .16s ease; }
.ask-input.ask-number-input, .ask-input.ask-secret-input { min-height: 36px; }
.ask-input:focus { border-color: #c7d2fe; box-shadow: none; }
.ask-file-upload { display: grid; gap: 6px; }
.ask-file-input { display: none; }
.ask-file-pick { justify-self: start; display: inline-flex; align-items: center; gap: 6px; min-height: 28px; padding: 3px 11px; border: 1px solid #e9eef5; border-radius: 999px; background: #fff; color: #4f46e5; cursor: pointer; font: inherit; font-size: 12px; }
.ask-file-pick:hover:not(:disabled) { border-color: #c7d2fe; background: #fafbff; }
.ask-file-hint { color: #94a3b8; font-size: 11.5px; }
.ask-file-list { display: grid; gap: 5px; margin: 0; padding: 0; list-style: none; }
.ask-file-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 8px; border: 1px solid #e2e8f0; border-radius: 6px; background: #fff; }
.ask-file-name { min-width: 0; overflow: hidden; color: #1f2937; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.ask-file-remove { flex-shrink: 0; padding: 1px 8px; border: 1px solid transparent; border-radius: 5px; background: transparent; color: #64748b; cursor: pointer; font: inherit; font-size: 12px; }
.ask-file-remove:hover:not(:disabled) { border-color: #cbd5e1; color: #b42318; }
.ask-error { color: #b42318; font-size: 12px; }
.ask-footer { justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.ask-actions { gap: 6px; }
.ask-submit { min-height: 28px; padding: 3px 14px; border: 1px solid #4f46e5; border-radius: 999px; background: #4f46e5; color: #fff; cursor: pointer; font: inherit; font-size: 12px; white-space: nowrap; }
.ask-submit:hover:not(:disabled) { background: #4338ca; border-color: #4338ca; }
.ask-submit:disabled, .ask-cancel:disabled, .ask-skip:disabled, .ask-option:disabled, .ask-input:disabled { cursor: default; opacity: .52; }
/* 已回复态（用户 2026-09-28 极简化）：只留「问题 → 回答」两行，去掉每行的白盒描边与
   "已回复"小徽章（同一处状态就够了，重复徽章既不极简也让配色变花）。 */
.ask-resolved { display: grid; gap: 6px; }
.ask-resolved-qa { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }
.ask-resolved-qa-row { display: grid; gap: 1px; min-width: 0; }
.ask-resolved-qa-question { color: #94a3b8; font-size: 11.5px; overflow-wrap: anywhere; }
.ask-resolved-qa-answer { color: #334155; font-size: 13px; line-height: 1.55; overflow-wrap: anywhere; white-space: pre-wrap; }
.ask-resolved-qa-answer.is-skipped { color: #94a3b8; font-weight: 500; }
@media (max-width: 520px) { .ask-footer { align-items: flex-start; flex-direction: column; } .ask-actions { width: 100%; justify-content: flex-end; } }
</style>

<style scoped>
/* 用户 2026-09-30：ASK 进度条改为可点击步骤条（提交前可回退改答案）。 */
.ask-progress {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.ask-step {
  width: 22px;
  height: 22px;
  padding: 0;
  border: 1px solid #e2e8f0;
  border-radius: 50%;
  background: #fff;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background .15s, border-color .15s, color .15s;
}
.ask-step:hover:not(:disabled) { border-color: #c7d2fe; color: #4f46e5; }
.ask-step.is-answered { border-color: #c7d2fe; color: #4f46e5; background: #eef2ff; }
.ask-step.is-current { border-color: #4f46e5; background: #4f46e5; color: #fff; }
.ask-step:disabled { cursor: not-allowed; opacity: .6; }
.ask-progress-text { font-size: 12px; color: #94a3b8; margin-left: 2px; }
/* 「上一题」按钮：低调幽灵样式，不抢「提交并继续」的主按钮位置 */
.ask-prev {
  height: 30px;
  padding: 0 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  color: #475569;
  font-size: 13px;
  cursor: pointer;
}
.ask-prev:hover:not(:disabled) { border-color: #c7d2fe; color: #4f46e5; }
.ask-prev:disabled { cursor: not-allowed; opacity: .5; }
</style>
