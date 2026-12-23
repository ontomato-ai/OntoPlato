<template>
  <a-drawer
    :open="open"
    :title="editing ? $t('编辑定时任务') : $t('新建定时任务')"
    width="680"
    :closable="true"
    :mask-closable="!saving"
    root-class-name="scheduled-task-editor-drawer"
    @close="emit('close')"
  >
    <a-spin :spinning="loading">
      <a-form layout="vertical" class="scheduled-task-editor-form">
        <section class="editor-section">
          <header><span>1</span><div><strong>{{ $t('任务内容') }}</strong><p>{{ $t('每次运行读取当前项目的最新数据来源、本体、知识资产与映射结果。') }}</p></div></header>
          <div class="two-column-grid">
            <a-form-item :label="$t('任务名称')" required>
              <a-input v-model:value="form.name" :maxlength="200" :placeholder="$t('例如 夜间继续完善售后本体')" />
            </a-form-item>
            <a-form-item :label="$t('任务模板')" required>
              <a-select v-model:value="form.template_key" :options="templateOptions" @change="handleTemplateChange" />
            </a-form-item>
          </div>
          <a-form-item :label="$t('AI 指令')" required>
            <a-textarea
              v-model:value="form.instruction"
              :rows="4"
              :maxlength="20000"
              show-count
              :placeholder="$t('说明到点后需要 AI 完成的工作和完成标准')"
            />
          </a-form-item>
        </section>

        <section class="editor-section">
          <header><span>2</span><div><strong>{{ $t('执行时间') }}</strong><p>{{ $t('在指定窗口内按项目公平排队，超过窗口则记为已错过。') }}</p></div></header>
          <div class="schedule-mode-row">
            <a-segmented
              v-model:value="form.schedule.kind"
              :options="friendlyScheduleOptions"
              :disabled="advancedSchedule"
            />
            <a-checkbox v-model:checked="advancedSchedule">{{ $t('高级 Cron') }}</a-checkbox>
          </div>
          <a-form-item v-if="advancedSchedule" :label="$t('Cron 表达式')" required>
            <a-input v-model:value="form.schedule.cron_expression" :placeholder="$t('例如 0 23 * * 1-5')" />
          </a-form-item>
          <div v-else-if="form.schedule.kind === 'once'" class="three-column-grid">
            <a-form-item :label="$t('执行日期时间')" required>
              <a-date-picker v-model:value="onceRunAt" show-time format="YYYY-MM-DD HH:mm" class="full-width" />
            </a-form-item>
            <a-form-item :label="$t('时区')" required>
              <a-select v-model:value="form.schedule.timezone" :options="timezoneOptions" />
            </a-form-item>
            <a-form-item :label="$t('最晚开始')" required>
              <a-time-picker v-model:value="form.schedule.window_end" value-format="HH:mm" format="HH:mm" class="full-width" />
            </a-form-item>
          </div>
          <template v-else>
            <div class="three-column-grid">
              <a-form-item :label="$t('开始时间')" required>
                <a-time-picker v-model:value="form.schedule.local_time" value-format="HH:mm" format="HH:mm" class="full-width" />
              </a-form-item>
              <a-form-item :label="$t('最晚开始')" required>
                <a-time-picker v-model:value="form.schedule.window_end" value-format="HH:mm" format="HH:mm" class="full-width" />
              </a-form-item>
              <a-form-item :label="$t('时区')" required>
                <a-select v-model:value="form.schedule.timezone" :options="timezoneOptions" />
              </a-form-item>
            </div>
            <a-form-item v-if="form.schedule.kind === 'weekly'" :label="$t('星期')" required>
              <a-checkbox-group v-model:value="form.schedule.weekdays" :options="weekdayOptions" />
            </a-form-item>
            <a-form-item v-if="form.schedule.kind === 'monthly'" :label="$t('每月日期')" required>
              <a-input-number v-model:value="form.schedule.month_day" :min="1" :max="28" />
            </a-form-item>
          </template>
          <div v-if="advancedSchedule" class="two-column-grid">
            <a-form-item :label="$t('最晚开始')" required>
              <a-time-picker v-model:value="form.schedule.window_end" value-format="HH:mm" format="HH:mm" class="full-width" />
            </a-form-item>
            <a-form-item :label="$t('时区')" required>
              <a-select v-model:value="form.schedule.timezone" :options="timezoneOptions" />
            </a-form-item>
          </div>
          <div class="schedule-preview" :class="{ error: previewError }">
            <div class="schedule-preview-head">
              <span><CalendarOutlined />{{ $t('未来 5 次') }}</span>
              <a-button type="link" size="small" :loading="previewLoading" @click="loadPreview">{{ $t('刷新预览') }}</a-button>
            </div>
            <p v-if="previewError">{{ previewError }}</p>
            <ol v-else-if="previewOccurrences.length">
              <li v-for="item in previewOccurrences" :key="item.scheduled_for">
                <strong>{{ formatOccurrence(item.scheduled_for) }}</strong>
                <span>{{ $t('最晚 \u007b0\u007d 开始', [formatOccurrence(item.start_deadline_at)]) }}</span>
              </li>
            </ol>
            <a-empty v-else-if="!previewLoading" :image="simpleImage" :description="$t('当前配置没有未来执行时间')" />
          </div>
        </section>

        <section class="editor-section">
          <header><span>3</span><div><strong>{{ $t('运行设置') }}</strong><p>{{ $t('设置瞬时故障重试，以及创建后是否自动启用。') }}</p></div></header>
          <div class="run-settings-grid">
            <a-form-item :label="$t('瞬时故障重试')">
              <a-input-number v-model:value="form.max_retries" :min="0" :max="3" />
              <span class="field-suffix">{{ $t('次') }}</span>
            </a-form-item>
            <a-form-item v-if="!editing" :label="$t('创建后自动启用')">
              <div class="activation-setting">
                <a-switch v-model:checked="form.enabled" :aria-label="$t('创建后自动启用')" />
                <div>
                  <strong>{{ form.enabled ? $t('自动启用') : $t('仅保存') }}</strong>
                  <span>{{ form.enabled ? $t('创建后将从下一个执行时间开始自动运行。') : $t('只保存任务，不会自动执行；可稍后在任务中心启用。') }}</span>
                </div>
              </div>
            </a-form-item>
          </div>
        </section>

        <section class="editor-section authorization-section">
          <header><span>4</span><div><strong>{{ $t('无人值守预授权') }}</strong><p>{{ $t('高风险操作默认关闭，只允许本计划明确勾选的能力。') }}</p></div></header>
          <a-alert
            type="warning"
            show-icon
            :message="$t('授权只对本计划有效；每次执行仍会重新校验账号和当前项目权限。')"
          />
          <a-checkbox-group v-model:value="form.authorized_capabilities" class="capability-list">
            <a-checkbox v-for="item in capabilityOptions" :key="item.value" :value="item.value">
              <span class="capability-copy"><strong>{{ item.label }}</strong><small>{{ item.description }}</small></span>
            </a-checkbox>
          </a-checkbox-group>
        </section>
      </a-form>
    </a-spin>

    <template #footer>
      <div class="fixed-drawer-footer">
        <span>{{ previewSummary || $t('保存前会校验日程和执行权限') }}</span>
        <div>
          <a-button @click="emit('close')">{{ $t('取消') }}</a-button>
          <a-button type="primary" :loading="saving" :disabled="!canSave" @click="save">{{ editing ? $t('保存修改') : $t('创建任务') }}</a-button>
        </div>
      </div>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import dayjs from 'dayjs'
