<template>
  <section class="node-detail">
    <header class="node-detail-head">
      <div class="node-title">
        <span class="node-kind">{{ kindLabel }}</span>
        <strong>{{ node?.name || $t('执行节点') }}</strong>
        <small>{{ node?.id || node?.span_id }}</small>
      </div>
      <div class="node-status">
        <span :class="`status-${status}`"><i />{{ statusLabel }}</span>
        <small v-if="duration">{{ duration }}</small>
      </div>
    </header>

    <div v-if="loading" class="node-detail-loading"><a-skeleton active :paragraph="{ rows: 9 }" /></div>
    <div v-else-if="error" class="node-detail-error">
      <strong>{{ $t('节点详情加载失败') }}</strong>
      <span>{{ error }}</span>
    </div>
    <a-tabs v-else v-model:active-key="activeTab" class="node-detail-tabs" size="small">
      <a-tab-pane v-if="isLlmNode" key="context" :tab="$t('上下文')">
        <div class="model-panel">
          <div class="model-panel-head">
            <strong>{{ $t('发送给 AI 的消息上下文') }}</strong>
            <div class="model-panel-actions">
              <div class="message-counts">
                <a-tooltip :title="$t('系统消息（System）')"><span class="count-system">{{ $t('系统 \u007b0\u007d', [messageCounts.system || 0]) }}</span></a-tooltip>
                <a-tooltip :title="$t('用户消息（User）')"><span class="count-user">{{ $t('用户 \u007b0\u007d', [messageCounts.user || 0]) }}</span></a-tooltip>
                <a-tooltip :title="$t('AI 消息（Assistant）')"><span class="count-assistant">AI {{ messageCounts.assistant || 0 }}</span></a-tooltip>
                <a-tooltip :title="$t('工具结果（Tool）')"><span class="count-tool">{{ $t('工具 \u007b0\u007d', [messageCounts.tool || 0]) }}</span></a-tooltip>
              </div>
              <a-segmented v-model:value="contextViewMode" :options="viewModeOptions" size="small" />
            </div>
          </div>
          <div v-if="!fullPayloadAvailable" class="payload-notice"> {{ $t('完整内容不可用，以下仅为平台保留的预览。') }} <span v-if="observabilityError">{{ $t('观测读取错误：\u007b0\u007d', [observabilityError]) }}</span>
          </div>
          <div v-if="messages.length && contextViewMode === 'readable'" class="message-list">
            <article v-for="(message, index) in messages" :key="`${message.sequence || index}-${message.role}`" class="message-item" :class="`message-${message.role}`">
              <header>
                <span>{{ messageRoleLabel(message.role) }}</span>
                <div class="message-identity">
                  <small v-if="messageName(message)">{{ messageName(message) }}</small>
                  <small v-if="message.tool_call_id">tool_call_id: {{ message.tool_call_id }}</small>
                  <small>#{{ index + 1 }}</small>
                </div>
              </header>
              <pre>{{ formatExecutionReadableText(message.content) }}</pre>
              <pre v-if="message.tool_calls?.length" class="message-extra">{{ formatJson(message.tool_calls) }}</pre>
              <details v-if="hasMessageMetadata(message)" class="raw-payload-details">
                <summary>{{ $t('完整消息数据') }}</summary>
                <pre>{{ formatJson(message) }}</pre>
              </details>
            </article>
          </div>
          <pre v-else-if="messages.length" class="raw-json-view">{{ formatJson(messages) }}</pre>
          <a-empty v-else :description="$t('未记录消息上下文')" />
        </div>
      </a-tab-pane>
      <a-tab-pane v-if="isLlmNode" key="tools" :tab="$t('工具定义')">
        <div class="model-panel">
          <div class="model-panel-head">
            <strong>{{ $t('发送给 LLM 的工具定义') }}</strong>
            <span class="tool-count">{{ $t('\u007b0\u007d 个工具', [modelInteraction.tool_count || tools.length]) }}</span>
          </div>
          <div class="tool-choice">tool_choice：<strong>{{ formatJson(modelInteraction.tool_choice || $t('未指定')) }}</strong></div>
          <div v-if="tools.length" class="tool-definition-list">
            <article v-for="(tool, index) in tools" :key="toolName(tool) || index" class="tool-definition">
              <header>
                <span>#{{ index + 1 }} <strong>{{ toolName(tool) || $t('未命名工具') }}</strong></span>
              </header>
              <p>{{ toolDescription(tool) || $t('未提供工具说明') }}</p>
              <details>
                <summary>{{ $t('参数定义') }}</summary>
                <pre>{{ formatJson(toolSchema(tool)) }}</pre>
              </details>
              <details class="raw-payload-details">
                <summary>{{ $t('完整工具定义') }}</summary>
                <pre>{{ formatJson(tool) }}</pre>
              </details>
            </article>
          </div>
          <a-empty v-else :description="$t('该次模型调用没有绑定工具')" />
        </div>
      </a-tab-pane>
      <a-tab-pane v-if="isLlmNode" key="reply" :tab="$t('AI 回复')">
        <div class="model-panel">
          <div class="model-panel-head">
            <strong>{{ $t('AI 回复（LLM 输出）') }}</strong>
            <a-segmented v-model:value="replyViewMode" :options="viewModeOptions" size="small" />
          </div>
          <template v-if="replyViewMode === 'readable'">
            <pre class="reply-content">{{ assistantText || $t('未记录文本回复') }}</pre>
            <div v-if="structuredContent" class="reply-tools">
              <strong>{{ $t('结构化内容') }}</strong>
              <pre>{{ formatJson(structuredContent) }}</pre>
            </div>
            <div v-if="modelInteraction.assistant?.tool_calls?.length" class="reply-tools">
              <strong>{{ $t('工具调用') }}</strong>
              <pre>{{ formatJson(modelInteraction.assistant.tool_calls) }}</pre>
            </div>
            <div v-if="modelInteraction.assistant?.invalid_tool_calls?.length" class="reply-tools reply-errors">
              <strong>{{ $t('无效工具调用') }}</strong>
              <pre>{{ formatJson(modelInteraction.assistant.invalid_tool_calls) }}</pre>
            </div>
            <div v-if="modelInteraction.assistant?.error" class="reply-tools reply-errors">
              <strong>{{ $t('回复错误') }}</strong>
              <pre>{{ formatJson(modelInteraction.assistant.error) }}</pre>
            </div>
            <div v-if="modelInteraction.assistant?.finish_reason" class="reply-meta">
              finish_reason：{{ modelInteraction.assistant.finish_reason }}
            </div>
            <details v-if="Object.keys(replyMetadata).length" class="raw-payload-details reply-raw-details">
              <summary>{{ $t('完整回复元数据') }}</summary>
              <pre>{{ formatJson(replyMetadata) }}</pre>
            </details>
          </template>
          <pre v-else class="raw-json-view">{{ formatJson(modelInteraction.assistant) }}</pre>
        </div>
      </a-tab-pane>
      <a-tab-pane key="overview" :tab="$t('概览')">
        <div class="overview-grid">
          <dl>
            <div><dt>{{ $t('类型') }}</dt><dd>{{ kindLabel }}</dd></div>
            <div><dt>{{ $t('状态') }}</dt><dd>{{ statusLabel }}</dd></div>
            <div><dt>Agent</dt><dd>{{ span?.attributes?.agent_role || node?.agent_role || '-' }}</dd></div>
            <div><dt>{{ $t('耗时') }}</dt><dd>{{ duration || '-' }}</dd></div>
            <div><dt>{{ $t('开始') }}</dt><dd>{{ formatTime(span?.start_time || node?.start_time) }}</dd></div>
            <div><dt>{{ $t('结束') }}</dt><dd>{{ formatTime(span?.end_time || node?.end_time) }}</dd></div>
          </dl>
          <div v-if="reasoningVisible" class="reasoning-block">
            <strong>{{ $t('思考过程') }}</strong>
            <pre>{{ reasoningText }}</pre>
          </div>
          <div v-if="span?.error" class="error-block">
            <strong>{{ $t('错误') }}</strong>
            <pre>{{ formatJson(span.error) }}</pre>
          </div>
          <div v-if="Object.keys(span?.attributes || {}).length" class="json-section">
            <strong>{{ $t('运行属性') }}</strong>
            <pre>{{ formatJson(span.attributes) }}</pre>
          </div>
        </div>
      </a-tab-pane>
      <a-tab-pane v-if="!isLlmNode" key="input" :tab="$t('输入')">
        <div class="json-section full"><pre>{{ formatJson(span?.inputs) }}</pre></div>
      </a-tab-pane>
      <a-tab-pane v-if="!isLlmNode" key="output" :tab="$t('输出')">
        <div class="json-section full"><pre>{{ formatJson(span?.outputs) }}</pre></div>
      </a-tab-pane>
      <a-tab-pane key="tokens" tab="Token">
        <div class="token-panel">
          <section v-if="budgetRows.length" class="context-budget-panel">
            <header>
              <div><strong>{{ $t('请求预算') }}</strong><span>{{ $t('模型调用前的本地估算与收敛结果') }}</span></div>
              <b :class="{ warning: contextBudget.blocked || contextBudget.over_soft_limit }">
                {{ contextBudget.blocked ? $t('已阻断') : contextBudget.over_soft_limit ? $t('接近上限') : $t('预算内') }}
              </b>
            </header>
            <div v-for="item in budgetRows" :key="item.key" class="token-row">
              <span>{{ item.label }}</span><strong>{{ formatNumber(item.value) }}</strong>
            </div>
            <p v-if="contextBudget.artifact_count || contextBudget.pruned_tool_result_count"> {{ $t('已转存 \u007b0\u007d 个大结果，裁剪 \u007b1\u007d 个历史工具结果。', [formatNumber(contextBudget.artifact_count || 0), formatNumber(contextBudget.pruned_tool_result_count || 0)]) }} </p>
          </section>
          <div v-if="tokenRows.length" class="token-scope">
            <div><strong>{{ tokenScopeLabel }}</strong><span>{{ tokenScopeHint }}</span></div>
            <b v-if="tokenCallCount">{{ $t('\u007b0\u007d 次模型调用', [formatNumber(tokenCallCount)]) }}</b>
          </div>
          <!-- 「这条记录用的是哪个模型 / 哪条连接」：连接在 2026-10-08 拆成独立一层后，
               一次调用真正走的档案（端点 + 密钥）记在 `model_config_id` 上——
               同一个模型名可以挂在多套网关上，只显示模型名分不出来。 -->
          <div v-if="modelRows.length" class="token-model-rows">
            <div v-for="item in modelRows" :key="item.key" class="token-row model">
              <span>{{ item.label }}</span><strong :title="item.title || undefined">{{ item.value }}</strong>
            </div>
          </div>
          <div v-if="speedRows.length" class="token-speed-rows">
            <div v-for="item in speedRows" :key="item.key" class="token-row speed">
              <span>{{ item.label }}</span><strong>{{ item.value }}</strong>
            </div>
          </div>
          <div v-for="item in tokenRows" :key="item.key" class="token-row">
            <span>{{ item.label }}</span><strong>{{ formatNumber(item.value) }}</strong>
          </div>
          <a-empty v-if="!tokenRows.length" :description="$t('该节点没有 Token 记录')" />
        </div>
      </a-tab-pane>
      <a-tab-pane v-if="isCodeNode || artifacts.length" key="code" :tab="$t('代码与产物')">
        <ExecutionCodeDetail
          :detail="resolvedDetail"
          :root-trace-id="rootTraceId"
          :project-id="projectId"
        />
      </a-tab-pane>
    </a-tabs>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { formatExecutionReadableText } from '@/utils/executionChainContent'
