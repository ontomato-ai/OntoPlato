<template>
  <a-modal
    :open="open"
    :width="'min(1480px, 92vw)'"
    :centered="true"
    :footer="null"
    :destroy-on-close="true"
    wrap-class-name="ai-execution-chain-modal"
    @cancel="emit('update:open', false)"
  >
    <template #title>
      <div class="modal-title"><BranchesOutlined /><span>{{ $t('AI 执行链') }}</span></div>
    </template>

    <div class="execution-chain-shell">
      <header class="execution-chain-toolbar">
        <div class="trace-summary">
          <span class="trace-status" :class="`status-${chainStatus}`"><i />{{ chainStatusLabel }}</span>
          <span class="trace-id" :title="selectedTraceId">{{ selectedTraceId || $t('等待 Trace') }}</span>
          <a-tooltip v-if="tokenTotal" :title="traceTokenTooltip">
            <span class="trace-token">{{ $t('本次执行链 \u007b0\u007d Token', [formatNumber(tokenTotal)]) }}</span>
          </a-tooltip>
          <span v-if="observabilityStatus" class="trace-observability" :class="`status-${observabilityStatus}`">
            {{ observabilityLabel }}
          </span>
        </div>
        <div class="trace-actions">
          <!-- Token 输出速度面板开关：默认展开，用户可以收起给执行树腾空间 -->
          <button
            type="button"
            class="trace-speed-toggle"
            :class="{ active: speedPanelOpen }"
            :aria-pressed="speedPanelOpen ? 'true' : 'false'"
            @click="speedPanelOpen = !speedPanelOpen"
          >
            <LineChartOutlined />{{ speedPanelOpen ? $t('收起速度') : $t('速度曲线') }}
          </button>
          <a-tooltip :title="$t('重新加载')">
            <button type="button" :aria-label="$t('重新加载执行链')" @click="reload"><ReloadOutlined :spin="loading" /></button>
          </a-tooltip>
          <a-tooltip :title="$t('复制 Trace ID')">
            <button type="button" :aria-label="$t('复制 Trace ID')" :disabled="!selectedTraceId" @click="copyTraceId"><CopyOutlined /></button>
          </a-tooltip>
          <a-tooltip :title="$t('下载 JSON')">
            <button type="button" :aria-label="$t('下载执行链 JSON')" :disabled="!selectedTraceId" @click="downloadJson"><DownloadOutlined /></button>
          </a-tooltip>
        </div>
      </header>

      <ExecutionSpeedPanel
        v-if="speedPanelOpen && currentChain"
        :turns="turns"
        :calls="tokenUsage"
        :current-speed="currentSpeed"
      />

      <div v-if="preTraceVisible" class="execution-chain-pretrace" :class="`status-${preTraceStatus}`">
        <a-spin v-if="preTraceStatus === 'loading'" size="large" />
        <strong>{{ preTraceTitle }}</strong>
        <p>{{ preTraceDescription }}</p>
        <button
          v-if="preTraceStatus === 'empty' || preTraceStatus === 'error'"
          type="button"
          @click="retryIndex"
        > {{ $t('重新检查') }} </button>
      </div>
      <div v-else-if="loadError && !currentChain" class="execution-chain-error" role="alert">
        <strong>{{ $t('执行链加载失败') }}</strong>
        <p>{{ loadError }}</p>
        <button type="button" @click="reload">{{ $t('重新加载') }}</button>
      </div>
      <div v-else class="execution-chain-workspace">
        <ExecutionTurnList
          :turns="turns"
          :selected-id="selectedTraceId"
          :loading="loading"
          @select="selectTurn"
        />
        <div class="execution-tree-column">
          <div v-if="observabilitySource === 'platform_rebuild'" class="rebuild-notice"> {{ $t('已使用平台运行记录重建') }} </div>
          <ExecutionTree
            :nodes="treeNodes"
            :selected-id="selectedNode?.id || ''"
            :loading="loading"
            @select="selectNode"
          />
        </div>
        <ExecutionNodeDetail
          :node="selectedNode"
          :detail="nodeDetail"
          :loading="nodeLoading"
          :error="nodeError"
          :root-trace-id="selectedTraceId"
          :project-id="projectId"
        />
      </div>
    </div>
  </a-modal>
