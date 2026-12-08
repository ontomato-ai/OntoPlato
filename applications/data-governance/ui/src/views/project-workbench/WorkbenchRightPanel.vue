<template>
  <aside
    class="ai-shell"
    :class="{
      collapsed: aiCollapsed,
      'compact-ai': compactAi && !aiCollapsed,
      'primary-conversation': primaryConversation,
      'position-left': aiPanelPosition === 'left',
    }"
    data-onboarding="ai-panel"
    data-ai-guide="ai-panel"
  >
    <template v-if="aiCollapsed">
      <div class="ai-collapse-trigger">
        <a-tooltip
          placement="left"
          :title="expandPanelLabel"
        >
          <button
            class="panel-icon-btn ai-collapse"
            type="button"
            :aria-label="expandPanelLabel"
            @click="emit('toggle-right')"
          >
            <RightOutlined v-if="aiPanelPosition === 'left'" />
            <LeftOutlined v-else />
          </button>
        </a-tooltip>
        <span class="ai-collapsed-label">{{ $t('AI助手') }}</span>
      </div>
    </template>
    <div
      v-show="!aiCollapsed"
      class="ai-conversation-surface"
    >
        <header class="ai-head">
          <div class="ai-head-main">
            <!-- 区块标题（NPC 头像 + 「AI工作台」）已去掉：标题位直接显示**当前会话标题**。
                 原「收起/切左右」按钮也随之移除——中栏由三栏壳统一控制（方案 §10.1/§10.4）。 -->
            <div class="ai-head-session-row">
              <div class="ai-title-block">
                <div class="ai-title-primary">
                  <!-- 用户 2026-09-30：**去掉标题前的「等待确认」黄点徽标**（原来这里是闪烁黄点 + 计数）——
                       该信号在左栏会话列表已有，这里重复且显吵；按"简单化"口径只保留左栏那一处。
                       顶部下拉选择会话也早已去掉（会话切换统一由左栏会话列表承担，方案 §10.4）。 -->
                  <input
                    v-if="editingTitle"
                    ref="renameInputRef"
                    v-model="titleDraft"
                    class="conversation-title-input"
                    maxlength="60"
                    @keydown.enter.prevent="saveConversationTitle"
                    @keydown.esc.prevent="cancelConversationTitleEdit"
                    @blur="saveConversationTitle"
                  >
                  <strong v-else>{{ activeConversationTitle }}</strong>
                  <a-tooltip
                    v-if="!editingTitle"
                    :title="editTitleTooltip"
                  >
                    <button
                      class="title-edit-btn"
                      :class="{ disabled: !canEditConversationTitle }"
                      type="button"
                      :aria-label="$t('编辑会话标题')"
                      :aria-disabled="!canEditConversationTitle"
                      @click="startConversationTitleEdit"
                    >
                      <EditOutlined />
                    </button>
                  </a-tooltip>
                  <a-tooltip
                    :title="copyConversationIdTooltip"
                  >
                    <button
                      class="title-copy-btn"
                      :class="{ disabled: !hasPersistedConversationId }"
                      type="button"
                      :aria-label="$t('复制会话 ID')"
                      :aria-disabled="!hasPersistedConversationId"
                      @click="copyConversationId"
                    >
                      <CopyOutlined />
                    </button>
                  </a-tooltip>
                  <!-- 用户 2026-09-30：这里的「查看执行链」入口已移除 —— AI 对话框底部已有同一入口（用户要求去重）。
                       弹框与执行链索引逻辑保留，仍由底部入口 @open-execution-chain 触发。 -->
                </div>
              </div>
              <div class="ai-head-actions">
                <!-- 顶部右侧留给三栏壳的「右栏收起/展开」按钮（用户 2026-09-25）。
                     DSH 的收起/展开语义：展开态在面板自己的一侧收起、收起态用镜像图标从会话头部拉出。 -->
                <slot name="header-actions" />
              </div>
            </div>
          </div>
        </header>
        <!-- 用户 2026-09-30：**没有子 Agent 时不显示「对话」TAB**。
             注意只隐藏**导航条**，不隐藏整个 a-tabs —— 内容在 a-tab-pane 里，
             直接隐藏组件会让对话区整体消失。 -->
        <div
          class="ai-agent-tab-row"
          :class="{ 'is-single': visibleAgentTabs.length <= 1 }"
        >
          <a-tabs
            class="ai-agent-tabs"
            :active-key="activeAgentKey"
            size="small"
            @change="handleAgentTabChange"
          >
            <!-- 只给 #tab 插槽、不再传 :tab 字符串：ant-design-vue 的 parseTabList 里
                 `const { tab = slots.tab } = props` —— 一旦传了 tab 属性，插槽就被忽略，
                 状态点/收起按钮会整块不渲染（绿点"存在但看不见"的真实原因）。 -->
            <a-tab-pane
              v-for="agent in visibleAgentTabs"
              :key="agent.key"
            >
              <template #tab>
                <span class="ai-agent-tab-inner">
                  <!-- 「对话」（主 Agent）不显示状态点（用户 2026-09-25）：
                       它的绿/黄脉冲对用户没有信息量，反而抢视线；子 Agent 的运行状态点保留。 -->
                  <span
                    v-if="agent.key !== 'primary'"
                    class="ai-agent-status"
                    :class="`status-${agent.status}`"
                    :title="agentStatusLabel(agent.status)"
                    :aria-label="agentStatusLabel(agent.status)"
                  />
                  <span class="ai-agent-label">{{ agent.label }}</span>
                  <span
                    v-if="agent.unread"
                    class="ai-agent-unread"
                    :aria-label="$t('有未读更新')"
                  />
                  <button
                    v-if="canCloseAgentTab(agent)"
                    type="button"
                    class="ai-agent-collapse"
                    :aria-label="$t('关闭 \u007b0\u007d 的标签页', [agent.label])"
                    :title="$t('关闭 \u007b0\u007d 的标签页（可从右侧「⋯」再次打开）', [agent.label])"
                    @click.stop="collapseAgentTab(agent)"
                  >×</button>
                </span>
              </template>
            </a-tab-pane>
          </a-tabs>
          <!-- 子 Agent 默认都收在这里：点开才成为 tab；按钮上带运行中绿点，避免
               「有 Agent 在跑」这件事被收进菜单后彻底看不见 -->
          <a-dropdown v-if="collapsedAgentTabs.length" placement="bottomRight" trigger="click">
            <button
              type="button"
              class="ai-agent-more"
              :class="{ 'has-running': collapsedAgentSummary.running > 0 }"
              :aria-label="$t('子 Agent（\u007b0\u007d，运行中 \u007b1\u007d）', [collapsedAgentSummary.total, collapsedAgentSummary.running])"
              :title="collapsedAgentSummary.running
                ? $t('已收起 \u007b0\u007d 个子 Agent，其中 \u007b1\u007d 个正在运行', [collapsedAgentSummary.total, collapsedAgentSummary.running])
                : $t('已收起 \u007b0\u007d 个子 Agent，点击可打开', [collapsedAgentSummary.total])"
            >
              <span class="ai-agent-more-glyph">⋯</span>
              <span
                v-if="collapsedAgentSummary.running > 0"
                class="ai-agent-more-running"
                aria-hidden="true"
              />
              <span class="ai-agent-more-count">{{ collapsedAgentSummary.total }}</span>
            </button>
            <template #overlay>
              <a-menu @click="handleCollapsedAgentMenuClick">
                <a-menu-item
                  v-for="agent in collapsedAgentTabs"
                  :key="agent.key"
                >
                  <span class="ai-agent-more-item">
                    <span
                      class="ai-agent-status"
                      :class="`status-${agent.status}`"
                      aria-hidden="true"
                    />
                    <span class="ai-agent-more-label">{{ agent.label }}</span>
                    <span class="ai-agent-more-hint">{{ agentStatusLabel(agent.status) }}</span>
                  </span>
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </div>
        <div
          class="ai-chat-body"
        >
          <AiChatPanel
            v-if="activeAgent.role === 'primary'"
            :project-id="projectId"
            :conversation-id="activeConversationId"
            :module="aiModule"
            :empty-variant="resolvedEmptyVariant"
            :page-context="pageContext"
            :surface-active="!aiCollapsed"
            surface="side-panel"
            @model-request-action="handleModelRequestAction"
            @composer-draft-change="handleComposerDraftChange"
            @open-skill-catalog="skillCatalogOpen = true"
            @open-execution-chain="openExecutionChain"
            @modeling-action="(...args) => emit('modeling-action', ...args)"
          />
          <AgentActivityView
            v-else
            :agent="activeAgent"
            :execution-chain="executionChain"
            :loading="executionChainDetailLoading"
          />
        </div>
        <!-- 输入框下方的工具条（方案 §10.4）：技能入口常驻在这里。
             「专家」与「模型档」**暂不渲染**——前者待 §6 的 Agent 装配落地，
             后者待 §9 的模型档落地；在那之前摆上来就是"看着能选、其实没接线"的死控件
             （方案 §3.2 降级原则：宁可先不做，也不要让用户以为它能做）。 -->
    </div>
    <SkillCatalogModal
      v-model:open="skillCatalogOpen"
      :project-id="projectId"
    />
    <AiExecutionChainModal
      v-model:open="executionChainOpen"
      :project-id="projectId"
      :root-trace-id="executionRootTraceId"
      :index-status="executionChainIndexState"
      :index-error="executionChainIndexError"
      @retry-index="retryExecutionChainIndex"
    />
  </aside>
