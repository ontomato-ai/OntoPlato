<template>
  <section
    class="api-credential-card"
    :class="{ 'is-active': active, 'is-busy': busy || submitting }"
    :aria-label="title"
  >
    <header class="credential-header">
      <div>
        <strong>{{ title }}</strong>
        <span>{{ statusLabel }}</span>
      </div>
      <span class="credential-badge">{{ $t('安全输入') }}</span>
    </header>

    <div v-if="isResolved" class="credential-resolved">
      {{ resolvedLabel }}
    </div>
    <form v-else class="credential-form" @submit.prevent="submit">
      <label v-for="field in fields" :key="field.id" class="credential-field">
        <span>{{ field.label || field.id }}<em v-if="field.required">{{ $t('必填') }}</em></span>
        <input
          v-model="values[field.id]"
          type="password"
          autocomplete="new-password"
          :name="`api-credential-${field.id}`"
          :disabled="!active || busy || submitting || submitted"
          :placeholder="$t('填写\u007b0\u007d', [field.label || field.id])"
        >
      </label>

      <div v-if="displayError" class="credential-error" role="alert">{{ displayError }}</div>
      <footer class="credential-footer">
        <span>{{ $t('提交后 AI 只接收安全引用，不会看到凭据内容。') }}</span>
        <div class="credential-actions">
          <button
            type="button"
            class="credential-cancel"
            :disabled="busy || submitting || submitted || !active"
            @click="$emit('cancel')"
          > {{ $t('取消') }} </button>
          <button
            type="submit"
            class="credential-submit"
            :disabled="busy || submitting || submitted || !active || !canSubmit"
          >
            {{ submitted ? $t('已提交') : submitting ? $t('保存中') : $t('保存并继续') }}
          </button>
        </div>
      </footer>
    </form>
  </section>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { normalizeAskStatus } from '@/utils/runtimeEvents.js'
import { t } from '@/i18n'

const props = defineProps({
  active: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
  item: { type: Object, required: true },
  projectId: { type: [Number, String], default: null },
  submitError: { type: String, default: '' },
})

const emit = defineEmits(['cancel', 'submit'])
const values = reactive({})
const submitting = ref(false)
const submitted = ref(false)
const error = ref('')

const raw = computed(() => ({
  ...(props.item && typeof props.item === 'object' ? props.item : {}),
  ...(props.item?.raw && typeof props.item.raw === 'object' ? props.item.raw : {}),
}))
const title = computed(() => {
  const resolvedTitle = String(props.item?.title || '').trim()
  // 投影时的标题按当时状态写死成「等待用户输入/回复」，用户已经提交凭据后还挂着这句话
  // 就是"已回复还显示等待"（用户 2026-09-28，与 ASK 卡同口径修正）。
  if (isResolved.value && (!resolvedTitle || /等待用户(输入|回复)/.test(resolvedTitle))) return t('API 认证')
  return resolvedTitle || t('需要 API 认证信息')
})
const askStatus = computed(() => normalizeAskStatus(raw.value.ask_status || 'pending') || 'pending')
const isResolved = computed(() => ['resolved', 'cancelled', 'superseded', 'timed_out'].includes(askStatus.value))
const externalError = computed(() => String(props.submitError || '').trim())
const displayError = computed(() => externalError.value || error.value)
const statusLabel = computed(() => {
  if (askStatus.value === 'resolved') return t('已提交')
  if (askStatus.value === 'cancelled') return t('本次凭据询问已取消')
  if (askStatus.value === 'superseded') return t('本次凭据询问已失效')
  if (askStatus.value === 'timed_out') return t('本次凭据询问已超时')
  if (submitted.value) return t('已提交')
  return props.active ? t('凭据只会加密保存到当前项目') : t('等待继续')
})
const resolvedLabel = computed(() => (
  askStatus.value === 'resolved'
    ? t('凭据已安全保存，Harness 已恢复原任务。')
    : statusLabel.value
))
const fields = computed(() => {
  const source = Array.isArray(raw.value.fields)
    ? raw.value.fields
    : Array.isArray(raw.value.credential_fields)
      ? raw.value.credential_fields
      : []
  return source
    .map(field => ({
      id: String(field?.id || field?.key || '').trim(),
      label: String(field?.label || field?.name || field?.id || field?.key || '').trim(),
      required: field?.required !== false,
    }))
    .filter(field => field.id)
})
const draftId = computed(() => String(raw.value.draft_id || raw.value.draftId || '').trim())
const canSubmit = computed(() => fields.value.every(field => !field.required || String(values[field.id] || '').trim()))