</template>

<script setup>
import {
  BranchesOutlined,
  CopyOutlined,
  DownloadOutlined,
  LineChartOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import { computed, ref, watch } from 'vue'
import { aiExecutionChain } from '@/api'
import ExecutionNodeDetail from './execution-chain/ExecutionNodeDetail.vue'
import ExecutionSpeedPanel from './execution-chain/ExecutionSpeedPanel.vue'
import ExecutionTree from './execution-chain/ExecutionTree.vue'
import ExecutionTurnList from './execution-chain/ExecutionTurnList.vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  rootTraceId: { type: String, default: '' },
  indexStatus: { type: String, default: 'idle' },
  indexError: { type: String, default: '' },
})

const emit = defineEmits(['update:open', 'retryIndex'])
const loading = ref(false)
const loadError = ref('')
const chainCache = ref({})
const turnItems = ref([])
const selectedTraceId = ref('')
const selectedNode = ref(null)
const nodeDetail = ref(null)
const nodeLoading = ref(false)
const nodeError = ref('')
let nodeRequestVersion = 0
// 速度面板默认展开（用户要求"看得到速度趋势"），可收起给执行树让位。
const speedPanelOpen = ref(true)

const currentChain = computed(() => chainCache.value[selectedTraceId.value] || null)
const preTraceVisible = computed(() => props.open && !props.rootTraceId && !currentChain.value)
const preTraceStatus = computed(() => {
  const status = String(props.indexStatus || 'idle').toLowerCase()
  if (status === 'error') return 'error'
  if (status === 'empty') return 'empty'
  return 'loading'
})
const preTraceTitle = computed(() => ({
  loading: t('正在获取执行链'),
  empty: t('当前会话还没有执行记录'),
  error: t('执行链索引加载失败'),
}[preTraceStatus.value]))
const preTraceDescription = computed(() => {
  if (preTraceStatus.value === 'error') {
    return props.indexError || t('未能取得执行链索引，请稍后重试。')
  }
  if (preTraceStatus.value === 'empty') {
    return t('发送消息并开始一次 AI 执行后，可在这里查看完整执行过程。')
  }
  return t('正在确认当前会话的运行记录，请稍候。')
})
const tokenSummary = computed(() => currentChain.value?.token_summary || {})
const tokenUsage = computed(() => Array.isArray(currentChain.value?.token_usage) ? currentChain.value.token_usage : [])
// 当前轮次的输出速度汇总（后端按解码口径算好，前端不再自己算）。
const currentSpeed = computed(() => currentChain.value?.speed || null)
const tokenTotal = computed(() => Number(
  tokenSummary.value.billable_total_tokens
    || tokenSummary.value.reported_total_tokens
    || tokenUsage.value.reduce((sum, item) => sum + Number(item.billable_total_tokens || item.reported_total_tokens || 0), 0)
  || 0,
))
const traceTokenTooltip = computed(() => [
  t('{0} 次模型调用', [formatNumber(tokenSummary.value.call_count || 0)]),
  t('输入 {0}', [formatNumber(tokenSummary.value.input_tokens || 0)]),
  t('输出 {0}', [formatNumber(tokenSummary.value.output_tokens || 0)]),
  t('推理 {0}', [formatNumber(tokenSummary.value.reasoning_tokens || 0)]),
].join(' · '))
const chainStatus = computed(() => String(currentChain.value?.trace?.status || 'pending').toLowerCase())
const chainStatusLabel = computed(() => ({
  running: t('执行中'), succeeded: t('已完成'), completed: t('已完成'), failed: t('执行失败'), cancelled: t('已取消'),
  timed_out: t('已超时'), timeout: t('已超时'), interrupted: t('已中断'), ended: t('已结束'), queued: t('排队中'),
}[chainStatus.value] || t('等待数据')))
const observabilityStatus = computed(() => String(
  currentChain.value?.observability?.status || currentChain.value?.trace?.observability_status || 'pending',
).toLowerCase())
const observabilitySource = computed(() => String(currentChain.value?.observability?.source || ''))
const observabilityLabel = computed(() => ({
  available: t('观测完整'), degraded: t('观测降级'), disabled: t('观测未启用'), pending: t('观测等待中'),
}[observabilityStatus.value] || t('观测等待中')))
const treeNodes = computed(() => {
  if (Array.isArray(currentChain.value?.tree) && currentChain.value.tree.length) return currentChain.value.tree
  return buildFallbackTree(currentChain.value)
})
const turns = computed(() => {
  const items = [...turnItems.value]
  const current = currentChain.value
  if (current?.trace?.root_trace_id && !items.some(item => item?.trace?.root_trace_id === current.trace.root_trace_id)) {
    items.unshift({
      trace: current.trace,
      user_message: current.user_message || null,
      agents: current.agents || [],
      speed: current.speed || null,
    })
  }
  return items.map((item, index) => {
    const trace = item?.trace || {}
    const cached = chainCache.value[String(trace.root_trace_id || '')]
    const userMessage = item?.user_message || cached?.user_message || null
    return {
      rootTraceId: String(trace.root_trace_id || ''),
      label: t('第 {0} 轮', [items.length - index]),
      status: String(trace.status || 'pending').toLowerCase(),
      moduleLabel: moduleLabel(trace.module),
      userMessage: String(userMessage?.content || ''),
      startedAt: trace.started_at || trace.created_at,
      agentCount: Array.isArray(item?.agents) ? item.agents.length : 0,
      // 轮次速度来自执行链索引（`list` 接口的 speed）；已加载过的轮次以链详情为准。
      speed: cached?.speed || item?.speed || null,
    }
  }).filter(item => item.rootTraceId)
})