</template>

<script setup>
import {
  ApartmentOutlined,
  AppstoreOutlined,
  CalendarOutlined,
  CopyOutlined,
  DownOutlined,
  EditOutlined,
  LeftOutlined,
  PlusOutlined,
  RightOutlined,
  SwapOutlined,
} from '@ant-design/icons-vue'
import { formatAppDateTime, parseAppTimestamp } from '@/utils/time.js'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import AiChatPanel from '@/components/ai/AiChatPanel.vue'
import AgentActivityView from '@/components/ai/AgentActivityView.vue'
import AiExecutionChainModal from '@/components/ai/AiExecutionChainModal.vue'
import SkillCatalogModal from '@/components/ai/SkillCatalogModal.vue'
import { aiExecutionChain } from '@/api'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { useAuthzStore } from '@/stores/authz'
import { useUserStore } from '@/stores/user'
import {
  agentStatusLabel,
  canCloseAgentTab,
  isAgentStatusRunning,
  mergeConversationAgentTabs,
  mergePendingAgentTab,
  splitAgentTabsByOpened,
  summarizeHiddenAgentTabs,
} from '@/utils/agentTabs.js'
import {
  conversationGoalPhaseLabel,
  conversationStatusIndicator,
} from '@/stores/ai-runtime-helpers'
import { createTrailingRefreshCoordinator } from '@/utils/trailingRefreshCoordinator.js'
import { t } from '@/i18n'

const props = defineProps({
  aiCollapsed: { type: Boolean, default: false },
  activeConversationId: { type: String, default: '' },
  conversationOptions: { type: Array, default: () => [] },
  aiAgentState: { type: Object, default: null },
  projectId: { type: Number, default: 0 },
  compactAi: { type: Boolean, default: false },
  primaryConversation: { type: Boolean, default: false },
  aiPanelPosition: { type: String, default: 'right' },
  aiModule: { type: String, default: 'project_workbench' },
  pageContext: { type: Object, default: null },
  emptyVariant: { type: String, default: '' },
  modelingPlanContext: { type: Object, default: () => ({}) },
  /**
   * 作为项目内三栏壳的"中栏"使用时置 true（方案 §10.1）：
   * 中栏不可关闭、也没有左右切换语义，因此隐藏"收起 / 切到左/右"这两个按钮。
   */
  hidePanelChrome: { type: Boolean, default: false },
})