import { formatTokensPerSecond, formatWaitDuration } from '@/utils/aiUsageStatsFormat.js'
import { formatAppDateTime } from '@/utils/time.js'
import ExecutionCodeDetail from './ExecutionCodeDetail.vue'
import { t } from '@/i18n'

const props = defineProps({
  node: { type: Object, default: null },
  detail: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  rootTraceId: { type: String, default: '' },
  projectId: { type: Number, default: 0 },
})

const activeTab = ref('overview')
const contextViewMode = ref('readable')
const replyViewMode = ref('readable')
const viewModeOptions = [
  { label: t('可读视图'), value: 'readable' },
  { label: t('原始数据'), value: 'raw' },
]
watch(
  () => props.node?.id,
  () => {
    activeTab.value = props.node?.kind === 'llm' ? 'context' : 'overview'
    contextViewMode.value = 'readable'
    replyViewMode.value = 'readable'
  },
  { immediate: true },
)

const resolvedDetail = computed(() => props.detail || { span: summarySpan() })
const span = computed(() => resolvedDetail.value?.span || resolvedDetail.value || {})
const isLlmNode = computed(() => props.node?.kind === 'llm' || String(span.value?.span_type || '').toLowerCase() === 'llm')
const modelInteraction = computed(() => resolvedDetail.value?.model_interaction || fallbackModelInteraction())
const messages = computed(() => Array.isArray(modelInteraction.value?.messages) ? modelInteraction.value.messages : [])
const messageCounts = computed(() => modelInteraction.value?.message_counts || countMessageRoles(messages.value))
const tools = computed(() => Array.isArray(modelInteraction.value?.tools) ? modelInteraction.value.tools : [])
const fullPayloadAvailable = computed(() => Boolean(resolvedDetail.value?.capabilities?.full_payload))
const observabilityError = computed(() => String(resolvedDetail.value?.observability?.error || '').trim())
const structuredContent = computed(() => {
  const content = modelInteraction.value?.assistant?.content
  return content && typeof content !== 'string' ? content : null
})
const assistantText = computed(() => formatExecutionReadableText(modelInteraction.value?.assistant?.content))
const replyMetadata = computed(() => compactObject({
  additional_kwargs: modelInteraction.value?.assistant?.additional_kwargs,
  response_metadata: modelInteraction.value?.assistant?.response_metadata,
  provider_specific_fields: modelInteraction.value?.assistant?.provider_specific_fields,
  generation_info: modelInteraction.value?.assistant?.generation_info,
  llm_output: modelInteraction.value?.assistant?.llm_output,
  usage_metadata: modelInteraction.value?.assistant?.usage_metadata,
  invalid_tool_calls: modelInteraction.value?.assistant?.invalid_tool_calls,
  finish_reason: modelInteraction.value?.assistant?.finish_reason,
  error: modelInteraction.value?.assistant?.error,
}))
const status = computed(() => String(span.value?.status || props.node?.status || 'unknown').toLowerCase())
const statusLabel = computed(() => ({
  succeeded: t('已完成'), completed: t('已完成'), ok: t('已完成'), running: t('执行中'),
  failed: t('失败'), error: t('失败'), cancelled: t('已取消'),
  timed_out: t('已超时'), timeout: t('已超时'), interrupted: t('已中断'), ended: t('已结束'), queued: t('排队中'),
}[status.value] || t('等待中')))
const kindLabel = computed(() => ({
  agent: 'Agent', quality: t('质检'), llm: t('模型调用'), tool: t('工具调用'), retriever: t('依据检索'),
  python: 'Python', bash: 'Shell', evaluation: t('评估'), event: t('运行事件'),
}[props.node?.kind] || String(span.value?.span_type || t('执行节点'))))
const duration = computed(() => {
  const value = Number(span.value?.duration_ms || props.node?.duration_ms || 0)
  if (!value) return ''
  return value >= 1000 ? `${(value / 1000).toFixed(value >= 10000 ? 0 : 1)} s` : `${Math.round(value)} ms`
})
const reasoningText = computed(() => span.value?.outputs?.reasoning_preview || span.value?.attributes?.reasoning_preview || '')
const reasoningVisible = computed(() => Boolean(String(reasoningText.value || '').trim()))
const isCodeNode = computed(() => ['python', 'bash'].includes(props.node?.kind) || Boolean(
  span.value?.attributes?.code || span.value?.inputs?.code || span.value?.inputs?.script || span.value?.inputs?.command,
))
const artifacts = computed(() => Array.isArray(span.value?.artifacts) ? span.value.artifacts : [])
const tokenSource = computed(() => (
  resolvedDetail.value?.token_usage
  || span.value?.token_usage
  || props.node?.token_summary
  || span.value?.attributes
  || {}
))
const contextBudget = computed(() => (
  modelInteraction.value?.context_budget
  || span.value?.inputs?.context_budget
  || {}
))
const budgetRows = computed(() => {
  const source = contextBudget.value
  const fields = [
    ['context_window_tokens', t('模型上下文总量')],
    ['reserved_tokens', t('输出与安全预留')],
    ['hard_input_tokens', t('可用输入上限')],
    ['original_estimated_input_tokens', t('调整前估算输入')],
    ['estimated_input_tokens', t('最终估算输入')],
    ['saved_estimated_tokens', t('本次节省估算')],
    ['tool_schema_tokens', t('工具定义估算')],
    ['tool_result_tokens', t('工具结果估算')],
  ]
  return fields
    .filter(([key]) => source[key] !== undefined && source[key] !== null)
    .map(([key, label]) => ({ key, label, value: source[key] }))
})
const tokenCallCount = computed(() => Number(tokenSource.value?.call_count || 0))
const tokenScopeLabel = computed(() => {
  if (isLlmNode.value) return t('本次模型调用 Token')
  if (props.node?.kind === 'agent') {
    return String(props.node?.agent_role || '').toLowerCase() === 'primary'
      ? t('主 Agent 聚合 Token')
      : t('{0} 聚合 Token', [props.node?.name || 'Agent'])
  }
  return t('该节点 Token')
})
const tokenScopeHint = computed(() => (
  props.node?.kind === 'agent'
    ? t('仅汇总归属于该 Agent 的真实模型调用')
    : t('来自模型服务上报的本次调用用量')
))
/**
 * 连接信息归一（Token 页）。
 *
 * 连接（端点 + 密钥）与模型档案是分开的两层：同名模型可以挂在多套网关上，
 * 所以"这一轮用的是哪条连接"必须显示出来。后端目前有两种形状，都认：
 * - `token_usage.model_connection`（嵌套，执行链同日落地中：
 *   `{model_config_id, model_label, model_name, connection_id, connection_name, endpoint_host}`）；
 * - 扁平 `model_config_id`（`execution_chain_query._usage_dto` 的更早形状）。
 * 两种都不认识时**整行不渲染**——宁可不显示，也不谎报"未记录档案"。
 */