watch(
  () => [props.open, props.rootTraceId, props.projectId, props.indexStatus, props.indexError],
  async ([open]) => {
    if (!open) return
    await initialize()
  },
  { immediate: true },
)

async function initialize() {
  resetState()
  if (!props.rootTraceId || !props.projectId) {
    return
  }
  loading.value = true
  selectedTraceId.value = props.rootTraceId
  try {
    const chain = await fetchChain(props.rootTraceId)
    const conversationId = chain?.trace?.conversation_id
    if (conversationId) await loadTurnIndex(conversationId)
    selectDefaultNode()
  } catch (error) {
    loadError.value = error?.message || t('未能取得执行数据，请稍后重试。')
  } finally {
    loading.value = false
  }
}

function retryIndex() {
  emit('retryIndex')
}

async function reload() {
  const traceId = selectedTraceId.value || props.rootTraceId
  if (!traceId) return
  loading.value = true
  loadError.value = ''
  const next = { ...chainCache.value }
  delete next[traceId]
  chainCache.value = next
  try {
    const chain = await fetchChain(traceId)
    if (chain?.trace?.conversation_id) await loadTurnIndex(chain.trace.conversation_id)
    selectDefaultNode()
  } catch (error) {
    loadError.value = error?.message || t('执行链加载失败。')
  } finally {
    loading.value = false
  }
}

async function fetchChain(rootTraceId) {
  if (chainCache.value[rootTraceId]) return chainCache.value[rootTraceId]
  const payload = await aiExecutionChain.getExecutionChain(rootTraceId, props.projectId)
  const chain = unwrapPayload(payload)
  if (!chain?.trace) throw new Error(t('执行链响应缺少 Trace 数据'))
  chainCache.value = { ...chainCache.value, [rootTraceId]: chain }
  return chain
}

async function loadTurnIndex(conversationId) {
  try {
    const payload = await aiExecutionChain.list(props.projectId, { conversation_id: conversationId, limit: 100 })
    const result = unwrapPayload(payload)
    turnItems.value = Array.isArray(result?.items) ? result.items : []
  } catch (error) {
    console.warn('Failed to load execution turns:', error)
  }
}

async function selectTurn(rootTraceId) {
  if (!rootTraceId || rootTraceId === selectedTraceId.value) return
  selectedTraceId.value = rootTraceId
  selectedNode.value = null
  nodeDetail.value = null
  nodeError.value = ''
  loading.value = true
  try {
    await fetchChain(rootTraceId)
    selectDefaultNode()
  } catch (error) {
    loadError.value = error?.message || t('该轮执行链加载失败。')
  } finally {
    loading.value = false
  }
}

function selectDefaultNode() {
  const first = treeNodes.value[0] || null
  if (first) void selectNode(first)
  else {
    selectedNode.value = null
    nodeDetail.value = null
  }
}

