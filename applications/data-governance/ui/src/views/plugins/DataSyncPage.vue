<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { requestOntoPlatoSync } from '@/utils/ontoplatoSyncHandoff.js'

const syncFrame = ref(null)
const fusionSync = true
let activeSyncRead = null

async function relayFusionSyncRead(event) {
  const frame = syncFrame.value
  if (!fusionSync || !isDataSyncPluginRoute() || !frame || event.origin !== location.origin || event.source !== frame.contentWindow) return
  const { type, requestId, operation, page, batchId } = event.data ?? {}
  if (type !== 'datagov:plugin-sync-read' || typeof requestId !== 'string' || !/^[0-9a-f-]{20,80}$/.test(requestId)) return
  if (!(operation === 'list' && Number.isInteger(page) && page >= 1 && page <= 100)
      && !(operation === 'detail' && typeof batchId === 'string' && /^[1-9]\d{0,18}$/.test(batchId) && BigInt(batchId) < 2n ** 63n)) return
  const source = event.source
  const url = frame.src
  const send = (status, data) => {
    if (syncFrame.value === frame && frame.src === url && source === frame.contentWindow) {
      source.postMessage({ type: 'datagov:plugin-sync-result', requestId, status, data }, event.origin)
    }
  }
  if (activeSyncRead) { send(429); return }
  const read = requestOntoPlatoSync(operation, operation === 'list' ? page : batchId)
  activeSyncRead = read
  try { send(200, await read) } catch (error) { send(error.status || 503) }
  finally { if (activeSyncRead === read) activeSyncRead = null }
}
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { usePageContext } from '@/composables/usePageContext'
import api from '@/api'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { resolveRemotePluginEntry } from '@/utils/pluginEntries'
import WorkbenchRightPanel from '@/views/project-workbench/WorkbenchRightPanel.vue'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const aiRuntimeStore = useAiRuntimeStore()
const loading = ref(true)
const error = ref('')
const resolved = ref(null)
const frameLoading = ref(true)
const skeletonVisible = ref(true)
const rightPanelWidth = ref(420)
const resizing = ref(false)
const skeletonTimer = ref(null)
const skeletonStartedAt = ref(0)
const MIN_SKELETON_DURATION_MS = 280

const projectId = computed(() => route.params.projectId)
const numericProjectId = computed(() => Number(projectId.value || 0) || null)
const pluginKey = computed(() => route.params.pluginKey)
const pluginTitle = computed(() => resolved.value?.entry?.label || resolved.value?.plugin?.display_name || t('插件页面'))
const dataSyncPluginKeys = new Set(['project-data-sync', 'remote.data_sync_service'])

function isDataSyncPluginRoute() {
  return [
    pluginKey.value,
    resolved.value?.entry?.key,
    resolved.value?.plugin?.name,
  ].some(key => dataSyncPluginKeys.has(String(key || '')))
}

const aiCollapsed = ref(isDataSyncPluginRoute())
const aiModule = computed(() => {
  const manifestModule = resolved.value?.plugin?.integration?.ai?.module
  if (manifestModule) return manifestModule
  if (dataSyncPluginKeys.has(String(pluginKey.value || ''))) return 'data_sync'
  if (dataSyncPluginKeys.has(String(resolved.value?.plugin?.name || ''))) return 'data_sync'
  return 'general_ai'
})
const showAiPanel = computed(() => !isDataSyncPluginRoute())

function isTargetSystemQuery(query = route.query) {
  const target = Array.isArray(query.sync_tab) ? query.sync_tab[0] : query.sync_tab
  return !!target && target !== 'home'
}