const modelConnection = computed(() => {
  const source = tokenSource.value || {}
  const hasNestedField = Object.prototype.hasOwnProperty.call(source, 'model_connection')
  const nested = source.model_connection && typeof source.model_connection === 'object'
    ? source.model_connection
    : null
  // 显式给了 `model_connection: null` = 这次调用确实没有档案（拆表前的历史记录）。
  if (hasNestedField && nested === null) {
    return { configId: null, connectionName: '', endpointHost: '', label: '' }
  }
  for (const item of [nested, source]) {
    if (!item) continue
    const hasId = Object.prototype.hasOwnProperty.call(item, 'model_config_id')
    const connectionName = String(item.connection_name || '').trim()
    const endpointHost = String(item.endpoint_host || '').trim()
    if (!hasId && !connectionName && !endpointHost) continue
    const configId = item.model_config_id
    return {
      configId: configId === undefined || configId === '' ? null : configId,
      connectionName,
      endpointHost,
      label: String(item.model_label || item.model_name || '').trim(),
    }
  }
  return null
})

/**
 * 模型 / 连接读数。
 * - 有连接名/主机名时上屏「连接名 · 主机名」，档案 id 放进悬停提示；
 * - 只有档案 id 时上屏「档案 #N」；
 * - 整条都没有档案（拆表前的历史记录）→「未记录档案」。
 */
