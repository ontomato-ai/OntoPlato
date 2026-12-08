<template>
  <div class="ai-chat-panel">
    <ChatView
      :key="composerScopeKey"
      :turns="effectiveTurns"
      :upload-items="effectiveUploadItems"
      :context-refs="store.workbenchContextRefs"
      :mention-resource-suggestions="store.workbenchMentionResourceSuggestions"
      :mention-resource-total="store.workbenchMentionResourceTotal"
      :mention-resource-page-size="store.workbenchMentionResourcePageSize"
      :agent-state="effectiveAgentState"
      :ask-error="resumeError"
      :ask-submitting-id="resumePendingId"
      :sending="effectiveSending"
      :conversation-running="store.workbenchConversationRunning"
      :project-id="projectId"
      :prefill="effectivePrefill"
      :empty-title="emptyTitle"
      :empty-hint="emptyHint"
      :empty-variant="emptyVariant"
      :history-loading="historyLoading"
      :has-earlier-history="store.workbenchHasEarlierHistory"
      :loading-earlier="store.workbenchLoadingEarlier"
      :surface="surface"
      :surface-active="surfaceActive !== false"
      :conversation-id="conversationId"
      :usage-stats="store.workbenchUsageStats"
      :execution-chain-enabled="executionChainEnabled"
      @send="handleSend"
      @queue="handleQueue"
      @steer="handleSteer"
      @stop="handleStop"
      @resume="handleResume"
      @upload-files="handleUploadFiles"
      @remove-upload="handleRemoveUpload"
      @clear-uploads="handleClearUploads"
      @search-mention-resources="handleSearchMentionResources"
      @open-skill-catalog="$emit('openSkillCatalog')"
      @add-context-ref="handleAddContextRef"
      @remove-context-ref="handleRemoveContextRef"
      @model-request-action="handleModelRequestAction"
      @modeling-action="$emit('modelingAction', $event)"
      @auto-send="handleAutoSend"
      @advice-action-selected="handleAdviceActionSelected"
      @composer-draft-change="emit('composerDraftChange', $event)"
      @goal-changed="handleGoalChanged"
      @open-execution-chain="emit('openExecutionChain')"
      @load-earlier="handleLoadEarlier"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import ChatView from './ChatView.vue'
import { t } from '@/i18n'

const props = withDefaults(defineProps<{
  projectId?: number | null
  conversationId?: string | null
  module?: string
  emptyTitle?: string
  emptyHint?: string
  emptyVariant?: 'modeling' | 'sync' | null
  pageContext?: Record<string, any> | null
  surface?: 'default' | 'side-panel'
  surfaceActive?: boolean
  /**
   * 宿主是否提供 AI 执行链弹框。默认 true（项目工作台）；全局悬浮工作台没有该弹框，
   * 传 false 让底部用量统计条退化成纯读数，而不是留一个点了没反应的死控件。
   *
   * 必须走 withDefaults：布尔类型的声明式 prop 在父组件不传时会被 Vue 强制成
   * `false`（Boolean casting），靠 `props.x !== false` 兜底会永远拿到 false。
   */
  executionChainEnabled?: boolean
}>(), {
  executionChainEnabled: true,
})
const store = useAiRuntimeStore()
const resumeError = ref<{ requestId: string; message: string } | null>(null)
const resumePendingId = ref('')
const emit = defineEmits<{
  (event: 'modelingAction', action: string): void
  (event: 'modelRequestAction', payload: { action: Record<string, any>; item: any }): void
  (event: 'composerDraftChange', value: string): void
  (event: 'openSkillCatalog'): void
  (event: 'openExecutionChain'): void
}>()

const effectiveTurns = computed(() => props.conversationId ? store.workbenchTurnSections : [])
/**
 * 历史会话加载中（用户 2026-09-25）：点历史会话后要显示"加载历史中"，
 * 而不是先闪一个空白占位页；空白页只在开启/新对话这类确实没有历史时出现。
 * 判据＝有会话 id + 详情在拉取 + 当前还没有任何轮次。
 */
const historyLoading = computed(() => (
  Boolean(props.conversationId)
  && store.loadingDetail
  && !effectiveTurns.value.length
))
const effectiveUploadItems = computed(() => store.workbenchUploadItems)
const effectiveAgentState = computed(() => props.conversationId ? store.workbenchAgentState : null)
const effectiveSending = computed(() => props.conversationId ? store.currentWorkbenchSending : false)
const effectivePageContext = computed(() => props.pageContext || store.currentPageContext || null)
const effectiveProjectId = computed(() => props.projectId ?? effectivePageContext.value?.projectId ?? null)
const composerScopeKey = computed(() => `${effectiveProjectId.value || 'global'}:${props.conversationId || 'draft'}`)
const effectivePrefill = computed(() => store.getWorkbenchInputPrefill(effectiveProjectId.value, props.conversationId))

