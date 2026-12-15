<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { CheckCircleOutlined, CodeOutlined, HistoryOutlined, ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons-vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import { findPublishedFunctionVersion, isCapabilityAnchorReady } from '../domain/ontologyCapabilityDraft.js'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  objectKey: { type: String, required: true },
  function: { type: Object, default: () => ({}) },
  readOnly: { type: Boolean, default: false },
})

const emit = defineEmits(['changed', 'published', 'restored'])

const loading = ref(false)
const saving = ref(false)
const validating = ref(false)
const publishing = ref(false)
const restoring = ref(false)
const generating = ref(false)
const versions = ref([])
const selectedVersionId = ref(null)
const runtimeProfile = ref(null)
const validationReport = ref(null)
const job = ref(null)
const jobError = ref('')
const retryableGenerationJobId = ref('')
const editorMode = ref('source')
let pollTimer = null
let generationToken = 0
let functionScopeSequence = 0
let versionsRequestSequence = 0
let versionDetailSequence = 0

const draft = reactive(createDraft())

const functionKey = computed(() => String(props.function?.function_key || props.function?.key || '').trim())
const currentVersion = computed(() => versions.value.find(item => versionId(item) === String(selectedVersionId.value || '')) || null)
const publishedVersion = computed(() => findPublishedFunctionVersion(
  versions.value,
  props.function?.published_version_id,
))
const draftVersions = computed(() => versions.value.filter(item => ['draft', 'validated', 'invalid', 'failed'].includes(status(item))))
const statusText = computed(() => statusLabel(currentVersion.value?.status || 'draft'))
const canEdit = computed(() => !props.readOnly && Boolean(functionKey.value))
const capabilityAnchorReady = computed(() => isCapabilityAnchorReady(props.function))
const canPublishSelectedVersion = computed(() => Boolean(
  canEdit.value
  && selectedVersionId.value
  && currentVersion.value
  && status(currentVersion.value) !== 'published'
  && capabilityAnchorReady.value,
))
const jobStatus = computed(() => String(job.value?.status || '').toLowerCase())
const jobDone = computed(() => ['succeeded', 'success', 'completed', 'failed_validation', 'failed', 'error', 'cancelled'].includes(jobStatus.value))
const runtimePackages = computed(() => {
  const packages = runtimeProfile.value?.packages
  if (!packages || typeof packages !== 'object') return t('平台未声明预集成依赖')
  const entries = Object.entries(packages).map(([name, item]) => `${name}${item?.version ? `==${item.version}` : ''}`)
  return entries.length ? entries.join('、') : t('无额外预集成依赖')
})

function responseData(response) {
  const value = response?.data?.data ?? response?.data ?? response
  return value || {}
}

function functionRequestScope() {
  return {
    projectId: Number(props.projectId || 0),
    ontologyId: Number(props.ontologyId || 0),
    objectKey: String(props.objectKey || '').trim(),
    functionKey: functionKey.value,
    sequence: functionScopeSequence,
  }
}

function functionScopeKey(scope = functionRequestScope()) {
  return `${scope.projectId}:${scope.ontologyId}:${scope.objectKey}:${scope.functionKey}`
}

function isFunctionScopeCurrent(scope) {
  return scope?.sequence === functionScopeSequence
    && functionScopeKey(scope) === functionScopeKey()
}

function listData(response) {
  const value = responseData(response)
  if (Array.isArray(value)) return value
  return value?.items || value?.versions || value?.results || []
}

function capabilityPolicyForPurity(purity) {
  return String(purity || 'pure') === 'context_dependent'
    ? { ontology_context: ['entity_schema'], platform_context: ['runtime_profile'] }
    : { ontology_context: [], platform_context: [] }
}

function createDraft(row = {}) {
  return {
    source_code: String(row.source_code || row.code || 'def main(inputs, context):\n    return inputs\n'),
    dependency_spec_text: jsonText(row.dependency_spec, '[]'),
    capability_policy_text: jsonText(
      row.capability_policy,
      jsonText(capabilityPolicyForPurity(row.purity || props.function?.purity)),
    ),
    input_schema_text: jsonText(row.input_schema, '{}'),
    output_schema_text: jsonText(row.output_schema, '{}'),
    test_inputs_text: jsonText(row.test_inputs, '[]'),
    ontology_revision_id: row.ontology_revision_id || row.revision_id || '',
    runtime_key: row.runtime_key || row.runtime_profile?.runtime_key || '',
    language: row.language || 'python',
    change_summary: row.change_summary || '',
  }
}