if (isTargetSystemQuery()) {
  aiCollapsed.value = true
}
const conversationOptions = computed(() => {
  const projectConversations = (aiRuntimeStore.workbenchConversationList || [])
    .filter(conversationBelongsToCurrentProject)
    .filter(conversationBelongsToCurrentModule)
  const active = aiRuntimeStore.workbenchConversation
  const rows = active?.conversation_id && conversationBelongsToCurrentProject(active)
    && conversationBelongsToCurrentModule(active)
    && !projectConversations.some(item => item.conversation_id === active.conversation_id)
    ? [active, ...projectConversations]
    : projectConversations
  return rows.map(item => ({
    label: formatConversationOptionLabel(item),
    value: item.conversation_id,
    title: item.title || item.current_summary || item.conversation_id,
    updatedAt: item.last_message_at || item.updated_at || item.created_at,
  }))
})
const activeConversationId = computed(() => {
  const active = aiRuntimeStore.workbenchConversation
  return active?.conversation_id && conversationBelongsToCurrentProject(active) && conversationBelongsToCurrentModule(active)
    ? active.conversation_id
    : undefined
})
const iframeUrl = computed(() => {
  const plugin = resolved.value?.plugin
  const credentialParams = new Set(['tk', 'token', 'access_token', 'accesstoken', 'apikey', 'api_key', 'ticket'])
  // The sync page is part of this application: it has one fixed address and
  // nothing about it comes from the hosted plugin manifest.
  const mount = '/apps/app-datagov-workbench/'
  const position = window.location.pathname.indexOf(mount)
  const syncAppPath = (position < 0 ? '' : window.location.pathname.slice(0, position)) + mount + 'sync/'
  try {
    if (fusionSync && isDataSyncPluginRoute()) {
      // 直接落在「同步任务」：根路径重定向依赖构建开关，旧构建会落成空白。
      const syncUrl = new URL(syncAppPath + 'start', window.location.origin)
      syncUrl.searchParams.set('projectId', projectId.value || '')
      Object.entries(route.query || {}).forEach(([key, value]) => {
        if (credentialParams.has(key.toLowerCase()) || ['hostOrigin', 'projectId', 'project_id'].includes(key)) return
        if (syncUrl.searchParams.has(key) || value === undefined || value === null) return
        if (Array.isArray(value)) value.filter(item => item !== undefined && item !== null).forEach(item => syncUrl.searchParams.append(key, String(item)))
        else syncUrl.searchParams.set(key, String(value))
      })
      return syncUrl.toString()
    }
    const raw = resolved.value?.entry?.entry_url || plugin?.remote?.ui_entry || ''
    if (!raw) return ''
    const url = raw
      .replace(':projectId', encodeURIComponent(projectId.value || ''))
      .replace(':pluginKey', encodeURIComponent(pluginKey.value || ''))
    const parsed = new URL(url, window.location.origin)
    if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) return ''
    if (window.location.protocol === 'https:' && parsed.protocol === 'http:') parsed.protocol = 'https:'
    for (const key of [...parsed.searchParams.keys()]) {
      if (credentialParams.has(key.toLowerCase())) parsed.searchParams.delete(key)
    }
    // Hash routers can carry query parameters too. Preserve the route and discard credentials.
    const hashQueryStart = parsed.hash.indexOf('?')
    if (hashQueryStart >= 0) {
      const hashParams = new URLSearchParams(parsed.hash.slice(hashQueryStart + 1))
      for (const key of [...hashParams.keys()]) {
        if (credentialParams.has(key.toLowerCase())) hashParams.delete(key)
      }
      parsed.hash = parsed.hash.slice(0, hashQueryStart) + (hashParams.size ? '?' + hashParams : '')
    } else if (parsed.hash.includes('=')) {
      const hashParams = new URLSearchParams(parsed.hash.slice(1))
      for (const key of [...hashParams.keys()]) {
        if (credentialParams.has(key.toLowerCase())) hashParams.delete(key)
      }
      parsed.hash = hashParams.toString()
    }
    if (!parsed.searchParams.get('projectId')) parsed.searchParams.set('projectId', projectId.value || '')
    if (!parsed.searchParams.get('hostOrigin')) parsed.searchParams.set('hostOrigin', window.location.origin)
    Object.entries(route.query || {}).forEach(([key, value]) => {
      if (credentialParams.has(key.toLowerCase()) || parsed.searchParams.has(key)) return
      if (Array.isArray(value)) {
        value.filter(item => item !== undefined && item !== null).forEach(item => {
          parsed.searchParams.append(key, String(item))
        })
        return
      }
      if (value !== undefined && value !== null) parsed.searchParams.set(key, String(value))
    })
    return parsed.toString()
  } catch {
    return ''
  }
})
const pluginPending = computed(() => loading.value || (Boolean(iframeUrl.value) && frameLoading.value))
const showPluginSkeleton = computed(() => !error.value && skeletonVisible.value)