import { Empty, message } from 'ant-design-vue'
import { CalendarOutlined } from '@ant-design/icons-vue'
import { useUserStore } from '@/stores/user'
import { useScheduledTaskStore } from '@/stores/scheduled-task'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], required: true },
  plan: { type: Object, default: null },
  initialValue: { type: Object, default: () => ({}) },
})

const emit = defineEmits(['close', 'saved'])
const userStore = useUserStore()
const scheduledTaskStore = useScheduledTaskStore()
const loading = ref(false)
const saving = ref(false)
const previewLoading = ref(false)
const previewError = ref('')
const previewSummary = ref('')
const previewOccurrences = ref([])
const onceRunAt = ref(null)
const advancedSchedule = ref(false)
const friendlyKind = ref('daily')
const simpleImage = Empty.PRESENTED_IMAGE_SIMPLE
let previewTimer = null

const capabilityOptions = [
  { value: 'modify_existing_structure', label: t('修改现有本体结构'), description: t('新增、更新或删除对象、属性和关系。') },
  { value: 'delete_project_resources', label: t('删除项目资源'), description: t('删除项目内可治理资源。') },
  { value: 'confirm_ontology_version', label: t('确认并发布本体版本'), description: t('检查通过后确认候选版本并直接发布。') },
  { value: 'publish_ontology', label: t('发布本体'), description: t('将已确认版本发布为项目正式版本。') },
  { value: 'run_external_sync', label: t('执行外部同步'), description: t('向 M3、SmartQA 等目标系统写入数据。') },
]