const modelRows = computed(() => {
  const source = tokenSource.value || {}
  const connection = modelConnection.value
  const rows = []
  const modelName = String(source.model_name || connection?.label || '').trim()
  if (modelName) rows.push({ key: 'model_name', label: t('模型'), value: modelName })
  if (!connection) return rows

  const hasConfig = connection.configId !== null && connection.configId !== undefined
  const parts = [connection.connectionName, connection.endpointHost].filter(Boolean)
  const fallback = hasConfig ? t('档案 #{0}', [connection.configId]) : t('未记录档案')
  rows.push({
    key: 'model_config_id',
    label: t('连接'),
    value: parts.length ? parts.join(' · ') : fallback,
    // 悬停给档案 id：同一连接上可能挂多条同名档案，靠它才能对上"大模型配置"里那一行。
    title: hasConfig ? t('档案 #{0}', [connection.configId]) : t('未记录档案'),
  })
  return rows
})
const tokenRows = computed(() => {
  const source = tokenSource.value
  const fields = [
    ['input_tokens', t('输入')], ['output_tokens', t('输出')], ['cache_read_tokens', t('缓存读取')],
    ['cache_write_tokens', t('缓存写入')], ['reasoning_tokens', t('推理')],
    ['reported_total_tokens', t('上报总量')], ['billable_total_tokens', t('计费总量')],
  ]
  return fields
    .filter(([key]) => source[key] !== undefined && source[key] !== null)
    .map(([key, label]) => ({ key, label, value: source[key] }))
})
// 输出速度 / 首 token 延迟：只有"单次模型调用"节点才有个体读数（聚合节点没有计时）。
// 口径由后端给出（`output_tokens_per_second` 走 conversation_usage 的解码口径），前端只格式化。
const speedRows = computed(() => {
  const source = tokenSource.value
  const rows = []
  const speed = source?.output_tokens_per_second
  if (speed !== null && speed !== undefined) {
    rows.push({ key: 'output_tokens_per_second', label: t('输出速度'), value: `${formatTokensPerSecond(speed)} tok/s` })
  }
  const ttft = source?.ttft_ms
  if (ttft !== null && ttft !== undefined) {
    rows.push({ key: 'ttft_ms', label: t('首 Token 延迟'), value: formatWaitDuration(ttft) })
  }
  return rows
})