usePageContext({
  module: aiModule,
  getProjectId: () => numericProjectId.value,
  getEntityType: () => 'remote_plugin',
  getEntityId: () => String(pluginKey.value || ''),
  getSelection: () => ({
    plugin_key: pluginKey.value,
    plugin_title: pluginTitle.value,
    iframe_url: iframeUrl.value,
  }),
  getRuntimeSummary: () => ({
    plugin_enabled: Boolean(resolved.value?.plugin?.enabled),
    remote_service: resolved.value?.plugin?.remote || {},
  }),
  getSummary: () => showAiPanel.value
    ? t('当前位于「{0}」插件页面，主服务右侧 AI 用于和该插件交互。', [pluginTitle.value])
    : t('当前位于「{0}」插件页面。', [pluginTitle.value]),
})

async function loadEntry() {
  startSkeleton()
  loading.value = true
  frameLoading.value = true
  error.value = ''
  try {
    // Inside the fused application the sync page is local: its address is a
    // constant and the default target bootstrap below is a DataGov write that
    // must not run from a read-only platform panel.
    if (fusionSync && isDataSyncPluginRoute()) {
      resolved.value = {
        entry: { key: 'project-data-sync', label: t('数据同步') },
        plugin: { name: 'remote.data_sync_service' },
      }
      aiCollapsed.value = true
      return
    }
    const match = await resolveRemotePluginEntry(pluginKey.value)
    if (!match) {
      throw new Error(t('插件入口不存在或未启用'))
    }
    resolved.value = match
    if (isDataSyncPluginRoute()) aiCollapsed.value = true
    // 数据同步插件打开时，按「数据同步默认目标系统」补齐项目的默认目标（用户免配地址/账号）。
    // 开关关闭时后端返回 409，这里静默忽略，不影响插件加载。
    if (isDataSyncPluginRoute() && numericProjectId.value) {
      api.smartqaIntegration
        .ensureProjectTarget(numericProjectId.value)
        .catch(() => {})
    }
  } catch (err) {
    error.value = err?.message || t('加载插件入口失败')
    message.error(error.value)
  } finally {
    loading.value = false
  }
}

function handleFrameLoad() {
  frameLoading.value = false
  settleSkeletonWhenReady()
}

function startSkeleton() {
  if (skeletonTimer.value) {
    window.clearTimeout(skeletonTimer.value)
    skeletonTimer.value = null
  }
  skeletonStartedAt.value = Date.now()
  skeletonVisible.value = true
}

function settleSkeletonWhenReady() {
  if (pluginPending.value || error.value) return
  const elapsed = Date.now() - skeletonStartedAt.value
  const wait = Math.max(0, MIN_SKELETON_DURATION_MS - elapsed)
  if (skeletonTimer.value) window.clearTimeout(skeletonTimer.value)
  skeletonTimer.value = window.setTimeout(() => {
    if (!pluginPending.value && !error.value) skeletonVisible.value = false
    skeletonTimer.value = null
  }, wait)
}

async function bootstrapAiPanel() {
  if (!showAiPanel.value) return
  if (!numericProjectId.value) return
  await aiRuntimeStore.fetchWorkbenchConversationList({
    projectId: numericProjectId.value,
    limit: 40,
  }).catch(() => [])
  const active = aiRuntimeStore.workbenchConversation
  const activeMatches = active
    && active.project_id === numericProjectId.value
    && active.module === aiModule.value
  if (!activeMatches) {
    aiRuntimeStore.workbenchConversationId = null
  }
}

function createConversation() {
  return aiRuntimeStore.createNewWorkbenchConversation({
    projectId: numericProjectId.value,
    module: aiModule.value,
    entityType: 'remote_plugin',
    entityId: String(pluginKey.value || ''),
  })
}