const friendlyScheduleOptions = [
  { label: t('执行一次'), value: 'once' },
  { label: t('每天'), value: 'daily' },
  { label: t('工作日'), value: 'weekdays' },
  { label: t('每周'), value: 'weekly' },
  { label: t('每月'), value: 'monthly' },
]
const fallbackTemplateOptions = [
  { key: 'continue_ontology_modeling', label: t('继续本体建模') },
  { key: 'extract_knowledge', label: t('提取知识') },
  { key: 'assess_data_quality', label: t('数据质量评估') },
  { key: 'check_mapping_gaps', label: t('检查建模与映射缺口') },
  { key: 'generate_modeling_report', label: t('生成建模报告') },
  { key: 'custom_instruction', label: t('自定义 AI 指令') },
]
const weekdayOptions = [t('周一'), t('周二'), t('周三'), t('周四'), t('周五'), t('周六'), t('周日')].map((label, value) => ({ label, value }))
const timezoneOptions = [
  { label: t('Asia/Shanghai（北京时间）'), value: 'Asia/Shanghai' },
  { label: 'UTC', value: 'UTC' },
  { label: 'Asia/Hong_Kong', value: 'Asia/Hong_Kong' },
  { label: 'Asia/Tokyo', value: 'Asia/Tokyo' },
  { label: 'Europe/London', value: 'Europe/London' },
  { label: 'America/New_York', value: 'America/New_York' },
]

const form = reactive({
  name: '',
  description: '',
  template_key: 'continue_ontology_modeling',
  instruction: '',
  schedule: {
    kind: 'daily', timezone: 'Asia/Shanghai', local_time: '23:00', run_at: null,
    weekdays: [], month_day: 1, cron_expression: '', window_end: '06:00',
  },
  authorized_capabilities: [],
  max_retries: 1,
  priority: 0,
  enabled: true,
  version: 0,
  entry_context: {},
})

const editing = computed(() => Boolean(props.plan?.plan_id))
const templates = computed(() => scheduledTaskStore.stateFor(props.projectId).templates || [])
const templateOptions = computed(() => (templates.value.length ? templates.value : fallbackTemplateOptions).map(item => ({ label: item.label, value: item.key })))
const executionOwnerId = computed(() => Number(
  editing.value ? props.plan?.owner_user_id : userStore.userInfo?.id,
) || 0)
const canSave = computed(() => Boolean(
  Number(props.projectId) > 0
  && String(form.name || '').trim()
  && executionOwnerId.value > 0
  && String(form.instruction || '').trim()
  && validSchedule(),
))

function resetForm() {
  const source = props.plan || props.initialValue || {}
  const sourceSchedule = source.schedule || {}
  const scheduleKind = source.schedule_kind || sourceSchedule.kind || 'daily'
  Object.assign(form, {
    name: source.name || '',
    description: source.description || '',
    template_key: source.template_key || 'continue_ontology_modeling',
    instruction: source.instruction || '',
    authorized_capabilities: [...(source.authorized_capabilities || [])],
    max_retries: Number(source.max_retries ?? 1),
    priority: Number(source.priority || 0),
    enabled: source.enabled ?? (source.status ? source.status === 'enabled' : true),
    version: Number(source.version || 0),
    entry_context: { ...(source.entry_context || {}) },
  })
  Object.assign(form.schedule, {
    kind: scheduleKind,
    timezone: source.timezone || sourceSchedule.timezone || 'Asia/Shanghai',
    local_time: source.local_time || sourceSchedule.local_time || '23:00',
    run_at: source.run_at || sourceSchedule.run_at || null,
    weekdays: [...(source.weekdays || sourceSchedule.weekdays || [])],
    month_day: Number(source.month_day || sourceSchedule.month_day || 1),
    cron_expression: source.cron_expression || sourceSchedule.cron_expression || '',
    window_end: source.window_end_time || sourceSchedule.window_end || '06:00',
  })
  onceRunAt.value = form.schedule.run_at ? dayjs(form.schedule.run_at) : dayjs().add(1, 'day').hour(23).minute(0).second(0)
  advancedSchedule.value = scheduleKind === 'cron'
  friendlyKind.value = scheduleKind === 'cron' ? 'daily' : scheduleKind
}