function fallbackModelInteraction() {
  const inputs = span.value?.inputs && typeof span.value.inputs === 'object' ? span.value.inputs : {}
  const outputs = span.value?.outputs && typeof span.value.outputs === 'object'
    ? span.value.outputs
    : { content: span.value?.outputs || '' }
  return {
    messages: Array.isArray(inputs.messages) ? (Array.isArray(inputs.messages[0]) ? inputs.messages[0] : inputs.messages) : [],
    message_counts: {},
    tools: Array.isArray(inputs.tools) ? inputs.tools : [],
    tool_count: Array.isArray(inputs.tools) ? inputs.tools.length : 0,
    tool_choice: inputs.tool_choice,
    context_budget: inputs.context_budget || {},
    assistant: outputs,
  }
}

function countMessageRoles(items) {
  const counts = { system: 0, user: 0, assistant: 0, tool: 0, other: 0 }
  for (const item of items || []) {
    const role = String(item?.role || item?.type || 'other').toLowerCase()
    const normalized = role === 'human' ? 'user' : role === 'ai' ? 'assistant' : role
    counts[normalized in counts ? normalized : 'other'] += 1
  }
  return counts
}

function messageRoleLabel(role) {
  return {
    system: t('系统提示词'), user: t('用户输入'), assistant: t('AI 回复'), tool: t('工具结果'),
  }[String(role || '').toLowerCase()] || t('上下文消息')
}