function jsonText(value, fallback = '{}') {
  if (value === undefined || value === null || value === '') return fallback
  try { return JSON.stringify(value, null, 2) } catch { return fallback }
}

function versionId(row) {
  return String(row?.id || row?.version_id || row?.function_version_id || row?.uuid || '')
}

function status(row) {
  return String(typeof row === 'string' ? row : row?.status || '').toLowerCase()
}

function statusLabel(value) {
  return {
    draft: t('草稿'),
    validated: t('已校验'),
    published: t('已发布'),
    active: t('已发布'),
    released: t('已发布'),
    failed: t('校验失败'),
    invalid: t('校验失败'),
    deprecated: t('已废弃'),
  }[String(value || '').toLowerCase()] || t('未标记')
}

function statusColor(value) {
  return {
    draft: 'gold',
    validated: 'blue',
    published: 'green',
    active: 'green',
    released: 'green',
    failed: 'red',
    invalid: 'red',
    deprecated: 'default',
  }[String(value || '').toLowerCase()] || 'default'
}

function versionLabel(row) {
  return row?.display_version || row?.version || row?.version_no || row?.version_number || t('版本 {0}', [versionId(row).slice(0, 8) || '-'])
}

function formatTime(value) {
  return formatAppDateTime(value) || t('时间未记录')
}

function parseObject(text, label, fallback = {}) {
  if (text && typeof text === 'object' && !Array.isArray(text)) return text
  const value = String(text || '').trim()
  if (!value) return fallback
  try {
    const parsed = JSON.parse(value)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error(t('{0} 必须是 JSON 对象', [label]))
    return parsed
  } catch (error) {
    message.error(error?.message || t('{0} JSON 格式不正确', [label]))
    return null
  }
}

function parseArray(text, label) {
  if (Array.isArray(text)) return text
  const value = String(text || '').trim()
  if (!value) return []
  try {
    const parsed = JSON.parse(value)
    if (!Array.isArray(parsed)) throw new Error(t('{0} 必须是 JSON 数组', [label]))
    return parsed
  } catch (error) {
    message.error(error?.message || t('{0} JSON 格式不正确', [label]))
    return null
  }
}

function fillDraft(row = {}) {
  Object.assign(draft, createDraft(row))
  validationReport.value = row?.validation_report || row?.validation || null
  selectedVersionId.value = versionId(row) || selectedVersionId.value
}

async function loadVersionDetail(row, scope = functionRequestScope()) {
  const detailSequence = ++versionDetailSequence
  const id = versionId(row)
  if (!id || row?.source_code || row?.code) {
    if (isFunctionScopeCurrent(scope) && detailSequence === versionDetailSequence) fillDraft(row)
    return row
  }
  try {
    const response = await api.ontology.getFunctionVersion(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey, id)
    const detail = responseData(response)
    if (isFunctionScopeCurrent(scope) && detailSequence === versionDetailSequence) fillDraft(detail)
    return detail
  } catch (error) {
    if (isFunctionScopeCurrent(scope) && detailSequence === versionDetailSequence) {
      message.error(error?.response?.data?.detail || error?.message || t('Function 版本读取失败'))
    }
    return row
  }
}

