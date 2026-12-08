<script setup>
import { ref, computed, nextTick, watch, onMounted, onUnmounted } from 'vue'
import {
  AimOutlined,
  EditOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  CloseOutlined,
  CheckOutlined,
  ExclamationCircleOutlined,
} from '@ant-design/icons-vue'
import { Tooltip, message } from 'ant-design-vue'
import { aiRuntime } from '@/api'
import { isDraftConversationId } from '@/utils/askSubmission.js'
import { t } from '@/i18n'

const props = defineProps({
  conversationId: { type: String, default: '' },
  // 会话运行态（running/waiting_user_input 等非终态时目标栏才可交互展示；
  // completed/failed/cancelled/ended 等终态隐藏目标栏，会话结束即目标栏消失）
  runtimeStatus: { type: String, default: '' },
})

// 目标变更会被后端记进对话流（一条 user 消息），这里通知外层重载会话，
// 让这条记录立刻出现在消息流里
const emit = defineEmits(['goal-changed'])

const goal = ref(null)
const loading = ref(false)
const editing = ref(false)
const editDraft = ref('')
const busy = ref(false)

// 目标文案超长时会被省略号截断，鼠标悬停用 tooltip 展示完整目标。
// 只在真的被截断时才提示：短目标悬停弹出与可见文案重复的提示属于噪音。
// 量的是 .goal-objective（挂 tooltip 的那个元素），所以不在它上面挂 ref，
// 而是从不会被 Tooltip 克隆的 .goal-bar-strip 上查，避免依赖 cloneVNode 是否保留 ref。
const stripEl = ref(null)
const objectiveTruncated = ref(false)
let stripObserver = null

function measureObjective() {
  const el = stripEl.value?.querySelector('.goal-objective')
  if (!el) {
    objectiveTruncated.value = false
    return
  }
  // +1px 容差：clientWidth 会被浏览器取整，恰好贴边时不要误判成截断
  objectiveTruncated.value = el.scrollWidth > el.clientWidth + 1
}

// 面板宽度可拖拽、窗口可缩放，可用宽度随时在变，尺寸一变就重新判断截断
function observeObjective() {
  if (stripObserver) {
    stripObserver.disconnect()
    stripObserver = null
  }
  if (!stripEl.value || typeof ResizeObserver === 'undefined') return
  stripObserver = new ResizeObserver(() => measureObjective())
  stripObserver.observe(stripEl.value)
}

async function refreshObjectiveTooltip() {
  // 目标栏整体由 isActive() 控制显隐，元素可能要到下一帧才存在
  await nextTick()
  measureObjective()
  observeObjective()
}

const objectiveTooltip = computed(() => (
  objectiveTruncated.value && goal.value?.objective ? goal.value.objective : undefined
))

// 目标可能是一整句话，放宽 tooltip 宽度并允许长串换行
const objectiveTooltipStyle = { maxWidth: '420px', wordBreak: 'break-word' }

const phaseLabel = (phase) => {
  const map = { active: t('进行中的目标'), paused: t('已暂停的目标'), blocked: t('受阻的目标'), complete: t('已完成的目标') }
  return map[phase] || t('目标')
}

// 阶段徽标只展示人类可读的中文阶段（如「2 核心对象」）；技术标识
// （extraction、phase_d_knowledge_extraction 等）是内部路由用的英文 key，
// 用户看不懂也不关心，不在目标栏暴露。
const stageLabel = computed(() => {
  const text = String(goal.value?.stage || '').trim()
  return /[\u4e00-\u9fff]/.test(text) ? text : ''
})

const TERMINAL_RUNTIME = new Set(['completed', 'complete', 'failed', 'error', 'failure', 'cancelled', 'canceled', 'stopped', 'interrupted', 'ended'])

const isActive = () => (
  !TERMINAL_RUNTIME.has(String(props.runtimeStatus || '').toLowerCase())
  && (goal.value?.phase === 'active' || goal.value?.phase === 'paused' || goal.value?.phase === 'blocked')
)

async function fetchGoal() {
  if (!props.conversationId || isDraftConversationId(props.conversationId)) return
  loading.value = true
  try {
    const res = await aiRuntime.getConversationGoal(props.conversationId)
    goal.value = res ?? null
  } catch {
    // silent
  } finally {
    loading.value = false
  }
}

async function doAction(action, data = {}) {
  if (!props.conversationId) return false
  busy.value = true
  let changed = false
  try {
    let res
    if (action === 'create') {
      // 尚无目标时才走创建（POST）；已存在的目标后端会拒绝替换（仅 completed 可替换）
      res = await aiRuntime.createConversationGoal(props.conversationId, data)
    } else if (action === 'set') {
      // 编辑已有目标必须走 PATCH 且**不带 action**（带 action 只切阶段）。
      // 历史实现把它归到 POST，后端对 active/paused/blocked 一律 409，保存必失败。
      res = await aiRuntime.updateConversationGoal(props.conversationId, { objective: data.objective })
    } else if (action === 'clear') {
      await aiRuntime.clearConversationGoal(props.conversationId)
      goal.value = null
      changed = true
      return true
    } else {
      res = await aiRuntime.updateConversationGoal(props.conversationId, { ...data, action })
    }
    if (res) goal.value = res
    changed = true
  } catch (e) {
    message.error(e?.response?.data?.message || e?.message || t('操作失败'))
  } finally {
    busy.value = false
    if (changed) notifyGoalChanged()
  }
  return changed
}