watch(() => props.conversationId, () => {
  resumeError.value = null
  resumePendingId.value = ''
})

watch(() => props.pageContext, (context) => {
  if (context) store.setPageContext(context as any)
}, { immediate: true, deep: true })

async function handleSend(content: string) {
  // 用户 2026-10-15（纠正）：**不选项目也应该能和 AI 对话** ——
  // 我上一版在这里加了"请先创建或选择一个项目"并 return，等于把无项目对话封住了，**方向错了，已撤掉**。
  // 无项目时正常走 `sendWorkbenchMessage`（projectId 传 undefined ⇒ 接口层本就会剥掉空/0 的 project_id，
  // 见 `api/index.js::createConversation` 的注释），由后端创建"无项目"会话。
  // 若整条链路真的发不出去（用户报"没反应"），原因在下面这条链路上，要修的是"让它能发"，不是拦住它。
  if (props.pageContext) store.setPageContext(props.pageContext as any)
  const prefillExecutionContext = store.consumeWorkbenchPrefillExecutionContext(props.projectId, props.conversationId)
  store.clearWorkbenchInputPrefill()
  const moduleName = prefillExecutionContext.module || props.module || effectivePageContext.value?.module || 'general_ai'
  await store.sendWorkbenchMessage({
    projectId: props.projectId ?? undefined,
    content,
    contextRefs: store.workbenchContextRefs,
    module: moduleName,
    executionContext: {
      ...store.buildPageExecutionContextEvidence(moduleName),
      ...prefillExecutionContext,
    },
  })
}

async function handleQueue(content: string) {
  if (!props.conversationId) return
  const moduleName = props.module || effectivePageContext.value?.module || 'general_ai'
  await store.enqueueWorkbenchMessage({
    conversationId: props.conversationId,
    content,
    executionContext: store.buildPageExecutionContextEvidence(moduleName),
  })
}

async function handleSteer(payload: { queueItemId: string; content: string; executionContext: Record<string, any> | null }) {
  if (!props.conversationId) return
  await store.steerWorkbenchQueueItem({
    conversationId: props.conversationId,
    queueItemId: payload.queueItemId,
    content: payload.content,
    executionContext: payload.executionContext,
  })
}

function handleAdviceActionSelected(action: Record<string, any> = {}) {  const prompt = String(action.prompt || '').trim()
  if (!prompt) return
  const entryAction = String(action.entry_action || '').trim()
  const params = action.params && typeof action.params === 'object' ? action.params : {}
  store.prefillWorkbenchInput(prompt, {
    source: 'project_next_step_advice',
    module: String(action.module || props.module || 'project_workbench'),
    requested_capability: String(action.action_key || '').trim(),
    ...(entryAction ? { action: entryAction } : {}),
    params,
  })
}

// 空白工作台快捷入口里的「直接发送式」动作（如「建模业务需求访谈」）：
// 点击后不经输入框，直接以引导词起一条会话。复用 handleSend 的发送链路，
// 只是把执行上下文替换为动作声明的 module/action_key。
async function handleAutoSend(action: Record<string, any> = {}) {
  const prompt = String(action.prompt || '').trim()
  if (!prompt) return
  const moduleName = String(action.module || props.module || effectivePageContext.value?.module || 'general_ai')
  const projectId = props.projectId ?? effectivePageContext.value?.projectId ?? null
  await store.sendWorkbenchMessage({
    projectId: projectId ?? undefined,
    content: prompt,
    contextRefs: store.workbenchContextRefs,
    module: moduleName,
    executionContext: {
      ...store.buildPageExecutionContextEvidence(moduleName),
      source: 'workspace_empty_action',
      module: moduleName,
      action: String(action.action_key || '').trim(),
      requested_capability: String(action.action_key || '').trim(),
      params: action.params && typeof action.params === 'object' ? action.params : {},
    },
  })
}

function handleUploadFiles(files: File[]) {
  store.queueWorkbenchFiles(files)
}

function handleRemoveUpload(id: string) {
  store.removeQueuedWorkbenchFile(id)
}

/** 批量移除待发送文件（用户 2026-10-16：上传几百个文件后要能一键清空队列）。 */
function handleClearUploads() {
  const removed = store.clearQueuedWorkbenchFiles()
  if (removed > 0) message.success(t('已移除 {0} 个待发送文件', [removed]))
}

const MENTION_RESOURCE_TYPES = [
  'datasource', 'ontology_object', 'ontology_attribute', 'ontology_relationship',
  'knowledge_object', 'knowledge_term', 'knowledge_rule', 'knowledge_relation', 'knowledge_flow',
  'source_material', 'mapping_rule', 'business_question', 'analytics_semantic', 'file', 'artifact',
]