function handleTemplateChange(key) {
  const template = templates.value.find(item => item.key === key)
  if (template?.default_instruction && !form.instruction.trim()) form.instruction = template.default_instruction
}

function validSchedule() {
  if (advancedSchedule.value) return Boolean(form.schedule.cron_expression.trim() && form.schedule.window_end)
  if (form.schedule.kind === 'once') return Boolean(onceRunAt.value && form.schedule.window_end)
  if (!form.schedule.local_time || !form.schedule.window_end) return false
  if (form.schedule.kind === 'weekly') return form.schedule.weekdays.length > 0
  return true
}

function schedulePayload() {
  const kind = advancedSchedule.value ? 'cron' : form.schedule.kind
  return {
    kind,
    timezone: form.schedule.timezone,
    local_time: form.schedule.local_time,
    run_at: kind === 'once' ? onceRunAt.value?.format('YYYY-MM-DDTHH:mm:ss') : null,
    weekdays: kind === 'weekdays' ? [0, 1, 2, 3, 4] : (kind === 'weekly' ? [...form.schedule.weekdays] : []),
    month_day: kind === 'monthly' ? Number(form.schedule.month_day) : null,
    cron_expression: kind === 'cron' ? form.schedule.cron_expression.trim() : null,
    window_end: form.schedule.window_end,
  }
}

async function loadPreview() {
  if (!props.open || !validSchedule()) return
  previewLoading.value = true
  previewError.value = ''
  try {
    const payload = await scheduledTaskStore.previewSchedule(props.projectId, schedulePayload(), { count: 5 })
    previewSummary.value = payload.summary || ''
    previewOccurrences.value = payload.occurrences || []
  } catch (error) {
    previewOccurrences.value = []
    previewError.value = error?.response?.data?.detail || error?.message || t('无法预览当前日程')
  } finally {
    previewLoading.value = false
  }
}

function formatOccurrence(value) {
  return formatAppDateTime(value, { year: 'numeric', hour12: false }) || '-'
}

async function initialize() {
  resetForm()
  loading.value = true
  try {
    scheduledTaskStore.activateProject(props.projectId)
    if (!userStore.userInfo?.id) await userStore.fetchCurrentUser()
    await scheduledTaskStore.fetchTemplates(props.projectId)
    handleTemplateChange(form.template_key)
    await loadPreview()
  } catch (error) {
    message.error(error?.message || t('加载定时任务配置失败'))
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!canSave.value) return
  saving.value = true
  try {
    const payload = {
      name: form.name.trim(),
      description: form.description.trim() || null,
      template_key: form.template_key,
      instruction: form.instruction.trim(),
      resource_refs: [],
      schedule: schedulePayload(),
      authorized_capabilities: [...form.authorized_capabilities],
      max_retries: Number(form.max_retries),
      priority: Number(form.priority || 0),
      entry_context: { ...form.entry_context },
      ...(editing.value
        ? { version: Number(form.version) }
        : { owner_user_id: executionOwnerId.value, enabled: Boolean(form.enabled) }),
    }
    const plan = await scheduledTaskStore.savePlan(props.projectId, payload, props.plan?.plan_id || '')
    message.success(editing.value ? t('定时任务已更新') : (form.enabled ? t('定时任务已创建并启用') : t('定时任务已保存，尚未启用')))
    emit('saved', plan)
    emit('close')
  } catch (error) {
    message.error(error?.message || t('保存定时任务失败'))
  } finally {
    saving.value = false
  }
}

