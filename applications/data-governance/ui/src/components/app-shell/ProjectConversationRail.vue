<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { useProjectStore } from '@/stores/project'
import ConversationList from '@/components/ai/ConversationList.vue'
import { t } from '@/i18n'

/**
 * 项目左栏的会话列表（方案 §10.3：对话列表在下）。
 *
 * 交互语义对齐既有工作台（GlobalAIWorkbench / ProjectWorkbench），只换了宿主位置：
 * - 点列表项 → 切换会话，并把 conversation_id 同步进路由 query（刷新/深链可恢复）；
 * - 新建 → store 建草稿会话并清掉 query 里的 conversation_id；
 * - 删除 → 二次确认后调 store。
 *
 * 组件本身不加载会话列表（由外壳在进入项目时 bootstrap），避免两处重复请求。
 */
const props = defineProps({
  /** 左栏折叠为图标态时只留"新建会话"按钮。 */
  collapsed: { type: Boolean, default: false },
  /** 是否显示「定时任务」入口（用户 2026-09-25：从上方菜单栏挪到会话列表头部那一行）。 */
  showScheduledTasks: { type: Boolean, default: false },
  /** 「定时任务」入口是否选中（右栏当前停在任务中心）。 */
  scheduledTasksActive: { type: Boolean, default: false },
})

const emit = defineEmits(['openScheduledTasks'])

const route = useRoute()
const router = useRouter()
const store = useAiRuntimeStore()
const projectStore = useProjectStore()

const projectId = computed(() => {
  const fromContext = Number(store.currentPageContext?.projectId || 0)
  if (fromContext) return fromContext
  const fromRoute = Number(route.params.projectId || 0)
  return fromRoute || undefined
})

const allConversations = computed(() => store.workbenchConversationList || [])

/**
 * 用户 2026-10-15（真机确证 + 用户纠正口径）：
 * · **选了项目时**：左栏本来就只显示该项目的会话 ✓（有项目时请求带 `?project_id=N`）—— 没问题；
 * · **不选项目时**：请求变成 `GET /ai/conversations?limit=80`（**没带 project_id** ⇒ 后端返回全局列表），
 *   而本组件只过滤了"归档" ✗ ⇒ **别的项目的会话混进左栏** = 用户说的"没有过滤"。
 * 修法：**按当前项目过滤**；**不选项目时只显示"没有项目的会话"**（`project_id` 为空的那批）——
 * 而不是显示全部、也不是清空：用户明确说了「**不选项目也是可以和 AI 对话的**」，
 * 所以无项目会话必须能在左栏看到、能继续聊。
 * 草稿会话没有 project_id，属于当前上下文 ⇒ 保留，避免刚新建就被自己过滤掉。
 */
function belongsToCurrentProject(item) {
  if (!item || typeof item !== 'object') return false
  const conversationId = String(item.conversation_id || item.id || '')
  if (conversationId.startsWith('draft_')) return true
  const raw = item.project_id ?? item.projectId ?? null
  const itemProjectId = raw === null || raw === undefined || raw === '' ? 0 : Number(raw)
  const current = Number(projectId.value || 0)
  // 没有当前项目 ⇒ 只看"没有项目的会话"；有当前项目 ⇒ 只看该项目的会话。
  return itemProjectId === current
}

// 已归档会话不进主列表（用户 2026-09-25：归档后可随时在「已归档」里恢复）
const conversations = computed(() => allConversations.value.filter(
  item => String(item.status || '') !== 'archived' && belongsToCurrentProject(item),
))
const archivedConversations = computed(() => allConversations.value.filter(
  item => String(item.status || '') === 'archived' && belongsToCurrentProject(item),
))
const activeId = computed(() => store.workbenchConversationId)
const loading = computed(() => store.loadingList)

/**
 * 把当前会话写回 URL。
 *
 * 用户 2026-10-19（真机竞态）：会话切换是**异步**的（要多轮请求），如果用户在等待期间又切了项目范围
 * （`resetConversationScope()` 会把 activeId 复位 / 或已切到别的项目），等旧切换完成后再写 URL，
 * 就会把**上一个项目的会话**写进新路由 —— 真机表现：切到「不选择项目」后 URL 又变成
 * `/start?conversation_id=conv_...`（刷新会把无项目页当项目会话恢复）。
 * 约束：只同步**当前 activeId 仍是它自己**的会话；`createConversation()` 清空旧 query 属于显式例外。
 */