function handleSearchMentionResources(payload: {
  query?: string
  trigger?: string
  page?: number
  page_size?: number
  resource_types?: string[]
}) {
  const trigger = payload?.trigger || '@'
  const isSkill = trigger === 'skill'
  store.searchWorkbenchContextResources({
    projectId: props.projectId ?? effectivePageContext.value?.projectId ?? null,
    query: payload?.query || '',
    module: props.module || effectivePageContext.value?.module || 'general_ai',
    resourceTypes: isSkill ? ['skill'] : (payload?.resource_types || MENTION_RESOURCE_TYPES),
    page: isSkill ? undefined : payload?.page,
    pageSize: isSkill ? undefined : (payload?.page_size ?? 10),
  })
}

function handleAddContextRef(resource: Record<string, any>) {
  store.addWorkbenchContextRef(resource)
}

function handleRemoveContextRef(key: string) {
  store.removeWorkbenchContextRef(key)
}

function handleStop() {
  store.stopWorkbenchStreaming()
}

async function handleResume(payload: Record<string, any>) {
  resumeError.value = null
  const requestId = resumeRequestIdentity(payload)
  resumePendingId.value = requestId
  const rawFiles = (payload && Array.isArray(payload.files)) ? payload.files : []
  // 移除不可序列化的 File 对象，仅保留结构化载荷给后端
  if (payload && 'files' in payload) delete payload.files
  let attachments: any[] = []
  if (rawFiles.length) {
    try {
      attachments = await store.uploadResumeAttachments(
        String(store.workbenchConversationId || props.conversationId || ''),
        props.projectId ?? null,
        rawFiles,
      )
    } catch (err: any) {
      resumeError.value = {
        requestId: resumeRequestIdentity(payload),
        message: String(err?.message || store.error || t('附件上传失败，请重试')).trim(),
      }
      resumePendingId.value = ''
      return
    }
  }
  try {
    const resumePayload: Record<string, any> = { ...payload }
    if (attachments.length) resumePayload.attachments = attachments
    await store.resumeWorkbenchConversation(resumePayload)
  } catch (error: any) {
    resumeError.value = {
      requestId: resumeRequestIdentity(payload),
      message: String(error?.message || store.error || t('提交回复失败，请重试')).trim(),
    }
  } finally {
    if (resumePendingId.value === requestId) resumePendingId.value = ''
  }
}

function resumeRequestIdentity(payload: Record<string, any> = {}) {
  return String(
    payload.ask_request_id
    || payload.request_id
    || payload.interrupt_id
    || payload.source_message_id
    || '',
  ).trim()
}

// 目标栏改动会话目标后，后端会把这次变更记进对话流；重载会话详情让新条目立刻出现。
// 只取详情（不重放事件）：目标变更不产生 runtime 事件，事件流没有变化。
async function handleGoalChanged() {
  if (!props.conversationId) return
  try {
    await store.fetchWorkbenchConversation(props.conversationId, { replayEvents: false })
  } catch (error: any) {
    message.error(error?.message || store.error || t('目标已更新，但刷新对话流失败'))
  }
}

/**
 * 「加载更早」（长会话分页，2026-09-30）：去 store 往前翻一页历史。
 * 滚动位置的保持由 ChatView 自己在翻页前后做锚定，这里只负责取数。
 */
async function handleLoadEarlier() {
  if (!props.conversationId) return
  try {
    await store.loadEarlierWorkbenchHistory(props.conversationId)
  } catch (error: any) {
    message.error(error?.message || t('加载更早的记录失败'))
  }
}

async function handleModelRequestAction(payload: { action?: Record<string, any>; item?: any }) {
  const action = payload?.action || {}
  if (action.key !== 'retry') {
    emit('modelRequestAction', payload as { action: Record<string, any>; item: any })
    return
  }
  const sourceMessageId = String(
    action.source_message_id
    || payload?.item?.raw?.parent_message_id
    || payload?.item?.raw?.source_message_id
    || '',
  ).trim()
  try {
    // 注意：不要再叫 payload——会遮蔽函数参数，整段提示逻辑拿不到响应（2026-09-30 自测踩到）。
    const retryResult = await store.retryWorkbenchModelRequest({
      conversationId: props.conversationId,
      sourceMessageId,
    })
    // 如实告诉用户这次是"接着上次继续"还是"只能整轮重跑"（用户 2026-09-30）。
    if (retryResult && retryResult.continued_from_checkpoint === true) {
      message.success(t('已接着上次的进度继续执行（不会重新盘点）'))
    } else if (retryResult && retryResult.continued_from_checkpoint === false) {
      message.info(t('上次执行状态不可用，本轮已重新执行'))
    }
  } catch (error: any) {
    message.error(error?.message || store.error || t('重新请求模型失败'))
  }
}

defineExpose({ sendMessage: handleSend, stopStreaming: handleStop })
</script>

<style scoped>
.ai-chat-panel { flex: 1; min-width: 0; min-height: 0; display: flex; overflow: hidden; }
</style>