/**
 * 插件页 AI 会话框里的「建模画布 / 手动建模」等动作（用户六十六次反馈：
 * "在本体模型页面没有打开的情况下，点击 AI 会话框里面的建模画布按钮，打不开建模画布"）。
 *
 * 根因：`WorkbenchRightPanel` 会把空状态里的动作原样 `emit('modeling-action')` 上来，
 * 三栏壳 `ProjectLayout` 绑了 `@modeling-action="handleShellModelingAction"`，
 * **但插件页这里没绑** ⇒ 事件发出来没人接，点了完全没反应（也不报错，属于静默失败）。
 *
 * 插件页里没有工作台的画布组件，硬开也开不出来；正确做法是**跳回工作台并用它的深链直接打开**：
 * 画布深链是 `?panel=ontology.model&modeling=1`（工作台自己消费，见 ProjectWorkbench 的 `route.query.modeling`）。
 */
function handlePluginModelingAction(action) {
  if (!numericProjectId.value) {
    message.warning(t('缺少项目上下文，无法打开建模画布'))
    return
  }
  const key = String(action || '')
  if (key === 'manual-modeling-canvas') {
    router.push({
      path: `/project/${numericProjectId.value}/workbench`,
      query: { panel: 'ontology.model', modeling: '1' },
    })
    return
  }
  if (key === 'direct-mapping-modeling') {
    // 「按数据来源铺本体」没有深链：先回工作台的本体面板，再让用户从数据来源上打开它
    router.push({ path: `/project/${numericProjectId.value}/workbench`, query: { panel: 'ontology.model' } })
    message.info(t('已回到建模工作台：点「手动建模」打开手动建模画布，或在数据来源上打开「按数据来源铺本体」（插件页里开不了它）'), 4)
    return
  }
  // 其余动作（一键建模 / 实体识别 / 分域 / 关系 / 映射 …）都依赖工作台里的图谱上下文
  router.push({ path: `/project/${numericProjectId.value}/workbench`, query: { panel: 'ontology.model' } })
  message.info(t('这个动作要在建模工作台里执行，已带你回到工作台'), 3)
}

async function switchConversation(conversationId) {
  if (!conversationId) {
    aiRuntimeStore.workbenchConversationId = null
    return
  }
  await aiRuntimeStore.switchWorkbenchConversation(conversationId).catch((err) => {
    message.error(err?.message || t('切换会话失败'))
  })
}

function conversationBelongsToCurrentProject(conversation = {}) {
  const rawProjectId = conversation?.project_id ?? conversation?.projectId ?? null
  return Number(rawProjectId || 0) === Number(numericProjectId.value || 0)
}

function conversationBelongsToCurrentModule(conversation = {}) {
  return String(conversation?.module || '') === String(aiModule.value || 'general_ai')
}

function formatConversationOptionLabel(conversation = {}) {
  const id = String(conversation.conversation_id || '')
  const title = String(conversation.title || '').trim()
  if (title && title !== id && !title.startsWith('conv_')) return title
  const summary = String(conversation.current_summary || conversation.summary || '').trim()
  if (summary) return summary.length > 28 ? `${summary.slice(0, 28)}...` : summary
  const moduleLabel = {
    data_sync: t('数据同步会话'),
    project_workbench: t('项目工作台会话'),
    ontology_modeling: t('治理建模会话'),
    general_ai: t('AI 会话'),
  }[conversation.module] || t('项目 AI 会话')
  return moduleLabel
}

function toggleAiPanel() {
  aiCollapsed.value = !aiCollapsed.value
}

function startResize(event) {
  if (!showAiPanel.value || aiCollapsed.value) return
  resizing.value = true
  const startX = event.clientX
  const startWidth = rightPanelWidth.value
  const handleMove = (moveEvent) => {
    const delta = startX - moveEvent.clientX
    rightPanelWidth.value = Math.max(360, Math.min(560, startWidth + delta))
  }
  const handleUp = () => {
    resizing.value = false
    window.removeEventListener('mousemove', handleMove)
    window.removeEventListener('mouseup', handleUp)
  }
  window.addEventListener('mousemove', handleMove)
  window.addEventListener('mouseup', handleUp)
}