// 目标变更后端会写进对话流，通知外层重载会话把这条记录显示出来；
// 同时下发平台既有的 goal_updated 刷新信号，让其它 GoalBar 实例重新对齐服务端。
function notifyGoalChanged() {
  emit('goal-changed')
  if (typeof window === 'undefined') return
  window.dispatchEvent(new CustomEvent('harness:business-refresh', {
    detail: {
      events: ['goal_updated'],
      source: { event_type: 'business_progress', business_refresh_events: ['goal_updated'] },
      conversation_id: props.conversationId,
    },
  }))
}

function startEdit() {
  editDraft.value = goal.value?.objective || ''
  editing.value = true
}

async function saveEdit() {
  const objective = editDraft.value.trim()
  if (!objective) return
  // 已有目标 → PATCH 改文案；无目标 → POST 创建（目标栏此时通常不可见，保留兜底）
  const saved = await doAction(goal.value ? 'set' : 'create', { objective })
  // 失败时保留输入框和已输入内容，不要让用户的编辑白丢
  if (saved) editing.value = false
}

function cancelEdit() {
  editing.value = false
  editDraft.value = ''
}

function handleBusinessRefresh(event) {
  const events = event?.detail?.events || []
  if ((events.includes('goal_updated') || events.includes('stage_updated')) && props.conversationId) {
    fetchGoal()
  }
}

watch(() => props.conversationId, () => {
  if (props.conversationId) fetchGoal()
  else goal.value = null
})

// 目标文案、阶段、运行态或编辑态变化都会重建目标行，重建后要重新量一次截断
watch(
  () => [goal.value?.objective, goal.value?.phase, props.runtimeStatus, editing.value],
  refreshObjectiveTooltip,
)

onMounted(() => {
  if (props.conversationId) fetchGoal()
  refreshObjectiveTooltip()
  window.addEventListener('harness:business-refresh', handleBusinessRefresh)
})

onUnmounted(() => {
  if (stripObserver) {
    stripObserver.disconnect()
    stripObserver = null
  }
  window.removeEventListener('harness:business-refresh', handleBusinessRefresh)
})
</script>

<template>
  <div v-if="isActive()" class="goal-bar" data-goal-bar>
    <div ref="stripEl" class="goal-bar-strip">
      <span class="goal-glyph"><AimOutlined /></span>
      <span class="goal-phase-label">{{ phaseLabel(goal.phase) }}</span>
      <span v-if="stageLabel" class="goal-stage-badge">{{ stageLabel }}</span>
      <Tooltip
        v-if="!editing"
        :title="objectiveTooltip"
        placement="top"
        :overlay-style="objectiveTooltipStyle"
      >
        <span class="goal-objective">{{ goal.objective }}</span>
      </Tooltip>
      <input
        v-else
        v-model="editDraft"
        class="goal-edit-input"
        :aria-label="$t('目标内容')"
        @keydown.enter="saveEdit()"
        @keydown.escape="cancelEdit()"
      />
      <span class="goal-actions">
        <template v-if="editing">
          <Tooltip :title="$t('保存目标')" placement="bottom">
            <button class="goal-action-btn" :aria-label="$t('保存目标')" :disabled="busy || !editDraft.trim()" @click="saveEdit()">
              <CheckOutlined />
            </button>
          </Tooltip>
          <Tooltip :title="$t('取消编辑')" placement="bottom">
            <button class="goal-action-btn" :aria-label="$t('取消编辑')" :disabled="busy" @click="cancelEdit()">
              <CloseOutlined />
            </button>
          </Tooltip>
        </template>
        <template v-else>
          <template v-if="goal.phase === 'paused'">
            <Tooltip :title="$t('恢复目标')" placement="bottom">
              <button class="goal-action-btn" :aria-label="$t('恢复目标')" :disabled="busy" @click="doAction('resume')">
                <PlayCircleOutlined />
              </button>
            </Tooltip>
          </template>
          <template v-else>
            <Tooltip :title="$t('暂停目标')" placement="bottom">
              <button class="goal-action-btn" :aria-label="$t('暂停目标')" :disabled="busy" @click="doAction('pause')">
                <PauseCircleOutlined />
              </button>
            </Tooltip>
          </template>
          <Tooltip :title="$t('编辑目标')" placement="bottom">
            <button class="goal-action-btn" :aria-label="$t('编辑目标')" :disabled="busy" @click="startEdit()">
              <EditOutlined />
            </button>
          </Tooltip>
          <Tooltip :title="$t('清除目标')" placement="bottom">
            <button class="goal-action-btn" :aria-label="$t('清除目标')" :disabled="busy" @click="doAction('clear')">
              <CloseOutlined />
            </button>
          </Tooltip>
        </template>
      </span>
    </div>
  </div>
</template>

<style scoped>
.goal-bar {
  padding: 0 0 8px 0;
}
.goal-bar-strip {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: #64748b;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 6px 10px;
  max-width: 100%;
  overflow: hidden;
}
.goal-glyph {
  color: #6366f1;
  flex-shrink: 0;
}
.goal-phase-label {
  flex-shrink: 0;
  font-weight: 500;
  color: #475569;
}
.goal-stage-badge {
  flex-shrink: 0;
  font-size: 11px;
  color: #6366f1;
  background: #eef2ff;
  border: 1px solid #c7d2fe;
  border-radius: 4px;
  padding: 0 6px;
  line-height: 18px;
}
.goal-objective {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.goal-edit-input {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  border: 1px solid #6366f1;
  border-radius: 4px;
  padding: 2px 6px;
  outline: none;
}
.goal-actions {
  flex-shrink: 0;
  display: flex;
  gap: 2px;
}
.goal-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border: none;
  background: transparent;
  color: #94a3b8;
  border-radius: 4px;
  cursor: pointer;
  font-size: 13px;
}
.goal-action-btn:hover:not(:disabled) {
  background: #e2e8f0;
  color: #475569;
}
.goal-action-btn:disabled {
  opacity: 0.4;
  cursor: default;
}
</style>