async function loadVersions({ keepSelection = true, scope = functionRequestScope() } = {}) {
  const requestSequence = ++versionsRequestSequence
  if (!scope.functionKey || !scope.projectId || !scope.ontologyId || !isFunctionScopeCurrent(scope)) return
  loading.value = true
  try {
    const [versionsResponse, profileResponse] = await Promise.all([
      api.ontology.listFunctionVersions(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey),
      api.ontology.getFunctionRuntimeProfile(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey).catch(() => null),
    ])
    if (!isFunctionScopeCurrent(scope) || requestSequence !== versionsRequestSequence) return
    versions.value = listData(versionsResponse)
    if (profileResponse) {
      const profile = responseData(profileResponse)
      runtimeProfile.value = profile?.runtime_profile || profile?.profile || profile
    }
    const preferredId = keepSelection && versions.value.some(item => versionId(item) === String(selectedVersionId.value || ''))
      ? selectedVersionId.value
      : versionId(draftVersions.value[0] || versions.value[0])
    if (preferredId) {
      const row = versions.value.find(item => versionId(item) === String(preferredId))
      selectedVersionId.value = preferredId
      if (row) await loadVersionDetail(row, scope)
    } else if (!selectedVersionId.value) {
      fillDraft({ ...props.function, ...draft })
    }
  } catch (error) {
    if (isFunctionScopeCurrent(scope) && requestSequence === versionsRequestSequence) {
      message.error(error?.response?.data?.detail || error?.message || t('Function 版本读取失败'))
    }
  } finally {
    if (isFunctionScopeCurrent(scope) && requestSequence === versionsRequestSequence) loading.value = false
  }
}

function newDraft() {
  selectedVersionId.value = null
  validationReport.value = null
  fillDraft({ ...props.function, source_code: 'def main(inputs, context):\n    return inputs\n' })
}

function buildVersionPayload() {
  const dependencySpec = parseArray(draft.dependency_spec_text, 'dependency_spec')
  const capabilityPolicy = capabilityPolicyForPurity(props.function?.purity)
  const inputSchema = parseObject(draft.input_schema_text, 'input_schema')
  const outputSchema = parseObject(draft.output_schema_text, 'output_schema')
  const testInputs = parseArray(draft.test_inputs_text, 'test_inputs')
  if ([dependencySpec, inputSchema, outputSchema, testInputs].some(item => item === null)) return null
  return {
    source_code: String(draft.source_code || ''),
    language: String(draft.language || 'python'),
    runtime_key: String(draft.runtime_key || runtimeProfile.value?.runtime_key || '').trim() || null,
    dependency_spec: dependencySpec,
    capability_policy: capabilityPolicy,
    input_schema: inputSchema,
    output_schema: outputSchema,
    test_inputs: testInputs,
    ontology_revision_id: draft.ontology_revision_id ? Number(draft.ontology_revision_id) : null,
    change_summary: String(draft.change_summary || '').trim() || null,
  }
}

async function saveDraftVersion({ silent = false, scope = functionRequestScope() } = {}) {
  if (!isFunctionScopeCurrent(scope)) return null
  const payload = buildVersionPayload()
  if (!payload) return null
  if (!payload.source_code.trim()) {
    message.warning(t('请先填写 Function 源码'))
    return null
  }
  saving.value = true
  try {
    const response = await api.ontology.createFunctionVersion(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey, payload)
    if (!isFunctionScopeCurrent(scope)) return null
    const created = responseData(response)
    const createdId = versionId(created)
    if (createdId) selectedVersionId.value = createdId
    if (!silent) message.success(t('已创建新的 Function 草稿版本'))
    await loadVersions({ keepSelection: true, scope })
    if (!isFunctionScopeCurrent(scope)) return null
    emit('changed', created)
    return created
  } catch (error) {
    if (isFunctionScopeCurrent(scope)) {
      message.error(error?.response?.data?.detail || error?.message || t('Function 草稿保存失败'))
    }
    return null
  } finally {
    if (isFunctionScopeCurrent(scope)) saving.value = false
  }
}

async function validateVersion() {
  if (!canEdit.value) return
  const scope = functionRequestScope()
  let id = String(selectedVersionId.value || '')
  const created = await saveDraftVersion({ silent: true, scope })
  if (!isFunctionScopeCurrent(scope)) return
  id = versionId(created) || id
  if (!id) return
  validating.value = true
  try {
    const response = await api.ontology.validateFunctionVersion(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey, id, {
      test_inputs: parseArray(draft.test_inputs_text, 'test_inputs') || [],
    })
    if (!isFunctionScopeCurrent(scope)) return
    validationReport.value = responseData(response)
    message.success(validationReport.value?.valid === false ? t('校验完成，请处理报告中的问题') : t('Function 校验通过'))
    await loadVersions({ keepSelection: true, scope })
  } catch (error) {
    if (isFunctionScopeCurrent(scope)) {
      message.error(error?.response?.data?.detail || error?.message || t('Function 校验失败'))
    }
  } finally {
    if (isFunctionScopeCurrent(scope)) validating.value = false
  }
}