const aiRuntimeStore = useAiRuntimeStore()
const authzStore = useAuthzStore()
const userStore = useUserStore()
const editingTitle = ref(false)
const titleDraft = ref('')
const renameInputRef = ref(null)
const currentComposerDraft = ref('')
const skillCatalogOpen = ref(false)
const executionChainOpen = ref(false)
const executionChainIndex = ref(null)
const executionChain = ref(null)
const executionChainIndexLoading = ref(false)
const executionChainIndexState = ref('idle')
const executionChainIndexError = ref('')
const selectedExecutionRootTraceId = ref('')
let executionChainIndexRequestVersion = 0
const executionChainDetailLoading = ref(false)
let executionChainDetailRequestVersion = 0
const executionChainIndexRefresh = createTrailingRefreshCoordinator(refreshExecutionChainIndex)
const executionChainDetailRefresh = createTrailingRefreshCoordinator(refreshExecutionChainDetail)
const executionChainPollTimer = ref(null)
const autoFollowedAgentKey = ref('')
const manualAgentSelection = ref(false)
const expandPanelLabel = computed(() => props.primaryConversation ? t('展开会话区域') : t('展开右侧面板'))
const collapsePanelLabel = computed(() => props.primaryConversation ? t('收起会话区域') : t('收起右侧面板'))
const showSessionSwitcher = computed(() => props.conversationOptions.length > 0 || !props.compactAi)
const resolvedEmptyVariant = computed(() => props.emptyVariant || (props.compactAi ? 'sync' : 'modeling'))
const canManageScheduledTasks = computed(() => (
  userStore.isSuperuser
  || authzStore.hasProjectPermission(props.projectId, 'project.ai_schedule.manage')
))
const activeAgentKey = ref('primary')
const latestExecutionChainItem = computed(() => {
  const items = Array.isArray(executionChainIndex.value?.items) ? executionChainIndex.value.items : []
  return items[0] || null
})
const latestExecutionRootTraceId = computed(() => String(
  latestExecutionChainItem.value?.trace?.root_trace_id || '',
))
const executionRootTraceId = computed(() => String(
  selectedExecutionRootTraceId.value
    || latestExecutionRootTraceId.value
    || executionChain.value?.trace?.root_trace_id
    || '',
))
const executionChainTooltip = computed(() => ({
  loading: t('正在获取执行链'),
  empty: t('当前会话暂无执行记录'),
  error: t('执行链加载失败，点击重试'),
}[executionChainIndexState.value] || t('查看执行链')))
const fallbackPrimaryAgent = computed(() => normalizeAgentTab({
  agent_run_id: 'primary',
  agent_key: 'primary_harness',
  agent_role: 'primary',
  display_name: t('对话'),
  status: props.aiAgentState?.runtime_status,
  can_receive_user_input: true,
}))
const pendingQualityAgent = computed(() => {
  const status = String(props.aiAgentState?.quality_activity_status || '').toLowerCase()
  const runtimeStatus = String(
    props.aiAgentState?.runtime_status || props.aiAgentState?.status || '',
  ).toLowerCase()
  if (status !== 'running' || !isRuntimeRunningStatus(runtimeStatus)) return null
  return normalizeAgentTab({
    agent_key: 'quality_agent',
    agent_role: 'quality',
    display_name: t('质检 Agent'),
    status: 'running',
    can_receive_user_input: false,
    execution_root_trace_id: latestExecutionRootTraceId.value,
  })
})
const allAgentTabs = computed(() => {
  const detailAgents = Array.isArray(executionChain.value?.agents) ? executionChain.value.agents : []
  const agents = mergeConversationAgentTabs(
    detailAgents,
    executionChainIndex.value?.items,
    executionRootTraceId.value,
    executionChain.value?.trace?.root_trace_id || '',
  )
  const normalized = mergePendingAgentTab(
    agents.map((agent) => normalizeAgentTab(agent)).filter(Boolean),
    pendingQualityAgent.value,
    latestExecutionRootTraceId.value,
  )
  const ordered = sortAgentTabs(normalized)
  if (ordered.some((agent) => agent.role === 'primary')) return ordered
  return [fallbackPrimaryAgent.value, ...ordered]
})
// 已打开（显示为 tab）的子 Agent：按会话分别记住，默认**一个都不打开**——子 Agent
// 一律先收在「⋯」里，点谁谁才出现。只记 key，状态永远以执行链实时数据为准。
const openedAgentKeysByConversation = reactive({})
const openedAgentKeys = computed(() => {
  const conversationId = String(props.activeConversationId || 'draft')
  return openedAgentKeysByConversation[conversationId] || new Set()
})
const agentTabSplit = computed(() => splitAgentTabsByOpened(
  allAgentTabs.value,
  openedAgentKeys.value,
))
const visibleAgentTabs = computed(() => agentTabSplit.value.visible)
// 收在「⋯」里的子 Agent：默认全部在这里，点开才成为 tab。
const collapsedAgentTabs = computed(() => agentTabSplit.value.hidden)
const collapsedAgentSummary = computed(() => summarizeHiddenAgentTabs(collapsedAgentTabs.value))
const activeAgent = computed(() => {
  if (activeAgentKey.value === 'primary') {
    return visibleAgentTabs.value.find((agent) => agent.role === 'primary') || fallbackPrimaryAgent.value
  }
  return visibleAgentTabs.value.find((agent) => agent.key === activeAgentKey.value) || fallbackPrimaryAgent.value
})
const runningChildAgent = computed(() => visibleAgentTabs.value.find((agent) => (
  agent.role !== 'primary' && agent.status === 'running'
)) || null)
const conversationRuntimeRunning = computed(() => {
  const status = String(props.aiAgentState?.runtime_status || props.aiAgentState?.status || '').toLowerCase()
  return isRuntimeRunningStatus(status)
})
const EMPTY_CONVERSATION_VALUE = '__empty_conversation__'
const DRAFT_CONVERSATION_VALUE = '__draft_conversation__'
const isDraftConversationId = computed(() => String(props.activeConversationId || '').startsWith('draft_'))
const selectedConversationValue = computed(() => {
  if (isDraftConversationId.value) return DRAFT_CONVERSATION_VALUE
  return props.activeConversationId || EMPTY_CONVERSATION_VALUE
})
const hasPersistedConversationId = computed(() => Boolean(props.activeConversationId && !isDraftConversationId.value))
const activeConversationOption = computed(() => (props.conversationOptions || []).find(item => item.value === props.activeConversationId) || null)
const activeConversationTitle = computed(() => {
  if (isDraftConversationId.value) return t('新会话')
  if (!props.activeConversationId) return t('新会话')
  return normalizeConversationTitle(activeConversationOption.value?.label, activeConversationOption.value?.title)
})
const canEditConversationTitle = computed(() => Boolean(props.activeConversationId && !isDraftConversationId.value))
const editTitleTooltip = computed(() => canEditConversationTitle.value ? t('编辑会话标题') : t('发送第一条消息后可编辑标题'))
const copyConversationIdTooltip = computed(() => hasPersistedConversationId.value ? t('复制会话 ID') : t('发送第一条消息后可复制会话 ID'))
const conversationSelectOptions = computed(() => [
  {
    value: EMPTY_CONVERSATION_VALUE,
    triggerLabel: t('新会话'),
    title: t('新会话'),
    meta: t('开始新的 AI 对话，不绑定历史会话'),
  },
  ...(isDraftConversationId.value ? [{
    value: DRAFT_CONVERSATION_VALUE,
    triggerLabel: t('新会话'),
    title: t('当前新会话'),
    meta: t('发送第一条消息后自动创建会话'),
  }] : []),
  ...(props.conversationOptions || []).map(item => {
    const title = normalizeConversationTitle(item.label, item.title)
    const updatedAt = item.updatedAt || item.updated_at || item.lastMessageAt || item.last_message_at || item.createdAt || item.created_at
    return {
      ...item,
      triggerLabel: title,
      title,
      meta: formatConversationTime(updatedAt) || item.value || t('暂无更新时间'),
    }
  }),
])

function isConversationIdLike(value) {
  return /^(conv|draft)_[a-z0-9]+$/i.test(String(value || '').trim())
}

function normalizeConversationTitle(...candidates) {
  for (const candidate of candidates) {
    const title = String(candidate || '').trim()
    if (title && !isConversationIdLike(title)) return title
  }
  return t('未命名会话')
}