onMounted(loadEntry)
onMounted(() => {
  if (fusionSync) window.addEventListener('message', relayFusionSyncRead)
  bootstrapAiPanel()
})
onUnmounted(() => {
  window.removeEventListener('message', relayFusionSyncRead)
  document.body.classList.remove('remote-plugin-resizing')
  if (skeletonTimer.value) window.clearTimeout(skeletonTimer.value)
})
watch(() => [route.params.pluginKey, route.params.projectId], () => {
  if (isDataSyncPluginRoute()) aiCollapsed.value = true
  loadEntry()
  bootstrapAiPanel()
})

watch(() => route.query.sync_tab, () => {
  if (isTargetSystemQuery()) aiCollapsed.value = true
})

watch(pluginPending, (pending) => {
  if (!pending) settleSkeletonWhenReady()
})
</script>

<template>
  <main
    class="remote-plugin-page"
    :class="{ resizing, 'without-ai': !showAiPanel }"
    :style="{ '--remote-plugin-ai-width': aiCollapsed ? '52px' : `${rightPanelWidth}px` }"
    :data-ai-guide="isDataSyncPluginRoute() ? 'workbench-sync' : undefined"
  >
    <section class="remote-plugin-content">
      <iframe
        v-if="iframeUrl && !error"
        ref="syncFrame"
        class="remote-plugin-frame"
        :class="{ 'is-loading': showPluginSkeleton }"
        :src="iframeUrl"
        :title="pluginTitle"
        allow="clipboard-read; clipboard-write"
        @load="handleFrameLoad"
      />
      <div
        v-if="showPluginSkeleton"
        class="remote-plugin-skeleton"
      >
        <div class="plugin-skeleton-shell">
          <div class="plugin-skeleton-topbar">
            <span class="plugin-skeleton-pill active" />
            <span class="plugin-skeleton-pill" />
            <span class="plugin-skeleton-pill" />
            <span class="plugin-skeleton-action" />
          </div>
          <div class="plugin-skeleton-body">
            <section class="plugin-skeleton-panel plugin-skeleton-panel--wide">
              <span class="plugin-skeleton-line title" />
              <span class="plugin-skeleton-line" />
              <span class="plugin-skeleton-line short" />
              <div class="plugin-skeleton-grid">
                <span />
                <span />
                <span />
                <span />
              </div>
            </section>
            <section class="plugin-skeleton-panel">
              <span class="plugin-skeleton-line title" />
              <span class="plugin-skeleton-line" />
              <span class="plugin-skeleton-line" />
              <span class="plugin-skeleton-line short" />
            </section>
            <section class="plugin-skeleton-panel">
              <span class="plugin-skeleton-line title" />
              <span class="plugin-skeleton-line" />
              <span class="plugin-skeleton-line short" />
              <div class="plugin-skeleton-list">
                <span />
                <span />
                <span />
              </div>
            </section>
          </div>
        </div>
      </div>
      <div
        v-else-if="error"
        class="remote-plugin-state remote-plugin-state--error"
      >
        {{ error }}
      </div>
    </section>

    <div
      v-if="showAiPanel"
      class="remote-plugin-ai-resize"
      @mousedown="startResize"
    />

    <WorkbenchRightPanel
      v-if="showAiPanel"
      class="remote-plugin-ai"
      :ai-collapsed="aiCollapsed"
      :active-conversation-id="activeConversationId || ''"
      :conversation-options="conversationOptions"
      :project-id="numericProjectId || 0"
      :ai-module="aiModule"
      empty-variant="modeling"
      @toggle-right="toggleAiPanel"
      @create-conversation="createConversation"
      @modeling-action="handlePluginModelingAction"
      @switch-conversation="switchConversation"
    />
  </main>
</template>

<style scoped>
.remote-plugin-page {
  width: 100%;
  height: calc(100vh - 56px);
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 6px var(--remote-plugin-ai-width);
  background: #f8fafc;
}