async function publishVersion(row = currentVersion.value) {
  const scope = functionRequestScope()
  if (!capabilityAnchorReady.value) {
    message.warning(t('请先补齐并验证 Function 的发布依据，再发布代码版本'))
    return
  }
  if (canEdit.value && row && ['draft', 'validated', 'invalid', 'failed'].includes(status(row))) {
    const saved = await saveDraftVersion({ silent: true, scope })
    if (!saved) return
    row = saved
  }
  const id = versionId(row)
  if (!id) {
    message.warning(t('请先保存一个草稿版本'))
    return
  }
  if (status(row) === 'published' || status(row) === 'active' || status(row) === 'released') return
  Modal.confirm({
    title: t('发布 {0}', [versionLabel(row)]),
    content: t('发布后该版本才能被运行时执行，历史版本不会被覆盖。请确认校验报告已通过。'),
    okText: t('发布'),
    cancelText: t('取消'),
    async onOk() {
      if (isFunctionScopeCurrent(scope)) publishing.value = true
      try {
        const response = await api.ontology.publishFunctionVersion(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey, id)
        if (!isFunctionScopeCurrent(scope)) return
        const result = responseData(response)
        message.success(t('Function {0} 已发布', [versionLabel(row)]))
        await loadVersions({ keepSelection: true, scope })
        if (!isFunctionScopeCurrent(scope)) return
        emit('published', result)
      } catch (error) {
        if (isFunctionScopeCurrent(scope)) {
          message.error(error?.response?.data?.detail || error?.message || t('Function 发布失败'))
        }
        throw error
      } finally {
        if (isFunctionScopeCurrent(scope)) publishing.value = false
      }
    },
  })
}

function restoreVersion(row) {
  const scope = functionRequestScope()
  const id = versionId(row)
  if (!id) return
  Modal.confirm({
    title: t('恢复 {0} 为草稿', [versionLabel(row)]),
    content: t('恢复不会修改历史版本，而是创建一份新的草稿版本。'),
    okText: t('恢复为草稿'),
    cancelText: t('取消'),
    async onOk() {
      if (isFunctionScopeCurrent(scope)) restoring.value = true
      try {
        const response = await api.ontology.restoreFunctionVersion(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey, id)
        if (!isFunctionScopeCurrent(scope)) return
        const result = responseData(response)
        message.success(t('历史 Function 版本已恢复为新草稿'))
        await loadVersions({ keepSelection: false, scope })
        if (!isFunctionScopeCurrent(scope)) return
        emit('restored', result)
      } catch (error) {
        if (isFunctionScopeCurrent(scope)) {
          message.error(error?.response?.data?.detail || error?.message || t('Function 版本恢复失败'))
        }
        throw error
      } finally {
        if (isFunctionScopeCurrent(scope)) restoring.value = false
      }
    },
  })
}

function extractJob(response) {
  const payload = responseData(response)
  if (payload && typeof payload === 'object') return payload
  return { job_id: payload }
}

function generationValidationReport(jobRow) {
  return jobRow?.error_details?.validation_report || null
}

function generationJobError(jobRow, fallback = t('AI 代码生成失败')) {
  const report = generationValidationReport(jobRow)
  const validationErrors = Array.isArray(report?.errors) ? report.errors : []
  const messages = validationErrors
    .map(item => typeof item === 'string' ? item : item?.message || item?.code)
    .filter(Boolean)
  if (messages.length) return t('代码校验未通过：{0}', [messages.join('；')])
  return jobRow?.error_details?.message
    || jobRow?.error_details?.error?.message
    || jobRow?.error?.message
    || jobRow?.error
    || jobRow?.message
    || fallback
}