watch(() => props.open, open => { if (open) void initialize() })
watch(advancedSchedule, enabled => {
  if (enabled) {
    friendlyKind.value = form.schedule.kind === 'cron' ? friendlyKind.value : form.schedule.kind
    form.schedule.kind = 'cron'
  } else {
    form.schedule.kind = friendlyKind.value || 'daily'
  }
})
watch(() => form.schedule.kind, kind => { if (kind !== 'cron') friendlyKind.value = kind })
watch(() => ({ ...form.schedule, weekdays: [...form.schedule.weekdays], once: onceRunAt.value?.valueOf() }), () => {
  if (!props.open) return
  if (previewTimer) globalThis.clearTimeout(previewTimer)
  previewTimer = globalThis.setTimeout(() => void loadPreview(), 350)
}, { deep: true })
onBeforeUnmount(() => { if (previewTimer) globalThis.clearTimeout(previewTimer) })
</script>

<style scoped>
.scheduled-task-editor-form { display: grid; gap: 18px; padding-bottom: 8px; }
.editor-section { display: grid; gap: 12px; padding-bottom: 18px; border-bottom: 1px solid #e8edf4; }
.editor-section:last-child { border-bottom: 0; }
.editor-section > header { display: flex; align-items: flex-start; gap: 10px; }
.editor-section > header > span { flex: 0 0 24px; width: 24px; height: 24px; border-radius: 6px; background: #eef2ff; color: #4f46e5; font-size: 12px; font-weight: 700; line-height: 24px; text-align: center; }
.editor-section > header div { min-width: 0; display: grid; gap: 2px; }
.editor-section > header strong { color: #172033; font-size: 14px; }
.editor-section > header p { margin: 0; color: #69758a; font-size: 12px; line-height: 18px; }
.two-column-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 12px; }
.three-column-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0 12px; }
.full-width { width: 100%; }
.schedule-mode-row { display: flex; align-items: center; justify-content: space-between; gap: 14px; }
.schedule-mode-row :deep(.ant-segmented) { min-width: 0; }
.run-settings-grid { display: grid; grid-template-columns: minmax(0, 180px) minmax(0, 1fr); gap: 0 12px; }
.schedule-preview { padding: 10px 12px; border: 1px solid #dbe4ee; border-radius: 7px; background: #f8fafc; }
.schedule-preview.error { border-color: #fecaca; background: #fff7f7; }
.schedule-preview-head { display: flex; align-items: center; justify-content: space-between; }
.schedule-preview-head span { display: flex; align-items: center; gap: 6px; color: #334155; font-size: 12px; font-weight: 700; }
.schedule-preview ol { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 16px; margin: 8px 0 0; padding-left: 22px; }
.schedule-preview li { padding-left: 2px; color: #64748b; font-size: 11px; }
.schedule-preview li strong, .schedule-preview li span { display: block; font-weight: 400; line-height: 17px; }
.schedule-preview li strong { color: #334155; }
.schedule-preview > p { margin: 8px 0 0; color: #b42318; font-size: 12px; }
.field-suffix { margin-left: 8px; color: #7a8599; font-size: 12px; }
.activation-setting { display: flex; align-items: flex-start; gap: 10px; padding: 9px 12px; border: 1px solid #dbe4ee; border-radius: 7px; background: #f8fafc; }
.activation-setting :deep(.ant-switch) { flex: 0 0 auto; margin-top: 2px; }
.activation-setting > div { min-width: 0; display: grid; gap: 2px; }
.activation-setting strong { color: #263248; font-size: 12px; }
.activation-setting span { color: #64748b; font-size: 11px; line-height: 17px; }
.capability-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 14px; }
.capability-list :deep(.ant-checkbox-wrapper) { align-items: flex-start; margin-inline-start: 0; }
.capability-copy { display: grid; gap: 2px; }
.capability-copy strong { color: #263248; font-size: 12px; }
.capability-copy small { color: #7a8599; font-size: 11px; line-height: 16px; }
.fixed-drawer-footer { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.fixed-drawer-footer > span { min-width: 0; overflow: hidden; color: #64748b; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.fixed-drawer-footer > div { flex: 0 0 auto; display: flex; gap: 8px; }
</style>