function formatConversationTime(value) {
  if (!value) return ''
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return String(value)
  const diffMs = Date.now() - timestamp
  const minuteMs = 60 * 1000
  const hourMs = 60 * minuteMs
  const dayMs = 24 * hourMs
  if (diffMs >= 0 && diffMs < minuteMs) return t('刚刚更新')
  if (diffMs >= 0 && diffMs < hourMs) return t('{0} 分钟前更新', [Math.floor(diffMs / minuteMs)])
  if (diffMs >= 0 && diffMs < dayMs) return t('{0} 小时前更新', [Math.floor(diffMs / hourMs)])
  return formatAppDateTime(value, {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

// ── 会话「等待确认」提醒：下拉框外的角标 + 浏览器通知 ─────────────────────
// 需求：右上角对话下拉框只有展开才看得到哪个会话在等待确认，外面看不到；
// 现在外面加一个角标，并在有会话进入「等待确认」时弹浏览器通知。
const conversationAttention = computed(() => {
  const items = Array.isArray(props.conversationOptions) ? props.conversationOptions : []
  const activeId = props.activeConversationId || ''
  let waitingCount = 0
  for (const item of items) {
    if (String(item.value || item.conversation_id || '') === activeId) continue
    if (conversationStatusIndicator(item).key === 'waiting') waitingCount += 1
  }
  return { waitingCount }
})

// 浏览器通知：只对「非当前会话」在会话期间发生的等待确认转换提醒
const conversationStatusSnapshot = new Map()
const notifiedWaitingIds = new Set()
let browserNotifyPermission = typeof Notification !== 'undefined' ? Notification.permission : 'denied'

function ensureBrowserNotifyPermission() {
  if (typeof Notification === 'undefined' || browserNotifyPermission !== 'default') return
  Notification.requestPermission()
    .then(permission => { browserNotifyPermission = permission })
    .catch(() => {})
}

function notifyConversationWaiting(title) {
  if (typeof Notification === 'undefined' || browserNotifyPermission !== 'granted') return
  try {
    const notification = new Notification(t('AI 工作台 · 待确认'), {
      body: `「${title}」正在等待你的确认`,
      tag: 'datagov-ai-waiting',
    })
    notification.onclick = () => { window.focus(); notification.close() }
  } catch { /* 通知不可用时静默 */ }
}

function syncConversationWaiting() {
  const items = Array.isArray(props.conversationOptions) ? props.conversationOptions : []
  const activeId = props.activeConversationId || ''
  const seenIds = new Set()
  for (const item of items) {
    const id = String(item.value || item.conversation_id || '')
    if (!id) continue
    seenIds.add(id)
    const key = conversationStatusIndicator(item).key
    const prev = conversationStatusSnapshot.get(id)
    conversationStatusSnapshot.set(id, key)
    // 首次见到的会话（如页面加载时已存在的等待态）只记录不提醒；
    // 只有「已见过的会话」从其它状态转入等待确认时才提醒，避免打开页面就轰炸。
    if (prev === undefined) continue
    if (key === 'waiting' && prev !== 'waiting' && id !== activeId && !notifiedWaitingIds.has(id)) {
      notifiedWaitingIds.add(id)
      notifyConversationWaiting(item.title || item.label || t('会话'))
    } else if (key !== 'waiting' && prev === 'waiting') {
      // 会话离开「等待确认」，允许它下次再进入时重新提醒
      notifiedWaitingIds.delete(id)
    }
  }
  // 清理已从列表消失的会话，避免快照与提醒集合无限增长
  for (const id of Array.from(conversationStatusSnapshot.keys())) {
    if (!seenIds.has(id)) {
      conversationStatusSnapshot.delete(id)
      notifiedWaitingIds.delete(id)
    }
  }
}

watch(() => props.conversationOptions, syncConversationWaiting, { deep: true, immediate: true })

function handleConversationChange(value) {
  if (value === DRAFT_CONVERSATION_VALUE) {
    return
  }
  if (value === EMPTY_CONVERSATION_VALUE) {
    emit('switch-conversation', '')
    return
  }
  emit('switch-conversation', value)
}

function handleAgentTabChange(key) {
  const agent = visibleAgentTabs.value.find((item) => item.key === key)
  selectAgentTab(agent || { key })
}

/** 关闭一条子 Agent tab：它回到「⋯」里（默认态就是这样）。 */
function collapseAgentTab(agent = {}) {
  if (!canCloseAgentTab(agent)) return
  const conversationId = String(props.activeConversationId || 'draft')
  const current = openedAgentKeysByConversation[conversationId] || new Set()
  if (current.has(String(agent.key || ''))) {
    const next = new Set(current)
    next.delete(String(agent.key || ''))
    openedAgentKeysByConversation[conversationId] = next
  }
  // 关掉的正是当前选中的 tab → 回到主 Agent，避免停在一个不存在的键上
  if (activeAgentKey.value === agent.key) {
    const primary = allAgentTabs.value.find((item) => item.role === 'primary') || fallbackPrimaryAgent.value
    selectAgentTab(primary)
  }
}

/** 从「⋯」里打开一个子 Agent：把它显示成 tab 并直接选中。 */
function restoreAgentTab(agent = {}) {
  const conversationId = String(props.activeConversationId || 'draft')
  const next = new Set(openedAgentKeysByConversation[conversationId] || new Set())
  next.add(String(agent.key || ''))
  openedAgentKeysByConversation[conversationId] = next
  selectAgentTab(agent)
}

function handleCollapsedAgentMenuClick({ key } = {}) {
  const agent = collapsedAgentTabs.value.find((item) => String(item.key) === String(key))
  if (agent) restoreAgentTab(agent)
}

function selectAgentTab(agent = {}) {
  manualAgentSelection.value = true
  autoFollowedAgentKey.value = ''
  activeAgentKey.value = agent.key || 'primary'
  if (agent.role === 'primary') {
    if (selectedExecutionRootTraceId.value) {
      executionChainDetailRefresh.invalidate()
      executionChainDetailRequestVersion += 1
      executionChainDetailLoading.value = false
      executionChain.value = null
      selectedExecutionRootTraceId.value = ''
      void loadExecutionChainDetail({ force: true })
    }
    return
  }
  const targetRootTraceId = String(agent.execution_root_trace_id || '').trim()
  if (targetRootTraceId && targetRootTraceId !== executionRootTraceId.value) {
    executionChainDetailRefresh.invalidate()
    executionChainDetailRequestVersion += 1
    executionChainDetailLoading.value = false
    executionChain.value = null
    selectedExecutionRootTraceId.value = targetRootTraceId
  }
  void loadExecutionChainDetail({ force: true })
}

function normalizeAgentTab(agent = {}) {
  if (!agent || typeof agent !== 'object') return null
  const role = String(agent.agent_role || agent.role || 'specialist').toLowerCase()
  // 主 Agent 的 key 统一成字面量 'primary'：本文件其余地方（activeAgent /
  // 自动跟随 / 重置）都用它作哨兵，且 a-tabs 的 active-key 必须与 pane key 一致。
  const key = role === 'primary'
    ? 'primary'
    : String(agent.agent_key || agent.agent_run_id || `${role}-${agent.sequence || 0}`)
  const status = String(agent.status || 'idle').toLowerCase()
  return {
    ...agent,
    key,
    // 主 Agent 一律显示成「对话」：后端/执行链里的 display_name 可能是「主 Agent」这类
    // 实现术语，不让它漏到界面上（用户 2026-09-25：本系统以 AI 为主，不用「助手」这种弱化说法）。
    label: role === 'primary' ? t('对话') : (agent.display_name || agent.label || agentLabelForRole(role)),
    role,
    status: isAgentStatusRunning(status) ? 'running' : status,
    readOnly: !Boolean(agent.can_receive_user_input),
    unread: false,
  }
}

function agentLabelForRole(role) {
  // 面向用户的名字：主 Agent 显示成「对话」（用户 2026-09-25：不用「主 Agent」实现术语，也不用「AI 助手」这种弱化说法）
  if (role === 'primary') return t('对话')
  if (role === 'quality') return t('质检 Agent')
  if (role === 'specialist') return t('子代理')
  // 子代理 role 形如 "subagent:ontology_researcher"，去掉命名空间前缀。
  if (role.startsWith('subagent:')) return role.slice('subagent:'.length)
  return `${role} Agent`
}

// 主 Agent → 质检 Agent → 子代理（稳定排序，同类保持原相对顺序）。
function sortAgentTabs(agents = []) {
  const rank = (role) => {
    if (role === 'primary') return 0
    if (role === 'quality') return 1
    return 2
  }
  return [...agents].sort((a, b) => {
    const diff = rank(a.role) - rank(b.role)
    if (diff !== 0) return diff
    return String(a.label || '').localeCompare(String(b.label || ''))
  })
}

function isRuntimeRunningStatus(status) {
  return ['running', 'queued', 'waiting_first_token', 'model_streaming', 'tool_running', 'quality_review'].includes(
    String(status || '').toLowerCase(),
  )
}

function unwrapPayload(payload) {
  return payload?.data?.data ?? payload?.data ?? payload
}

function syncAutomaticAgentFollow() {
  const childAgent = runningChildAgent.value
  if (
    childAgent?.status === 'running'
    && activeAgent.value.role === 'primary'
    && !manualAgentSelection.value
  ) {
    autoFollowedAgentKey.value = childAgent.key
    activeAgentKey.value = childAgent.key
    void loadExecutionChainDetail({ force: true })
    return
  }
  if (!autoFollowedAgentKey.value) return
  const followedAgent = visibleAgentTabs.value.find((agent) => agent.key === autoFollowedAgentKey.value)
  if (followedAgent?.status === 'running') return
  if (activeAgentKey.value === autoFollowedAgentKey.value) activeAgentKey.value = 'primary'
  autoFollowedAgentKey.value = ''
}

function syncActiveAgentTrace() {
  const agent = activeAgent.value
  if (!agent || agent.role === 'primary') return false
  const targetRootTraceId = String(agent.execution_root_trace_id || '').trim()
  if (!targetRootTraceId || targetRootTraceId === executionRootTraceId.value) return false
  executionChainDetailRefresh.invalidate()
  executionChainDetailRequestVersion += 1
  executionChainDetailLoading.value = false
  executionChain.value = null
  selectedExecutionRootTraceId.value = targetRootTraceId
  return true
}

function stopExecutionChainPolling() {
  if (executionChainPollTimer.value) globalThis.clearInterval(executionChainPollTimer.value)
  executionChainPollTimer.value = null
}

function shouldPollExecutionChain() {
  if (!props.projectId || !props.activeConversationId || isDraftConversationId.value) return false
  return conversationRuntimeRunning.value || Boolean(runningChildAgent.value)
}

async function pollExecutionChain() {
  await loadExecutionChainIndex({ refreshDetail: activeAgent.value.role !== 'primary' })
}

function syncExecutionChainPolling() {
  if (!shouldPollExecutionChain()) {
    stopExecutionChainPolling()
    return
  }
  if (executionChainPollTimer.value) return
  executionChainPollTimer.value = globalThis.setInterval(() => {
    void pollExecutionChain()
  }, 1200)
}

function openExecutionChain() {
  selectedExecutionRootTraceId.value = ''
  executionChainOpen.value = true
  if (!executionRootTraceId.value && executionChainIndexState.value !== 'loading') {
    void loadExecutionChainIndex()
  }
}

function handleModelRequestAction(payload = {}) {
  const actionKey = String(payload?.action?.key || '')
  if (actionKey === 'execution_detail') {
    selectedExecutionRootTraceId.value = String(payload?.action?.execution_ref || '')
    executionChainOpen.value = true
    if (!executionRootTraceId.value && executionChainIndexState.value !== 'loading') {
      void loadExecutionChainIndex()
    }
  }
}

function retryExecutionChainIndex() {
  void loadExecutionChainIndex()
}

async function loadExecutionChainIndex({ refreshDetail = false } = {}) {
  return executionChainIndexRefresh.schedule({ refreshDetail })
}

async function refreshExecutionChainIndex({ refreshDetail = false } = {}, lifecycle) {
  if (!props.projectId || !props.activeConversationId || isDraftConversationId.value) {
    executionChainIndex.value = null
    executionChain.value = null
    executionChainIndexState.value = 'empty'
    executionChainIndexError.value = ''
    stopExecutionChainPolling()
    return
  }
  const requestVersion = ++executionChainIndexRequestVersion
  const requestProjectId = props.projectId
  const requestConversationId = props.activeConversationId
  const previousIndex = executionChainIndex.value
  const previousChain = executionChain.value
  const previousRootTraceId = executionRootTraceId.value
  const hasSelectedRootTraceId = Boolean(selectedExecutionRootTraceId.value)
  executionChainIndexLoading.value = true
  executionChainIndexError.value = ''
  if (!previousRootTraceId) executionChainIndexState.value = 'loading'
  try {
    const payload = await aiExecutionChain.list(requestProjectId, {
      conversation_id: requestConversationId,
      limit: 20,
    })
    if (!lifecycle.isCurrent() || requestVersion !== executionChainIndexRequestVersion) return
    executionChainIndex.value = unwrapPayload(payload) || null
    const nextRootTraceId = latestExecutionRootTraceId.value
    executionChainIndexState.value = nextRootTraceId ? 'available' : 'empty'
    if (!hasSelectedRootTraceId && previousRootTraceId && nextRootTraceId !== previousRootTraceId) {
      executionChainDetailRequestVersion += 1
      executionChainDetailLoading.value = false
      executionChain.value = null
    }
    if (!visibleAgentTabs.value.some((agent) => agent.key === activeAgentKey.value)) {
      activeAgentKey.value = 'primary'
      autoFollowedAgentKey.value = ''
    }
    syncActiveAgentTrace()
    syncAutomaticAgentFollow()
    if (refreshDetail && activeAgent.value.role !== 'primary') {
      await loadExecutionChainDetail({ force: true })
    }
    syncExecutionChainPolling()
  } catch (error) {
    if (!lifecycle.isCurrent() || requestVersion !== executionChainIndexRequestVersion) return
    const reason = error?.message || t('未能取得执行链索引，请稍后重试。')
    executionChainIndexError.value = reason
    if (previousRootTraceId) {
      executionChainIndex.value = previousIndex
      executionChain.value = previousChain
      executionChainIndexState.value = 'available'
    } else {
      executionChainIndex.value = null
      executionChain.value = null
      executionChainIndexState.value = 'error'
    }
    console.warn('Failed to load AI execution-chain index:', error)
  } finally {
    if (lifecycle.isCurrent() && requestVersion === executionChainIndexRequestVersion) {
      executionChainIndexLoading.value = false
    }
  }
}

async function loadExecutionChainDetail({ force = false } = {}) {
  if (!executionRootTraceId.value || !props.projectId) return
  if (executionChain.value && !force) return
  return executionChainDetailRefresh.schedule({ force })
}

async function refreshExecutionChainDetail({ force = false } = {}, lifecycle) {
  if (!executionRootTraceId.value || !props.projectId) return
  if (executionChain.value && !force) return
  const requestVersion = ++executionChainDetailRequestVersion
  const requestRootTraceId = executionRootTraceId.value
  const requestProjectId = props.projectId
  executionChainDetailLoading.value = true
  try {
    const payload = await aiExecutionChain.getExecutionChain(requestRootTraceId, requestProjectId)
    if (!lifecycle.isCurrent() || requestVersion !== executionChainDetailRequestVersion) return
    executionChain.value = unwrapPayload(payload) || null
    syncAutomaticAgentFollow()
  } catch (error) {
    if (!lifecycle.isCurrent() || requestVersion !== executionChainDetailRequestVersion) return
    console.warn('Failed to load AI execution-chain detail:', error)
  } finally {
    if (lifecycle.isCurrent() && requestVersion === executionChainDetailRequestVersion) {
      executionChainDetailLoading.value = false
    }
  }
}

async function startConversationTitleEdit() {
  if (!canEditConversationTitle.value) return
  titleDraft.value = activeConversationTitle.value
  editingTitle.value = true
  await nextTick()
  renameInputRef.value?.focus?.()
  renameInputRef.value?.select?.()
}

function cancelConversationTitleEdit() {
  editingTitle.value = false
  titleDraft.value = ''
}

async function saveConversationTitle() {
  if (!editingTitle.value) return
  const conversationId = props.activeConversationId
  const nextTitle = titleDraft.value.trim()
  if (!conversationId || isDraftConversationId.value) {
    cancelConversationTitleEdit()
    return
  }
  if (!nextTitle || nextTitle === activeConversationTitle.value) {
    cancelConversationTitleEdit()
    return
  }
  editingTitle.value = false
  try {
    await aiRuntimeStore.updateConversationMeta(conversationId, { title: nextTitle })
  } catch (error) {
    console.error('Failed to rename workbench conversation:', error)
    message.error(aiRuntimeStore.error || t('更新会话标题失败'))
  } finally {
    titleDraft.value = ''
  }
}

async function copyConversationId() {
  const value = props.activeConversationId
  if (!value || isDraftConversationId.value) return
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(value)
      return
    }
  } catch (error) {
    console.warn('Clipboard copy failed, falling back to textarea copy:', error)
  }
  const textarea = document.createElement('textarea')
  textarea.value = value
  textarea.setAttribute('readonly', 'readonly')
  textarea.style.position = 'fixed'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()
  document.execCommand('copy')
  document.body.removeChild(textarea)
}

function handleComposerDraftChange(value) {
  currentComposerDraft.value = String(value || '')
}

function collectScheduledTaskPrefill() {
  const instruction = String(
    currentComposerDraft.value || '',
  ).trim()
  emit('save-as-schedule', {
    name: instruction ? instruction.slice(0, 30) : '项目定时 AI 任务',
    template_key: 'custom_instruction',
    instruction: instruction,
    resource_refs: [],
    authorized_capabilities: [],
    entry_context: {
      source: 'project_workbench',
      page_context: {
        module: props.pageContext?.module || props.aiModule,
      },
    },
  })
}

function handleScheduledTaskMenuClick({ key }) {
  if (key === 'manage') emit('open-scheduled-tasks')
  if (key === 'create') collectScheduledTaskPrefill()
}

watch(() => props.activeConversationId, () => {
  stopExecutionChainPolling()
  executionChainIndexRefresh.invalidate()
  executionChainDetailRefresh.invalidate()
  executionChainIndexRequestVersion += 1
  executionChainIndexLoading.value = false
  executionChainDetailRequestVersion += 1
  executionChainDetailLoading.value = false
  executionChainIndex.value = null
  executionChain.value = null
  executionChainIndexState.value = 'idle'
  executionChainIndexError.value = ''
  selectedExecutionRootTraceId.value = ''
  manualAgentSelection.value = false
  autoFollowedAgentKey.value = ''
  activeAgentKey.value = 'primary'
  void loadExecutionChainIndex()
}, { immediate: true })

watch(() => props.projectId, () => {
  stopExecutionChainPolling()
  executionChainIndexRefresh.invalidate()
  executionChainDetailRefresh.invalidate()
  executionChainIndexRequestVersion += 1
  executionChainIndexLoading.value = false
  executionChainDetailRequestVersion += 1
  executionChainDetailLoading.value = false
  executionChainIndex.value = null
  executionChain.value = null
  executionChainIndexState.value = 'idle'
  executionChainIndexError.value = ''
  selectedExecutionRootTraceId.value = ''
  void loadExecutionChainIndex()
})

watch(
  () => props.aiAgentState?.runtime_status || props.aiAgentState?.status,
  (nextStatus, previousStatus) => {
    if (isRuntimeRunningStatus(nextStatus) && !isRuntimeRunningStatus(previousStatus)) {
      manualAgentSelection.value = false
      autoFollowedAgentKey.value = ''
      activeAgentKey.value = 'primary'
      executionChainDetailRequestVersion += 1
      executionChainDetailLoading.value = false
      executionChain.value = null
    }
    if (!isRuntimeRunningStatus(nextStatus) && isRuntimeRunningStatus(previousStatus)) {
      // The terminal SSE event stops polling; refresh once so a completed
      // quality child can return the view to the primary Agent.
      void loadExecutionChainIndex({ refreshDetail: true })
    }
    syncExecutionChainPolling()
    if (conversationRuntimeRunning.value) void pollExecutionChain()
  },
)

watch(
  () => props.aiAgentState?.quality_activity_sequence,
  (nextSequence, previousSequence) => {
    if (!nextSequence || nextSequence === previousSequence) return
    void loadExecutionChainIndex({ refreshDetail: activeAgent.value.role !== 'primary' })
  },
)

onMounted(() => {
  ensureBrowserNotifyPermission()
})

onUnmounted(() => {
  stopExecutionChainPolling()
  executionChainIndexRefresh.invalidate()
  executionChainDetailRefresh.invalidate()
  executionChainIndexRequestVersion += 1
  executionChainDetailRequestVersion += 1
})

const emit = defineEmits([
  'toggle-right',
  'toggle-ai-position',
  'create-conversation',
  'switch-conversation',
  'bootstrap-workbench',
  'resume',
  'modeling-action',
  'open-scheduled-tasks',
  'save-as-schedule',
])
</script>

<style scoped>
.ai-shell {
  position: relative;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
  border: 1px solid #e2e8f0;
  transition: none;
}

.ai-shell.primary-conversation {
  z-index: 2;
  padding: 0;
  background: #fff;
  /* 加重投影，增强 AI 工作台的主体感（原是 -8px 0 20px / 0.06） */
  box-shadow: -12px 0 32px rgba(15, 23, 42, 0.16);
}

/* AI 面板切到左侧（主驾驶）：阴影投向右边，左侧贴页面边缘 */
.ai-shell.primary-conversation.position-left {
  box-shadow: 12px 0 32px rgba(15, 23, 42, 0.16);
  border-left: 0;
}

/* 展开态切到左侧（主驾驶）：与右侧副驾驶保持一致——不做浮窗卡片，
   不加外边距 / 圆角 / 大号投影，边框沿用 .ai-shell 基准样式，阴影只按方向镜像。
   曾经这里用 margin + border-radius + 重投影做过浮窗效果，会导致左右两侧体验不一致。 */

.ai-shell.primary-conversation.collapsed {
  padding: 0;
}

.ai-conversation-surface {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.ai-shell.primary-conversation .ai-conversation-surface {
  background: #fff;
}

.ai-shell.collapsed {
  align-items: stretch;
  justify-content: flex-start;
}

.ai-collapse-trigger {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 10px 0 0;
}

.ai-collapse-trigger .ai-collapse {
  align-self: flex-start;
  margin-left: 11px;
}

.ai-collapsed-label {
  position: absolute;
  top: 50%;
  left: 50%;
  min-width: 26px;
  min-height: 66px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 8px 5px;
  border: 1px solid #dbe4ff;
  border-radius: 10px;
  background: #f7f8ff;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 700;
  line-height: 1.15;
  letter-spacing: 1px;
  transform: translate(-50%, -50%);
  writing-mode: vertical-rl;
  text-orientation: upright;
  white-space: nowrap;
}

.panel-icon-btn {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  cursor: pointer;
  transition: all .14s ease;
}

.panel-icon-btn:hover {
  color: #4F46E5;
  background: #EEF2FF;
  border-color: #C7D2FE;
}

/* 「Skill 目录」文字胶囊入口：带文字标签，一眼可辨（原来是只有图标的方块按钮）。 */
.ai-skill-catalog-btn {
  width: auto;
  height: 28px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0 9px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  transition: all .14s ease;
}

/* 输入框下方的工具条（方案 §10.4）：贴住会话面底部，与输入框同宽居中。 */

.ai-skill-catalog-btn:hover {
  color: #4F46E5;
  background: #EEF2FF;
  border-color: #C7D2FE;
}

.ai-skill-catalog-btn .ai-skill-catalog-label {
  line-height: 18px;
}

.ai-schedule-btn {
  flex: 0 0 auto;
  height: 28px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 8px;
  border-radius: 7px;
  color: #475569;
  font-size: 12px;
  box-shadow: none;
}





.ai-collapse {
  position: static;
  z-index: 3;
}

.ai-head {
  position: relative;
  /* 与左栏顶部行、右栏标签栏同高（三栏顶部对齐，用户 2026-09-25 要求三者一致） */
  min-height: var(--shell-top-height, 48px);
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 0;
  padding: 0 10px;
  border-bottom: 1px solid #e2e8f0;
}

.ai-head-main {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 7px;
}

.ai-head-brand-row {
  position: relative;
  min-width: 0;
  min-height: 36px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ai-head-brand-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}

.ai-head-session-row {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
}




.ai-title-block {
  min-width: 0;
  min-height: 28px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 1px;
  text-align: left;
}

.ai-title-primary {
  min-width: 0;
  max-width: 100%;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  gap: 5px;
  flex-wrap: nowrap;
  line-height: 22px;
}

.ai-title-primary strong {
  min-width: 0;
  color: #0f172a;
  /* 会话标题放大（用户 2026-09-25：标题可以大一点） */
  font-size: 16px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  line-height: 24px;
}

.ai-head span {
  color: #94a3b8;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.resource-title-chip {
  min-width: 0;
  display: inline-flex;
  align-items: center;
  max-width: 210px;
  height: 22px;
  padding: 0 8px;
  border: 1px solid #e0e7ff;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5 !important;
  font-size: 12px !important;
  font-weight: 600;
  line-height: 20px !important;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.right-panel-action-btn.ant-btn-sm {
  justify-self: end;
  min-width: 46px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 10px;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 600;
  box-shadow: none;
}

.ai-head-actions {
  min-width: 0;
  justify-self: end;
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
}





.conversation-title-input {
  width: 150px;
  height: 28px;
  padding: 0 8px;
  border: 1px solid #c7d2fe;
  border-radius: 8px;
  outline: none;
  color: #0f172a;
  font-size: 14px;
  font-weight: 500;
  text-align: left;
}

.title-edit-btn,
.title-copy-btn {
  width: 22px;
  height: 22px;
  display: inline-grid;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #cbd5e1;
  cursor: pointer;
  font-size: 12px;
  transition: color .14s ease, background .14s ease;
}

.title-edit-btn:hover {
  background: #f1f5f9;
  color: #64748b;
}

/* 标题行内的图标按钮（查看执行链等）：与「复制会话 ID」同一个无边框样式
   —— 用户 2026-09-25：入口图标不要边框，和其他的保持一致。 */
.title-icon-btn {
  width: 22px;
  height: 22px;
  border: 0;
  background: transparent;
  color: #cbd5e1;
}
.title-icon-btn:hover {
  background: #f1f5f9;
  color: #64748b;
  border: 0;
}
.title-icon-btn[aria-busy='true'] { color: #4f46e5; }

.title-copy-btn:hover {
  background: #f1f5f9;
  color: #64748b;
}

.title-edit-btn.disabled,
.title-copy-btn.disabled {
  color: #e2e8f0;
  cursor: not-allowed;
}

.title-edit-btn.disabled:hover,
.title-copy-btn.disabled:hover {
  background: transparent;
  color: #e2e8f0;
}



/* 下拉框外的「等待确认」角标：小圆点 + 数字，克制不打扰 */
.conversation-waiting-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  height: 18px;
  padding: 0 7px 0 5px;
  border-radius: 999px;
  color: #92400e;
  background: #fef3c7;
  border: 1px solid #fde68a;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  cursor: default;
}
.conversation-waiting-badge-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #d97706;
}






/* Agent tab 交给 Ant Design tabs 渲染（与「上传数据文件 / 文档」等弹框的 TAB
   同源同款，含 ink-bar），这里只收边距、隐藏空的内容容器。 */
.ai-agent-tab-row {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  min-width: 0;
}

.ai-agent-tabs {
  flex: 1 1 auto;
  min-width: 0;
  /* 左侧留出与标题行一致的气口：主 Agent / 子 Agent tab 太贴左边会显得挤。 */
  padding: 0 4px 0 16px;
  border-bottom: 1px solid #e2e8f0;
  background: #fff;
}

.ai-agent-tabs :deep(.ant-tabs-nav) {
  margin: 0;
}

.ai-agent-tabs :deep(.ant-tabs-content-holder) {
  display: none;
}

.ai-agent-tab-inner {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.ai-agent-status {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #cbd5e1;
}

/* 状态点即「是否还在跑」的唯一视觉信号（用户 2026-09-25：统一到系统靛蓝，不再用绿色）：
   靛蓝＝运行中（呼吸动画），蓝灰＝已完成，红＝失败，琥珀＝等待/排队，浅灰＝待运行。 */
.ai-agent-status.status-running {
  background: #4f46e5;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.14);
  animation: ai-agent-status-pulse 1.6s ease-in-out infinite;
}

.ai-agent-status.status-completed,
.ai-agent-status.status-succeeded,
.ai-agent-status.status-finished {
  background: #64748b;
}

.ai-agent-status.status-failed,
.ai-agent-status.status-error,
.ai-agent-status.status-review_failed {
  background: #ef4444;
}

.ai-agent-status.status-cancelled,
.ai-agent-status.status-canceled,
.ai-agent-status.status-timed_out,
.ai-agent-status.status-timeout,
.ai-agent-status.status-expired {
  background: #f59e0b;
}

@keyframes ai-agent-status-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.45; }
}

.ai-agent-label {
  max-width: 120px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 收起按钮：只在悬停/聚焦时出现，避免 tab 常态变吵 */
.ai-agent-collapse {
  flex: 0 0 auto;
  width: 14px;
  height: 14px;
  padding: 0;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1;
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s ease, background 0.15s ease, color 0.15s ease;
}

.ai-agent-tab-inner:hover .ai-agent-collapse,
.ai-agent-collapse:focus-visible {
  opacity: 1;
}

.ai-agent-collapse:hover {
  background: #e2e8f0;
  color: #475569;
}

.ai-agent-more {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  height: 26px;
  margin-right: 10px;
  padding: 0 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
}

.ai-agent-more:hover {
  background: #f1f5f9;
  color: #334155;
}

.ai-agent-more-glyph {
  font-size: 15px;
  letter-spacing: 1px;
}

.ai-agent-more-count {
  color: #94a3b8;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}

/* 有子 Agent 在跑时，收起的入口自己带状态点：默认收起不等于看不见"还在跑"（配色同系统靛蓝） */
.ai-agent-more-running {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #4f46e5;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.14);
  animation: ai-agent-status-pulse 1.6s ease-in-out infinite;
}

.ai-agent-more-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 140px;
}

.ai-agent-more-label {
  flex: 1 1 auto;
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-agent-more-hint {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 12px;
}

.ai-agent-unread {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #ef4444;
}

.ai-chat-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  overflow: hidden;
}

.ai-chat-body :deep(.chat-panel) {
  min-height: 0;
  height: 100%;
}

.ai-shell.compact-ai .ai-head {
  min-height: auto;
  gap: 6px;
  padding: 8px 10px;
}

.ai-shell.compact-ai .ai-head-main {
  grid-template-columns: 56px minmax(0, 1fr) 118px;
}

.ai-shell.compact-ai .right-panel-action-btn.ant-btn-sm {
  min-width: 42px;
  height: 26px;
  padding: 0 10px;
  border-radius: 7px;
  font-size: 12px;
}

.ai-shell.compact-ai .ai-title-block {
  min-height: 36px;
}

.ai-shell.compact-ai .ai-title-primary strong {
  font-size: 14px;
}

.ai-shell.compact-ai .conversation-title-input {
  width: 120px;
}

/* 紧凑模式下按钮收到 26px，会话下拉同步等高 */


.ai-shell.compact-ai .ai-head-actions {
  gap: 4px;
}

.ai-shell.compact-ai .ai-chat-body :deep(.chat-scroll) {
  padding: 12px 12px 8px;
}

.ai-shell.compact-ai .ai-chat-body :deep(.chat-empty) {
  height: 100%;
  transform: translateY(-20px);
  gap: 8px;
}

.ai-shell.compact-ai .ai-chat-body :deep(.empty-title) {
  color: #334155;
  font-size: 15px;
}

.ai-shell.compact-ai .ai-chat-body :deep(.empty-hint) {
  max-width: 260px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
  text-align: center;
}

.ai-shell.compact-ai .ai-chat-body :deep(.chat-footer) {
  padding: 8px 10px 10px;
}

.ai-shell.compact-ai .ai-chat-body :deep(.composer) {
  min-height: 52px;
  padding: 7px;
  border-radius: 14px;
  box-shadow: 0 8px 20px rgba(15, 23, 42, 0.06);
}

/* 同上：紧凑形态只压方形图标按钮，不要框死 chip 胶囊；添加（+）与技能/引用资源同属底行工具，
   必须一起排除，否则紧凑态下 + 又比两个 28px 胶囊高一头（用户 2026-10-08）。 */
.ai-shell.compact-ai .ai-chat-body :deep(.c-btn:not(.c-chip):not(.c-add)) {
  width: 34px;
  height: 34px;
  border-radius: 10px;
}

.ai-shell.compact-ai .ai-chat-body :deep(.c-input) {
  min-height: 38px;
  max-height: 96px;
  padding: 8px 3px;
  font-size: 13px;
}

</style>



<style scoped>
/* 用户 2026-09-30：**只有一个「对话」标签（没有子 Agent）时隐藏 TAB 导航条**，
   内容（a-tab-pane）保持渲染，所以对话区不受影响。
   有子 Agent 时（visibleAgentTabs.length > 1）恢复正常显示，用于在 对话 / 质检 / 子代理 之间切换。 */
.ai-agent-tab-row.is-single :deep(.ant-tabs-nav) { display: none; }
.ai-agent-tab-row.is-single :deep(.ant-tabs-content-holder) { border-top: 0; }
/* 单标签时把导航条让出的竖直空间收回，避免顶部多出一段空白 */
.ai-agent-tab-row.is-single { padding-top: 0; }
</style>

<style scoped>
/* 用户 2026-09-30：去掉两处"多余的分割线"（deepseek-harness 口径：靠留白与底色分层，不靠线）——
   ①`.ai-head` 是对话标题行，与下面信息流之间不要线；②`.ai-agent-tabs` 是 Agent TAB 条，与内容区之间不要线。 */
.ai-head { border-bottom: 0 !important; }
.ai-agent-tabs { border-bottom: 0 !important; }
</style>

<style scoped>
/* 用户 2026-09-30：标题前的「等待确认」徽标已从模板删除；这里把它的样式一并停用，
   避免其它入口误用同一类名时又出现黄点。 */
.conversation-waiting-badge,
.conversation-waiting-badge-dot { display: none !important; }
</style>