function stopPolling() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function pollGenerationJob(jobId, scope = functionRequestScope(), token = generationToken) {
  stopPolling()
  if (!jobId || token !== generationToken || !isFunctionScopeCurrent(scope)) return
  try {
    const response = await api.ontology.getFunctionCodeGenerationJob(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey, jobId)
    if (token !== generationToken || !isFunctionScopeCurrent(scope)) return
    job.value = extractJob(response)
    const result = responseData(response)
    if (['succeeded', 'success', 'completed'].includes(jobStatus.value)) {
      retryableGenerationJobId.value = ''
      const generated = result?.version || result?.function_version || result?.result || result
      if (generated?.source_code || generated?.code) {
        fillDraft(generated)
        if (versionId(generated)) selectedVersionId.value = versionId(generated)
      }
      if (result?.result_version_id && !versionId(generated)) selectedVersionId.value = String(result.result_version_id)
      generating.value = false
      message.success(t('AI 已生成 Function 草稿代码，请先校验再发布'))
      await loadVersions({ keepSelection: true, scope })
      if (!isFunctionScopeCurrent(scope) || token !== generationToken) return
      emit('changed', generated)
      return
    }
    if (jobStatus.value === 'failed_validation') {
      generating.value = false
      retryableGenerationJobId.value = String(jobId)
      validationReport.value = generationValidationReport(job.value)
      if (result?.result_version_id) selectedVersionId.value = String(result.result_version_id)
      jobError.value = generationJobError(job.value, t('AI 已生成代码，但代码校验未通过'))
      message.error(jobError.value)
      await loadVersions({ keepSelection: true, scope })
      return
    }
    if (['failed', 'error', 'cancelled'].includes(jobStatus.value)) {
      generating.value = false
      retryableGenerationJobId.value = ''
      jobError.value = generationJobError(job.value)
      message.error(jobError.value)
      return
    }
    pollTimer = window.setTimeout(() => void pollGenerationJob(jobId, scope, token), 1400)
  } catch (error) {
    if (token !== generationToken || !isFunctionScopeCurrent(scope)) return
    generating.value = false
    retryableGenerationJobId.value = String(jobId || '').trim()
    jobError.value = error?.response?.data?.detail || error?.message || t('AI 代码生成任务读取失败')
    message.error(jobError.value)
  }
}

async function retryGenerationJob() {
  const jobId = retryableGenerationJobId.value
  if (!jobId) {
    message.warning(t('当前没有可重新查询的生成任务'))
    return
  }
  const scope = functionRequestScope()
  stopPolling()
  const token = ++generationToken
  retryableGenerationJobId.value = ''
  jobError.value = ''
  generating.value = true
  await pollGenerationJob(jobId, scope, token)
}

async function generateCode() {
  if (!canEdit.value) return
  const scope = functionRequestScope()
  stopPolling()
  const token = ++generationToken
  jobError.value = ''
  retryableGenerationJobId.value = ''
  generating.value = true
  try {
    const response = await api.ontology.generateFunctionCode(scope.projectId, scope.ontologyId, scope.objectKey, scope.functionKey, {
      instructions: String(draft.change_summary || '').trim() || '生成符合当前输入输出契约的纯 Python Function',
      ontology_revision_id: draft.ontology_revision_id ? Number(draft.ontology_revision_id) : null,
    })
    if (token !== generationToken || !isFunctionScopeCurrent(scope)) return
    job.value = extractJob(response)
    const jobId = job.value?.job_id || job.value?.id || job.value?.job_key || job.value?.task_id
    if (!jobId && (job.value?.source_code || job.value?.code)) {
      fillDraft(job.value)
      generating.value = false
      message.success(t('AI 已生成 Function 草稿代码'))
      return
    }
    if (!jobId) throw new Error(t('代码生成接口未返回任务编号'))
    await pollGenerationJob(jobId, scope, token)
  } catch (error) {
    if (token !== generationToken || !isFunctionScopeCurrent(scope)) return
    generating.value = false
    jobError.value = error?.response?.data?.detail || error?.message || t('AI 代码生成任务创建失败')
    message.error(jobError.value)
  }
}

watch(() => [props.projectId, props.ontologyId, props.objectKey, functionKey.value], () => {
  functionScopeSequence += 1
  generationToken += 1
  stopPolling()
  versions.value = []
  runtimeProfile.value = null
  loading.value = false
  saving.value = false
  validating.value = false
  publishing.value = false
  restoring.value = false
  generating.value = false
  job.value = null
  jobError.value = ''
  retryableGenerationJobId.value = ''
  selectedVersionId.value = null
  validationReport.value = null
  Object.assign(draft, createDraft(props.function))
  void loadVersions({ scope: functionRequestScope() })
}, { immediate: true })