.remote-plugin-page.without-ai {
  grid-template-columns: minmax(0, 1fr);
}

.remote-plugin-content {
  position: relative;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.remote-plugin-frame {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
  background: #fff;
  opacity: 1;
  transition: opacity .18s ease;
}

.remote-plugin-frame.is-loading {
  opacity: 0;
  pointer-events: none;
}

.remote-plugin-ai-resize {
  min-height: 0;
  cursor: col-resize;
  background: #f1f5f9;
  border-left: 1px solid #e2e8f0;
  border-right: 1px solid #e2e8f0;
}

.remote-plugin-ai-resize:hover,
.remote-plugin-page.resizing .remote-plugin-ai-resize {
  background: #e0e7ff;
}

.remote-plugin-ai {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid #e2e8f0;
  background: #ffffff;
  transition: none;
}

.remote-plugin-state {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: #64748b;
  font-size: 14px;
}

.remote-plugin-state--error {
  color: #b91c1c;
}

.remote-plugin-skeleton {
  position: absolute;
  inset: 0;
  z-index: 2;
  padding: 12px 14px 14px;
  background: #f8fafc;
  overflow: hidden;
}

.plugin-skeleton-shell {
  height: 100%;
  min-height: 0;
  display: grid;
  grid-template-rows: 54px minmax(0, 1fr);
  gap: 12px;
}

.plugin-skeleton-topbar,
.plugin-skeleton-panel {
  border: 1px solid rgba(226, 232, 240, 0.92);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 10px 26px rgba(15, 23, 42, 0.035);
}

.plugin-skeleton-topbar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 18px;
}

.plugin-skeleton-pill,
.plugin-skeleton-action,
.plugin-skeleton-line,
.plugin-skeleton-grid span,
.plugin-skeleton-list span {
  position: relative;
  overflow: hidden;
  background: #eef2f7;
}

.plugin-skeleton-pill::after,
.plugin-skeleton-action::after,
.plugin-skeleton-line::after,
.plugin-skeleton-grid span::after,
.plugin-skeleton-list span::after {
  content: '';
  position: absolute;
  inset: 0;
  transform: translateX(-100%);
  background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.72), transparent);
  animation: skeletonShimmer 1.5s ease-in-out infinite;
}

.plugin-skeleton-pill {
  width: 82px;
  height: 28px;
  border-radius: 8px;
}

.plugin-skeleton-pill.active {
  background: #e0e7ff;
}

.plugin-skeleton-action {
  width: 92px;
  height: 30px;
  margin-left: auto;
  border-radius: 8px;
}

.plugin-skeleton-body {
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(260px, 0.72fr);
  grid-template-rows: minmax(180px, 0.52fr) minmax(220px, 0.68fr);
  gap: 12px;
}

.plugin-skeleton-panel {
  min-width: 0;
  min-height: 0;
  display: grid;
  gap: 12px;
  align-content: start;
  padding: 18px;
  overflow: hidden;
}

.plugin-skeleton-panel--wide {
  grid-row: 1 / -1;
}

.plugin-skeleton-line {
  height: 14px;
  border-radius: 999px;
}

.plugin-skeleton-line.title {
  width: 42%;
  height: 18px;
  background: #e0e7ff;
}

.plugin-skeleton-line.short {
  width: 62%;
}

.plugin-skeleton-grid {
  min-height: 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 10px;
}

.plugin-skeleton-grid span {
  min-height: 104px;
  border: 1px solid rgba(226, 232, 240, 0.88);
  border-radius: 10px;
  background: #f8fafc;
}

.plugin-skeleton-list {
  display: grid;
  gap: 10px;
  margin-top: 8px;
}

.plugin-skeleton-list span {
  height: 32px;
  border-radius: 8px;
}

@media (max-width: 980px) {
  .plugin-skeleton-body {
    grid-template-columns: 1fr;
    grid-template-rows: minmax(220px, 1fr) repeat(2, minmax(120px, auto));
  }

  .plugin-skeleton-panel--wide {
    grid-row: auto;
  }
}

@keyframes skeletonShimmer {
  100% {
    transform: translateX(100%);
  }
}
</style>