function messageName(message) {
  return String(message?.name || '').trim()
}

function hasMessageMetadata(message) {
  return Object.keys(message || {}).some((key) => !['role', 'content', 'sequence'].includes(key))
}

function compactObject(value) {
  return Object.fromEntries(
    Object.entries(value || {}).filter(([, item]) => item !== undefined && item !== null && item !== ''),
  )
}

function toolName(tool) {
  return tool?.function?.name || tool?.name || ''
}

function toolDescription(tool) {
  return tool?.function?.description || tool?.description || ''
}

function toolSchema(tool) {
  return tool?.function?.parameters || tool?.parameters || tool?.input_schema || {}
}

function summarySpan() {
  return {
    span_id: props.node?.span_id || props.node?.id,
    name: props.node?.name,
    span_type: props.node?.kind,
    status: props.node?.status,
    duration_ms: props.node?.duration_ms,
    start_time: props.node?.start_time,
    end_time: props.node?.end_time,
    inputs: null,
    outputs: null,
    attributes: {
      agent_run_id: props.node?.agent_run_id,
      agent_role: props.node?.agent_role,
    },
  }
}

function formatJson(value) {
  if (value === undefined || value === null || value === '') return '-'
  if (typeof value === 'string') return value
  try { return JSON.stringify(value, null, 2) } catch { return String(value) }
}

function formatNumber(value) {
  const number = Number(value || 0)
  return Number.isFinite(number) ? number.toLocaleString() : String(value)
}

function formatTime(value) {
  if (!value) return '-'
  return formatAppDateTime(typeof value === 'number' && value > 1e12 ? value / 1e6 : value)
}
</script>