onBeforeUnmount(() => {
  generationToken += 1
  functionScopeSequence += 1
  stopPolling()
})
</script>

<template>
  <section class="function-code-versions">
    <header class="function-code-versions__header">
      <div class="function-code-versions__title">
        <CodeOutlined />
        <div><strong>{{ $t('Function 代码与版本') }}</strong><span>{{ $t('代码绑定本体语义修订，历史版本不可变') }}</span></div>
      </div>
      <div class="function-code-versions__actions">
        <a-button size="small" :loading="loading" @click="loadVersions"><ReloadOutlined />{{ $t('刷新') }}</a-button>
        <a-button v-if="canEdit" size="small" @click="newDraft">{{ $t('新建草稿') }}</a-button>
        <a-button v-if="canEdit" size="small" type="primary" :loading="generating" @click="generateCode"><AiSparkleIcon />{{ $t('AI 生成代码') }}</a-button>
      </div>
    </header>

    <a-alert v-if="job && !jobDone" type="info" show-icon :message="$t('AI 代码生成\u007b0\u007d', [jobStatus === 'running' ? $t('中') : $t('任务已提交')])" :description="job?.message || $t('后台生成完成后会自动回填草稿代码。')" class="generation-alert" />
    <a-alert v-if="jobError" type="error" show-icon :message="jobError" class="generation-alert">
      <template v-if="retryableGenerationJobId" #action><a-button size="small" @click="retryGenerationJob">{{ $t('重新查询任务') }}</a-button></template>
    </a-alert>
    <a-alert v-if="canEdit && !capabilityAnchorReady" type="warning" show-icon :message="$t('Function 代码发布需要发布依据')" :description="$t('请在 Function 编辑器中补齐业务问题、作用对象、业务材料、实现方式和验证状态。')" class="generation-alert" />

    <div class="function-code-layout">
      <aside class="function-version-history">
        <div class="panel-heading"><strong><HistoryOutlined />{{ $t('版本历史') }}</strong><span>{{ versions.length }}</span></div>
        <div v-if="versions.length" class="version-list version-list--bounded">
          <button v-for="row in versions" :key="versionId(row)" type="button" :class="['version-item', { active: versionId(row) === String(selectedVersionId || '') }]" @click="loadVersionDetail(row)">
            <span class="version-item__main"><strong>{{ versionLabel(row) }}</strong><a-tag :color="statusColor(row.status)">{{ statusLabel(row.status) }}</a-tag></span>
            <span class="version-item__meta">{{ formatTime(row.published_at || row.created_at || row.updated_at) }}</span>
            <span class="version-item__meta">{{ row.ontology_revision_id ? $t('本体修订 \u007b0\u007d', [row.ontology_revision_id]) : $t('未绑定本体修订') }}</span>
          </button>
        </div>
        <a-empty v-else :image="false" :description="$t('尚未创建代码版本')" />
        <div v-if="publishedVersion" class="published-summary"><SafetyCertificateOutlined /><span>{{ $t('当前发布：\u007b0\u007d', [versionLabel(publishedVersion)]) }}</span></div>
      </aside>

      <div class="function-code-editor">
        <div class="editor-toolbar">
          <div><a-tag :color="statusColor(currentVersion?.status)">{{ statusText }}</a-tag><code>{{ functionKey }}</code></div>
          <div class="editor-toolbar__actions">
            <a-button v-if="canEdit" size="small" :loading="saving" @click="saveDraftVersion">{{ $t('保存新草稿') }}</a-button>
            <a-button v-if="canEdit" size="small" :loading="validating" @click="validateVersion"><CheckCircleOutlined />{{ $t('校验') }}</a-button>
            <a-button v-if="canEdit" size="small" type="primary" :loading="publishing" :disabled="!canPublishSelectedVersion" @click="publishVersion()">{{ $t('发布') }}</a-button>
            <a-button v-if="canEdit && currentVersion && status(currentVersion) !== 'draft'" size="small" danger :loading="restoring" @click="restoreVersion(currentVersion)">{{ $t('恢复为草稿') }}</a-button>
          </div>
        </div>

        <a-tabs v-model:active-key="editorMode" size="small">
          <a-tab-pane key="source" :tab="$t('源码')">
            <a-textarea v-model:value="draft.source_code" class="source-editor" :readonly="!canEdit" :rows="18" spellcheck="false" />
          </a-tab-pane>
          <a-tab-pane key="contract" :tab="$t('输入输出契约')">
            <div class="contract-grid"><a-form-item :label="$t('输入 Schema')"><a-textarea v-model:value="draft.input_schema_text" :readonly="!canEdit" :rows="12" spellcheck="false" /></a-form-item><a-form-item :label="$t('输出 Schema')"><a-textarea v-model:value="draft.output_schema_text" :readonly="!canEdit" :rows="12" spellcheck="false" /></a-form-item></div>
          </a-tab-pane>
          <a-tab-pane key="policy" :tab="$t('依赖与能力策略')">
            <div class="contract-grid"><a-form-item label="dependency_spec"><a-textarea v-model:value="draft.dependency_spec_text" :readonly="!canEdit" :rows="12" spellcheck="false" /></a-form-item><a-form-item :label="$t('上下文策略（由计算类型决定）')"><a-textarea v-model:value="draft.capability_policy_text" :readonly="true" :rows="12" spellcheck="false" /></a-form-item></div>
          </a-tab-pane>
          <a-tab-pane key="tests" :tab="$t('测试输入')">
            <a-form-item :label="$t('test_inputs（最多 10 组 JSON 对象）')"><a-textarea v-model:value="draft.test_inputs_text" :readonly="!canEdit" :rows="12" spellcheck="false" /></a-form-item>
          </a-tab-pane>
        </a-tabs>

        <div class="editor-metadata">
          <a-form-item :label="$t('变更说明')"><a-input v-model:value="draft.change_summary" :readonly="!canEdit" :placeholder="$t('说明这次代码版本解决的问题')" /></a-form-item>
          <div class="metadata-grid"><div><span>{{ $t('语言') }}</span><strong>{{ draft.language || 'python' }}</strong></div><div><span>{{ $t('运行时') }}</span><strong>{{ draft.runtime_key || runtimeProfile?.runtime_key || $t('由平台决定') }}</strong></div><div><span>{{ $t('本体修订') }}</span><strong>{{ draft.ontology_revision_id || $t('未绑定') }}</strong></div></div>
        </div>

        <section v-if="runtimeProfile" class="runtime-panel"><div class="panel-heading"><strong>{{ $t('运行时环境') }}</strong><a-tag>{{ runtimeProfile.python_version || 'Python' }}</a-tag></div><div class="runtime-grid"><div><span>{{ $t('网络') }}</span><strong>{{ runtimeProfile.network_policy === 'public' ? $t('公网受限') : $t('离线') }}</strong></div><div><span>{{ $t('依赖策略') }}</span><strong>{{ runtimeProfile.dependency_mode === 'isolated_install' ? $t('白名单动态安装') : $t('预集成依赖') }}</strong></div><div><span>{{ $t('超时') }}</span><strong>{{ $t('\u007b0\u007d 秒', [runtimeProfile.execution_timeout_seconds || 15]) }}</strong></div><div><span>{{ $t('输出上限') }}</span><strong>{{ runtimeProfile.max_output_bytes || 262144 }} bytes</strong></div></div><div class="runtime-packages"><span>{{ $t('预集成依赖') }}</span><code>{{ runtimePackages }}</code></div></section>
        <section v-if="validationReport" class="validation-panel"><div class="panel-heading"><strong>{{ $t('校验报告') }}</strong><a-tag :color="validationReport.valid === false ? 'red' : 'green'">{{ validationReport.valid === false ? $t('未通过') : $t('通过') }}</a-tag></div><pre>{{ JSON.stringify(validationReport, null, 2) }}</pre></section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.function-code-versions { min-width: 0; display: grid; gap: 12px; font-size: 14px; }