function syncConversationQuery(conversationId, { force = false } = {}) {
  if (!force && String(store.workbenchConversationId || '') !== String(conversationId || '')) return
  const current = String(route.query.conversation_id || '')
  const next = String(conversationId || '')
  if (current === next) return
  const query = { ...route.query }
  if (next) query.conversation_id = next
  else delete query.conversation_id
  router.replace({ query }).catch(() => {})
}

function createConversation() {
  store.createNewWorkbenchConversation({
    projectId: projectId.value,
    projectName: projectStore.currentProject?.name,
    routeName: String(route.name || ''),
    routePath: route.fullPath,
    module: store.currentPageContext?.module || 'ontology_modeling',
  })
  syncConversationQuery('', { force: true })
}

async function switchConversation(conversationId) {
  if (!conversationId) return
  try {
    await store.switchWorkbenchConversation(conversationId)
    syncConversationQuery(conversationId)
  } catch (error) {
    console.error('Failed to switch conversation:', error)
    message.error(store.error || t('切换会话失败'))
  }
}

/** 会话不再支持删除，只能归档（用户 2026-09-25）：无二次确认（可恢复），归档后给一条提示。 */
async function archiveConversation(conversationId, event) {
  event?.stopPropagation?.()
  if (!conversationId) return
  try {
    await store.archiveWorkbenchConversation(conversationId)
    if (String(activeId.value || '') === String(conversationId)) {
      await syncConversationQuery(String(store.workbenchConversationId || ''))
    }
    message.success(t('已归档，可在「已归档」里恢复'))
  } catch (error) {
    console.error('Failed to archive conversation:', error)
    message.error(store.error || t('归档会话失败'))
  }
}

async function restoreConversation(conversationId) {
  if (!conversationId) return
  try {
    await store.restoreWorkbenchConversation(conversationId)
    message.success(t('已恢复会话'))
  } catch (error) {
    console.error('Failed to restore conversation:', error)
    message.error(store.error || t('恢复会话失败'))
  }
}

/** 会话分页（用户 2026-10-16）：左栏滚到底/点「加载更多会话」时追加下一页。 */
const hasMore = computed(() => Boolean(store.workbenchConversationsHasMore))
const loadingMore = computed(() => Boolean(store.workbenchConversationsLoadingMore))
async function loadMoreConversations() {
  if (!hasMore.value || loadingMore.value) return
  try {
    await store.loadMoreWorkbenchConversations({
      projectId: projectId.value ?? undefined,
    })
  } catch (error) {
    console.error('Failed to load more conversations:', error)
    message.error(store.error || t('加载更多会话失败'))
  }
}
</script>

<template>
  <div class="conversation-rail">
    <template v-if="props.collapsed">
      <button
        class="rail-new-btn"
        type="button"
        :title="$t('新建对话')"
        :aria-label="$t('新建对话')"
        @click="createConversation"
      >
        +
      </button>
    </template>
    <ConversationList
      v-else
      :conversations="conversations"
      :archived-conversations="archivedConversations"
      :show-scheduled-tasks="showScheduledTasks"
      :scheduled-tasks-active="scheduledTasksActive"
      :active-id="activeId"
      :loading="loading"
      :has-more="hasMore"
      :loading-more="loadingMore"
      header-variant="new-button"
      @create="createConversation"
      @select="switchConversation"
      @archive="archiveConversation"
      @restore="restoreConversation"
      @load-more="loadMoreConversations"
      @open-scheduled-tasks="$emit('openScheduledTasks')"
    />
  </div>
</template>

<style scoped>
.conversation-rail {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.rail-new-btn {
  width: 32px;
  height: 32px;
  margin: 8px auto 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  color: var(--color-accent);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.rail-new-btn:hover {
  background: #eef2ff;
  border-color: #c7d2fe;
}
</style>