<style scoped>
.node-detail { min-width: 0; min-height: 0; height: 100%; display: flex; flex-direction: column; overflow: hidden; background: #fff; }
.node-detail-head { flex: 0 0 68px; display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 0 18px; border-bottom: 1px solid #e6eaf0; }
.node-title { min-width: 0; display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: center; gap: 3px 8px; }
.node-title strong { overflow: hidden; color: #1d2939; font-size: 14px; text-overflow: ellipsis; white-space: nowrap; }
.node-title small { grid-column: 1 / -1; overflow: hidden; color: #98a2b3; font: 9px ui-monospace, SFMono-Regular, Menlo, monospace; text-overflow: ellipsis; white-space: nowrap; }
.node-kind { padding: 2px 6px; border-radius: 4px; background: #f2f4f7; color: #475467; font-size: 9px; }
.node-status { flex: 0 0 auto; display: grid; justify-items: end; gap: 3px; }
.node-status > span { display: inline-flex; align-items: center; gap: 5px; color: #667085; font-size: 10px; }
.node-status i { width: 6px; height: 6px; border-radius: 50%; background: #98a2b3; }
.node-status .status-succeeded i, .node-status .status-completed i, .node-status .status-ok i { background: #12b76a; }
.node-status .status-running i { background: #f79009; }
.node-status .status-failed i, .node-status .status-error i, .node-status .status-timed_out i, .node-status .status-timeout i, .node-status .status-interrupted i { background: #f04438; }
.node-status small { color: #98a2b3; font-size: 9px; }
.node-detail-loading, .node-detail-error { min-height: 0; flex: 1; padding: 20px; }
.node-detail-error { display: grid; place-content: center; justify-items: center; gap: 6px; color: #667085; font-size: 11px; }
.node-detail-error strong { color: #b42318; }
.node-detail-tabs { min-height: 0; flex: 1; display: flex; flex-direction: column; }
.node-detail-tabs :deep(.ant-tabs-nav) { flex: 0 0 auto; margin: 0; padding: 0 18px; }
.node-detail-tabs :deep(.ant-tabs-tab) { padding: 10px 0; font-size: 11px; }
.node-detail-tabs :deep(.ant-tabs-content-holder) { min-height: 0; flex: 1 1 auto; overflow: hidden; }
.node-detail-tabs :deep(.ant-tabs-content) { min-height: 0; height: 100%; }
.node-detail-tabs :deep(.ant-tabs-tabpane) { min-height: 0; height: 100%; overflow-x: hidden; overflow-y: auto; padding: 16px 18px 24px; }
.model-panel { display: grid; gap: 12px; min-width: 0; }
.model-panel-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; color: #344054; font-size: 12px; }
.model-panel-head strong { color: #1d2939; font-size: 13px; }
.model-panel-actions { min-width: 0; display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; }
.message-counts { display: flex; flex-wrap: wrap; gap: 4px; }
.message-counts span { padding: 3px 6px; border-radius: 4px; font-size: 10px; font-variant-numeric: tabular-nums; }
.count-system { background: #f4ebff; color: #6941c6; }
.count-user { background: var(--color-accent-soft, #eef2ff); color: var(--color-accent, #4f46e5); }
.count-assistant { background: #ecfdf3; color: #027a48; }
.count-tool { background: #fff4e8; color: #b54708; }
.payload-notice { padding: 7px 9px; border: 1px solid #fedf89; border-radius: 5px; background: #fffaeb; color: #b54708; font-size: 10px; }
.message-list, .tool-definition-list { display: grid; gap: 8px; min-width: 0; }
.message-item { min-width: 0; border: 1px solid #e4e7ec; border-radius: 5px; overflow: hidden; }
.message-item > header { display: flex; align-items: center; justify-content: space-between; padding: 7px 9px; border-bottom: 1px solid rgb(255 255 255 / 65%); font-size: 11px; }
.message-item > header small { color: #98a2b3; font-size: 9px; }
.message-identity { min-width: 0; display: flex; align-items: center; justify-content: flex-end; gap: 7px; }
.message-identity small { overflow: hidden; max-width: 150px; text-overflow: ellipsis; white-space: nowrap; }
.message-item pre { max-height: 260px; margin: 0; overflow: auto; padding: 9px; background: #fff; color: #344054; font: 10px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
.message-system > header { background: #f4ebff; color: #6941c6; }
.message-user > header { background: var(--color-accent-soft, #eef2ff); color: var(--color-accent, #4f46e5); }
.message-assistant > header { background: #ecfdf3; color: #027a48; }
.message-tool > header { background: #fff4e8; color: #b54708; }
.message-extra { border-top: 1px solid #eaecf0; background: #f8fafc !important; }
.raw-payload-details { border-top: 1px solid #eaecf0; background: #f8fafc; }
.raw-payload-details summary { padding: 7px 9px; color: #475467; cursor: pointer; font-size: 10px; }
.raw-payload-details pre { max-height: 300px; margin: 0 9px 9px !important; border: 1px solid #eaecf0; border-radius: 4px; background: #fff !important; }
.raw-json-view { min-height: 180px; max-height: 520px; margin: 0; overflow: auto; padding: 12px; border: 1px solid #e4e7ec; border-radius: 5px; background: #f8fafc; color: #344054; font: 10px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
.tool-count { color: #667085; font-size: 10px; }
.tool-choice { padding: 7px 9px; border: 1px solid #eaecf0; border-radius: 5px; background: #f8fafc; color: #667085; font: 10px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.tool-choice strong { color: #344054; }
.tool-definition { min-width: 0; border: 1px solid #e4e7ec; border-radius: 5px; background: #fff; }
.tool-definition > header { padding: 8px 10px; border-bottom: 1px solid #eaecf0; color: #667085; font: 10px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.tool-definition > header strong { color: var(--color-accent, #4f46e5); font-size: 12px; }
.tool-definition > p { margin: 0; padding: 8px 10px; color: #667085; font-size: 10px; line-height: 1.5; }
.tool-definition details { border-top: 1px solid #eaecf0; }
.tool-definition summary { padding: 7px 10px; color: #475467; cursor: pointer; font-size: 10px; }
.tool-definition details pre { max-height: 260px; margin: 0 10px 10px; overflow: auto; padding: 9px; border: 1px solid #eaecf0; border-radius: 4px; background: #f8fafc; color: #344054; font: 10px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
.reply-content { min-height: 100px; max-height: 520px; margin: 0; overflow: auto; padding: 12px; border: 1px solid #d1fadf; border-radius: 5px; background: #f6fef9; color: #344054; font: 12px/1.7 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
.reply-tools { display: grid; gap: 6px; }
.reply-tools > strong { color: #475467; font-size: 11px; }
.reply-tools pre { max-height: 240px; margin: 0; overflow: auto; padding: 10px; border: 1px solid #e4e7ec; border-radius: 5px; background: #f8fafc; color: #344054; font: 10px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
.reply-errors pre { border-color: #fecdca; background: #fff8f7; color: #912018; }
.reply-meta { color: #98a2b3; font: 10px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.reply-raw-details { border: 1px solid #eaecf0; border-radius: 5px; }
.payload-notice span { display: block; margin-top: 3px; color: #912018; }
.overview-grid { display: grid; gap: 16px; }
.overview-grid dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); margin: 0; border-top: 1px solid #eaecf0; }
.overview-grid dl div { min-width: 0; display: grid; grid-template-columns: 62px minmax(0, 1fr); gap: 8px; padding: 9px 0; border-bottom: 1px solid #eaecf0; }
.overview-grid dl div:nth-child(odd) { padding-right: 16px; }
.overview-grid dt { color: #98a2b3; font-size: 10px; }
.overview-grid dd { min-width: 0; margin: 0; overflow: hidden; color: #344054; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.json-section, .reasoning-block, .error-block { min-width: 0; }
.json-section > strong, .reasoning-block > strong, .error-block > strong { display: block; margin-bottom: 6px; color: #475467; font-size: 11px; }
.json-section pre, .reasoning-block pre, .error-block pre { max-height: 280px; margin: 0; overflow: auto; padding: 10px; border: 1px solid #e4e7ec; border-radius: 5px; background: #f8fafc; color: #344054; font: 10px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; }
.json-section.full pre { max-height: none; min-height: 360px; }
.reasoning-block pre { background: #fffaf2; }
.error-block pre { background: #fff8f7; color: #912018; }
.token-panel { border-top: 1px solid #eaecf0; }
.context-budget-panel { margin-bottom: 16px; border-bottom: 1px solid #d0d5dd; }
.context-budget-panel > header { min-height: 58px; display: flex; align-items: center; justify-content: space-between; gap: 16px; border-bottom: 1px solid #eaecf0; }
.context-budget-panel > header div { display: grid; gap: 3px; }
.context-budget-panel > header strong { color: #1d2939; font-size: 12px; }
.context-budget-panel > header span { color: #98a2b3; font-size: 9px; }
.context-budget-panel > header b { color: #027a48; font-size: 10px; }
.context-budget-panel > header b.warning { color: #b54708; }
.context-budget-panel > p { margin: 0; padding: 9px 0 12px; color: #667085; font-size: 10px; line-height: 1.6; }
.token-scope { min-height: 58px; display: flex; align-items: center; justify-content: space-between; gap: 16px; border-bottom: 1px solid #eaecf0; }
.token-scope > div { min-width: 0; display: grid; gap: 3px; }
.token-scope strong { color: #1d2939; font-size: 12px; }
.token-scope span { color: #98a2b3; font-size: 9px; }
.token-scope b { flex: 0 0 auto; color: #475467; font-size: 10px; font-weight: 600; }
.token-row { min-height: 42px; display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid #eaecf0; color: #667085; font-size: 11px; }
.token-row strong { color: #1d2939; font-variant-numeric: tabular-nums; }
/* 模型 / 连接读数：用淡灰底与纯计数区分开（同样不用左侧竖条装饰） */
.token-model-rows { margin: 0 -8px 10px; padding: 2px 8px; border-radius: 6px; background: #f8fafc; }
.token-row.model { border-bottom-color: #eef1f5; }
.token-row.model strong { color: #344054; }
/* 速度/首 token 读数用淡蓝底与纯计数区分开（不用左侧竖条装饰） */
.token-speed-rows { margin: 0 -8px 10px; padding: 2px 8px; border-radius: 6px; background: #f5f8ff; }
.token-row.speed { border-bottom-color: #e4ebf8; }
.token-row.speed strong { color: #175cd3; }
</style>