watch(askStatus, status => {
  if (['resolved', 'cancelled', 'superseded', 'timed_out'].includes(status)) {
    submitted.value = false
    error.value = ''
  }
})
watch(() => props.submitError, value => {
  if (!String(value || '').trim()) return
  submitted.value = false
  error.value = ''
})

async function submit() {
  if (!draftId.value || !props.projectId) {
    error.value = t('当前凭据请求缺少项目或草稿信息，请刷新后重试。')
    return
  }
  if (!canSubmit.value) {
    error.value = t('请完成所有必填认证信息。')
    return
  }
  submitting.value = true
  submitted.value = false
  error.value = ''
  try {
    const response = await api.dataAccess.saveApiSourceOnboardingCredentials(draftId.value, {
      project_id: Number(props.projectId),
      values: Object.fromEntries(fields.value.map(field => [field.id, String(values[field.id] || '')])),
    })
    const credentialRef = String(response?.data?.credential_ref || response?.credential_ref || '').trim()
    if (!credentialRef) throw new Error(t('凭据保存接口没有返回安全引用'))
    fields.value.forEach(field => { values[field.id] = '' })
    submitted.value = true
    emit('submit', { credential_ref: credentialRef })
  } catch (err) {
    error.value = t('凭据保存失败，请检查输入后重试。')
    message.error(error.value)
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.api-credential-card { display: grid; gap: 12px; margin: 6px 0; padding: 12px; border: 1px solid var(--color-accent-soft-hover, #e0e7ff); border-radius: 8px; background: #f8fbff; color: #1f2937; }
.api-credential-card.is-busy { opacity: .78; }
.credential-header, .credential-header > div, .credential-footer, .credential-actions { display: flex; align-items: center; min-width: 0; }
.credential-header, .credential-footer { justify-content: space-between; gap: 10px; }
.credential-header > div { align-items: flex-start; flex-direction: column; gap: 3px; }
.credential-header strong { color: #0f172a; font-weight: 650; }
.credential-header span, .credential-footer > span { color: #64748b; font-size: 12px; }
.credential-badge { padding: 3px 7px; border-radius: 5px; background: #e0edff; color: var(--color-accent-hover, #4338ca); font-size: 12px; white-space: nowrap; }
.credential-form { display: grid; gap: 10px; }
.credential-field { display: grid; gap: 5px; color: #334155; font-size: 13px; }
.credential-field span { display: flex; gap: 6px; align-items: center; }
.credential-field em { color: #b42318; font-size: 11px; font-style: normal; }
.credential-field input { width: 100%; min-height: 36px; padding: 7px 9px; border: 1px solid #bfdbfe; border-radius: 6px; background: #fff; color: #1f2937; font: inherit; outline: none; }
.credential-field input:focus { border-color: #4f46e5; box-shadow: 0 0 0 2px rgba(79, 70, 229, .12); }
.credential-error { color: #b42318; font-size: 12px; }
.credential-resolved { color: #64748b; font-size: 12px; line-height: 1.5; }
.credential-actions { gap: 7px; }
.credential-cancel, .credential-submit { min-height: 30px; padding: 4px 11px; border-radius: 6px; font: inherit; cursor: pointer; }
.credential-cancel { border: 1px solid #cbd5e1; background: #fff; color: #64748b; }
.credential-submit { border: 1px solid #4f46e5; background: #4f46e5; color: #fff; }
.credential-cancel:disabled, .credential-submit:disabled, .credential-field input:disabled { cursor: default; opacity: .52; }
@media (max-width: 520px) { .credential-footer { align-items: flex-start; flex-direction: column; } .credential-actions { width: 100%; justify-content: flex-end; } }
</style>