async function selectNode(node) {
  if (!node) return
  selectedNode.value = node
  nodeDetail.value = null
  nodeError.value = ''
  const spanId = String(node.span_id || node.id || '')
  if (!spanId || !selectedTraceId.value) return
  const requestVersion = ++nodeRequestVersion
  nodeLoading.value = true
  try {
    const payload = await aiExecutionChain.getExecutionSpan(selectedTraceId.value, spanId, props.projectId)
    if (requestVersion === nodeRequestVersion) nodeDetail.value = unwrapPayload(payload)
  } catch (error) {
    if (requestVersion === nodeRequestVersion) nodeError.value = error?.message || t('节点详情暂不可用。')
  } finally {
    if (requestVersion === nodeRequestVersion) nodeLoading.value = false
  }
}

async function copyTraceId() {
  if (!selectedTraceId.value) return
  try {
    await navigator.clipboard.writeText(selectedTraceId.value)
    message.success(t('Trace ID 已复制'))
  } catch {
    message.error(t('复制失败'))
  }
}

async function downloadJson() {
  if (!selectedTraceId.value || !props.projectId) return
  try {
    const payload = await aiExecutionChain.exportExecutionChain(selectedTraceId.value, props.projectId)
    const blob = new Blob([JSON.stringify(unwrapPayload(payload) || payload || {}, null, 2)], { type: 'application/json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${selectedTraceId.value}.json`
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  } catch (error) {
    message.error(error?.message || t('执行链下载失败'))
  }
}

function resetState() {
  loading.value = false
  loadError.value = ''
  chainCache.value = {}
  turnItems.value = []
  selectedTraceId.value = ''
  selectedNode.value = null
  nodeDetail.value = null
  nodeLoading.value = false
  nodeError.value = ''
  nodeRequestVersion += 1
}

function unwrapPayload(payload) {
  return payload?.data?.data ?? payload?.data ?? payload
}

function buildFallbackTree(chain) {
  const spans = Array.isArray(chain?.spans) ? chain.spans : []
  if (!spans.length) return []
  const nodes = new Map(spans.map((span, index) => {
    const id = String(span.span_id || `fallback:${index}`)
    return [id, {
      id,
      span_id: id,
      parent_span_id: span.parent_span_id,
      kind: normalizeKind(span.span_type),
      name: span.name || span.span_type || t('执行节点'),
      status: span.status || 'unknown',
      duration_ms: span.duration_ms,
      start_time: span.start_time,
      end_time: span.end_time,
      agent_run_id: span.attributes?.agent_run_id,
      agent_role: span.attributes?.agent_role,
      token_summary: span.attributes || {},
      children: [],
    }]
  }))
  const roots = []
  for (const node of nodes.values()) {
    const parent = nodes.get(String(node.parent_span_id || ''))
    if (parent && parent !== node) parent.children.push(node)
    else roots.push(node)
  }
  return roots
}

function normalizeKind(value) {
  const kind = String(value || 'event').toLowerCase()
  if (kind === 'llm' || kind === 'chat_model') return 'llm'
  if (kind === 'quality_agent') return 'quality'
  if (kind === 'agent' || kind.endsWith('_agent')) return 'agent'
  if (['python', 'bash', 'tool', 'retriever', 'evaluation', 'event'].includes(kind)) return kind
  return 'event'
}

function moduleLabel(value) {
  return {
    project_workbench: t('项目工作台'), ontology_modeling: t('本体建模'), knowledge_extraction: t('知识提取'),
    data_mapping: t('数据映射'),
  }[String(value || '')] || String(value || t('AI 对话'))
}

function formatNumber(value) {
  return Number(value || 0).toLocaleString()
}
</script>

<style scoped>
.modal-title { display: inline-flex; align-items: center; gap: 8px; color: #1d2939; font-size: 14px; font-weight: 600; }
.execution-chain-shell { width: min(1480px, 92vw); max-width: 100%; height: min(880px, 88vh); min-height: 660px; display: flex; flex-direction: column; overflow: hidden; color: #344054; }
.execution-chain-toolbar { flex: 0 0 54px; display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 0 16px; border-bottom: 1px solid #e6eaf0; background: #fff; }
.trace-summary { min-width: 0; display: flex; align-items: center; gap: 10px; }
.trace-status { display: inline-flex; align-items: center; gap: 6px; color: #667085; font-size: 11px; }
.trace-status i { width: 7px; height: 7px; border-radius: 50%; background: #98a2b3; }
.trace-status.status-succeeded i, .trace-status.status-completed i { background: #12b76a; }
.trace-status.status-running i { background: #f79009; }
.trace-status.status-failed i, .trace-status.status-timed_out i, .trace-status.status-timeout i, .trace-status.status-interrupted i { background: #f04438; }
.trace-id { max-width: 290px; overflow: hidden; color: #475467; font: 10px ui-monospace, SFMono-Regular, Menlo, monospace; text-overflow: ellipsis; white-space: nowrap; }
.trace-token, .trace-observability { padding: 3px 7px; border-radius: 4px; background: #f2f4f7; color: #475467; font-size: 10px; }
.trace-observability.status-available { background: #ecfdf3; color: #027a48; }
.trace-observability.status-degraded { background: #fff4e8; color: #b54708; }
.trace-actions { flex: 0 0 auto; display: flex; align-items: center; gap: 3px; }
.trace-actions button { width: 30px; height: 30px; display: grid; place-items: center; border: 0; border-radius: 5px; background: transparent; color: #667085; cursor: pointer; }
.trace-actions button:hover { background: #f2f4f7; color: var(--color-accent, #4f46e5); }
.trace-actions button:disabled { color: #d0d5dd; cursor: not-allowed; }
/* 速度面板开关：带文字的按钮，宽度自适应（不是 30px 图标按钮） */
.trace-actions button.trace-speed-toggle { width: auto; display: inline-flex; align-items: center; gap: 5px; padding: 0 9px; border: 1px solid #e0e6ee; color: #475467; font-size: 11px; }
.trace-actions button.trace-speed-toggle.active { border-color: #c7d7fe; background: #f5f8ff; color: #175cd3; }
.execution-chain-workspace { min-height: 0; flex: 1; display: grid; grid-template-columns: 320px 360px minmax(0, 1fr); overflow: hidden; }
.execution-tree-column { position: relative; min-width: 0; height: 100%; overflow: hidden; }
.execution-tree-column > :last-child { height: 100%; }
.rebuild-notice { position: absolute; z-index: 2; top: 8px; right: 10px; padding: 3px 7px; border-radius: 4px; background: #fff4e8; color: #b54708; font-size: 9px; box-shadow: 0 1px 4px rgb(16 24 40 / 8%); }
.execution-chain-pretrace, .execution-chain-error { min-height: 0; flex: 1; display: grid; place-content: center; justify-items: center; padding: 32px; color: #667085; text-align: center; }
.execution-chain-pretrace strong, .execution-chain-error strong { margin-top: 12px; color: #1d2939; font-size: 14px; }
.execution-chain-pretrace p, .execution-chain-error p { max-width: 520px; margin: 7px 0 16px; font-size: 11px; line-height: 1.7; }
.execution-chain-pretrace button, .execution-chain-error button { padding: 6px 11px; border: 1px solid #d0d5dd; border-radius: 5px; background: #fff; color: #344054; cursor: pointer; font-size: 11px; }
.execution-chain-pretrace button:hover, .execution-chain-error button:hover { border-color: #a4bcfd; background: #f5f8ff; color: var(--color-accent, #4f46e5); }
.execution-chain-pretrace.status-error strong { color: #b42318; }
</style>

<style>
.ai-execution-chain-modal .ant-modal { min-width: 1120px; max-width: 92vw; padding-bottom: 0; }
.ai-execution-chain-modal .ant-modal-content { overflow: hidden; padding: 0; border-radius: 7px; box-shadow: 0 18px 48px rgb(16 24 40 / 18%); }
.ai-execution-chain-modal .ant-modal-header { height: 48px; display: flex; align-items: center; margin: 0; padding: 0 16px; border-bottom: 1px solid #e6eaf0; }
.ai-execution-chain-modal .ant-modal-close { top: 9px; right: 10px; }
.ai-execution-chain-modal .ant-modal-body { padding: 0; }
</style>