.function-code-versions__header, .editor-toolbar, .panel-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.function-code-versions__title { display: flex; min-width: 0; align-items: center; gap: 9px; color: #315fc6; }
.function-code-versions__title > .anticon { font-size: 18px; }
.function-code-versions__title > div { display: grid; gap: 2px; min-width: 0; }
.function-code-versions__title strong { color: #344054; font-size: 13px; }
.function-code-versions__title span { color: #7a8495; font-size: 11px; }
.function-code-versions__actions, .editor-toolbar__actions { display: inline-flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; }
.generation-alert { margin-bottom: 0; }
.function-code-layout { display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: 12px; min-width: 0; }
.function-version-history, .function-code-editor, .runtime-panel, .validation-panel { min-width: 0; padding: 12px; border: 1px solid #e7ebf1; border-radius: 6px; background: #fff; }
.function-version-history { display: grid; align-content: start; gap: 10px; }
.panel-heading strong { display: inline-flex; align-items: center; gap: 5px; color: #475467; font-size: 12px; }
.panel-heading > span { color: #7a8495; font-size: 11px; }
.version-list { display: grid; gap: 4px; }
.version-list--bounded { max-height: min(420px, calc(100vh - 360px)); overflow: auto; padding-right: 3px; scrollbar-gutter: stable; }
.version-item { display: grid; gap: 4px; min-width: 0; padding: 8px 9px; border: 1px solid transparent; border-radius: 5px; background: transparent; color: #344054; cursor: pointer; text-align: left; }
.version-item:hover, .version-item.active { border-color: #b9cdf4; background: #f1f6ff; }
.version-item__main { display: flex; align-items: center; justify-content: space-between; gap: 5px; min-width: 0; }
.version-item__main strong { overflow: hidden; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }
.version-item__meta { overflow: hidden; color: #7a8495; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.published-summary { display: flex; align-items: flex-start; gap: 6px; padding-top: 8px; border-top: 1px solid #eef1f5; color: #187957; font-size: 11px; line-height: 1.5; }
.function-code-editor { display: grid; gap: 8px; }
.editor-toolbar { align-items: flex-start; padding-bottom: 8px; border-bottom: 1px solid #eef1f5; }
.editor-toolbar > div:first-child { display: inline-flex; align-items: center; gap: 7px; min-width: 0; }
.editor-toolbar code { overflow: hidden; color: #64748b; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.source-editor :deep(textarea), .contract-grid :deep(textarea), .validation-panel pre { font-family: 'SF Mono', 'Fira Code', 'Fira Mono', Menlo, monospace; font-size: 11px; line-height: 1.6; }
.source-editor :deep(textarea), .contract-grid :deep(textarea) { min-height: 260px; resize: vertical; }
.contract-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 12px; }
.contract-grid :deep(.ant-form-item) { margin-bottom: 0; }
.editor-metadata { display: grid; gap: 2px; }
.editor-metadata :deep(.ant-form-item) { margin-bottom: 5px; }
.metadata-grid, .runtime-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.metadata-grid div, .runtime-grid div { display: grid; gap: 2px; min-width: 0; }
.metadata-grid span, .runtime-grid span { color: #7a8495; font-size: 10px; }
.metadata-grid strong, .runtime-grid strong { overflow: hidden; color: #344054; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.runtime-panel, .validation-panel { display: grid; gap: 8px; }
.runtime-packages { display: grid; gap: 3px; padding-top: 7px; border-top: 1px solid #eef1f5; }
.runtime-packages span { color: #7a8495; font-size: 10px; }
.runtime-packages code { color: #475467; font-size: 10px; line-height: 1.6; overflow-wrap: anywhere; }
.validation-panel pre { max-height: 220px; margin: 0; overflow: auto; padding: 9px; border-radius: 4px; background: #f7f8fa; color: #344054; white-space: pre-wrap; }
@media (max-width: 850px) { .function-code-layout { grid-template-columns: 1fr; }.function-version-history { max-height: 260px; overflow: auto; }.metadata-grid, .runtime-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 620px) { .function-code-versions__header, .editor-toolbar { align-items: flex-start; flex-direction: column; }.function-code-versions__actions, .editor-toolbar__actions { justify-content: flex-start; }.contract-grid { grid-template-columns: 1fr; }.metadata-grid, .runtime-grid { grid-template-columns: 1fr; } }
</style>
