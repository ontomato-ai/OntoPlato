<template>
  <div class="conv-list">
    <!-- 头部合并成一行（用户 2026-09-25）：新建会话 / 已归档 / 搜索。
         点搜索时同一行换成输入框，仍然是"一行"。 -->
    <div class="conv-header">
      <template v-if="!searchOpen">
        <button
          class="conv-head-btn conv-head-btn--primary"
          type="button"
          :aria-label="$t('新建会话')"
          @click="$emit('create')"
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            aria-hidden="true"
          >
            <path d="M8 3.5v9M3.5 8h9" stroke-linecap="round" />
          </svg>
          <span>{{ $t('新建会话') }}</span>
        </button>
        <a-popover
          v-model:open="archivedOpen"
          trigger="click"
          placement="bottomRight"
          overlay-class-name="conv-archived-overlay"
        >
          <template #content>
            <div class="conv-archived-panel">
              <div class="conv-archived-head"> {{ $t('已归档会话') }} </div>
              <div
                v-if="!archivedList.length"
                class="conv-archived-empty"
              > {{ $t('暂无归档会话') }} </div>
              <div
                v-for="conv in archivedList"
                :key="conv.conversation_id"
                class="conv-archived-item"
              >
                <span class="conv-archived-title">{{ conv.title || $t('未命名会话') }}</span>
                <button
                  class="conv-archived-restore"
                  type="button"
                  @click="restoreArchived(conv.conversation_id)"
                > {{ $t('恢复') }} </button>
              </div>
            </div>
          </template>
          <button
            class="conv-head-btn"
            type="button"
            :aria-label="$t('已归档会话')"
            :title="$t('已归档会话')"
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              stroke-width="1.5"
              aria-hidden="true"
            >
              <path d="M2 5.5h12v8H2z" stroke-linejoin="round" />
              <path d="M1.5 3h13v2.5h-13z" stroke-linejoin="round" />
              <path d="M6.5 8.5h3" stroke-linecap="round" />
            </svg>
          </button>
        </a-popover>
        <!-- 定时任务：从上方菜单栏挪到这里，和「已归档」图标并排（用户 2026-09-25）。
             权限不足或工作台没注册处理函数时（插件页）不显示死入口。 -->
        <button
          v-if="showScheduledTasks"
          class="conv-head-btn"
          :class="{ active: scheduledTasksActive }"
          type="button"
          :aria-label="$t('定时任务')"
          :title="$t('定时任务')"
          @click="$emit('openScheduledTasks')"
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            aria-hidden="true"
          >
            <circle cx="8" cy="8" r="5.4" />
            <path d="M8 4.8V8l2.2 1.4" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
        <button
          class="conv-head-btn"
          type="button"
          :aria-label="$t('搜索会话')"
          :title="$t('搜索会话')"
          @click="toggleSearch"
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            aria-hidden="true"
          >
            <circle
              cx="7"
              cy="7"
              r="4.2"
            />
            <path d="M10.2 10.2L14 14" stroke-linecap="round" />
          </svg>
        </button>
      </template>
      <template v-else>
        <input
          ref="searchInputRef"
          v-model="search"
          class="conv-search conv-search--row"
          type="search"
          :placeholder="$t('搜索会话')"
          @keydown.esc="closeSearch"
        />
        <button
          class="conv-head-btn"
          type="button"
          :aria-label="$t('关闭搜索')"
          :title="$t('关闭搜索')"
          @click="closeSearch"
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            stroke-width="1.6"
            aria-hidden="true"
          >
            <path d="M4 4l8 8M12 4l-8 8" stroke-linecap="round" />
          </svg>
        </button>
      </template>
    </div>

    <div
      ref="itemsEl"
      class="conv-items"
      :class="{ 'is-virtual': virtualEnabled }"
      @scroll.passive="onListScroll"
    >
      <div v-if="showInitialLoading" class="conv-empty">{{ $t('加载会话中...') }}</div>
      <!-- 窗口化时用占位块撑出真实高度（滚动条/定位与全量渲染一致） -->
      <div v-if="virtualEnabled && virtualOffsetY" class="conv-v-spacer" :style="{ height: `${virtualOffsetY}px` }" />
      <button
        v-for="conv in renderedList"
        :key="conv.conversation_id"
        class="conv-item"
        :class="{ active: conv.conversation_id === activeId, pinned: conv.is_pinned }"
        type="button"
        @click="$emit('select', conv.conversation_id)"
      >
        <span class="conv-item-body">
          <span class="conv-item-title-row">
            <!-- 用户 2026-09-30（对齐 deepseek-harness）：标题前**固定留出一个"点槽"** ——
                 没有点时就是空白（保证所有标题左对齐、不会因有无点而左右跳动）；
                 有点时在槽内显示：进行中＝**绿点**、待确认＝**黄点**、已结束但**未读**＝**黄点**、已读＝无点。
                 灰色（已结束）点彻底不再使用。 -->
            <span class="conv-status-slot" aria-hidden="true">
              <span
                v-if="dotKind(conv)"
                class="conv-status-dot"
                :class="`conv-status-${dotKind(conv)}`"
                :title="dotLabel(conv)"
                :aria-label="dotLabel(conv)"
              />
            </span>
            <span class="conv-item-title" :class="{ 'is-unread': hasUnread(conv) }">{{ conv.title || $t('未命名会话') }}</span>
            <span v-if="conv.is_pinned" class="conv-pin-mark" :title="$t('已置顶')">★</span>
          </span>
        </span>
        <!-- 用户 2026-09-30：时间从标题下方**挪到每一行的右侧**（原来在标题下面另起一行，行更高更挤）。 -->
        <span v-if="formatTime(conv.last_message_at || conv.updated_at || conv.created_at)" class="conv-item-time">
          {{ formatTime(conv.last_message_at || conv.updated_at || conv.created_at) }}
        </span>
        <!-- 未读不再用圆点表示（用户要求右侧不要圆点状态），改为标题加粗（见 .conv-item-title.is-unread）。 -->
        <!-- 会话不可删除，只能归档（用户 2026-09-25） -->
        <span
          class="conv-archive-btn"
          role="button"
          :title="$t('归档会话')"
          :aria-label="$t('归档会话')"
          tabindex="0"
          @click.stop="$emit('archive', conv.conversation_id, $event)"
          @keydown.enter.stop.prevent="$emit('archive', conv.conversation_id, $event)"
        >
          <svg
            width="13"
            height="13"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
            aria-hidden="true"
          >
            <path d="M2 5.5h12v8H2z" stroke-linejoin="round" />
            <path d="M1.5 3h13v2.5h-13z" stroke-linejoin="round" />
            <path d="M6.5 8.5h3" stroke-linecap="round" />
          </svg>
        </span>
      </button>
      <div v-if="virtualEnabled && virtualBottomHeight" class="conv-v-spacer" :style="{ height: `${virtualBottomHeight}px` }" />
      <!-- 分页（用户 2026-10-16）：还有下一页时给出口；滚到接近底部 / 视口没填满会自动加载 -->
      <div v-if="hasMore || loadingMore" class="conv-load-more">
        <button
          v-if="hasMore && !loadingMore"
          type="button"
          class="conv-load-more-btn"
          @click="$emit('loadMore')"
        >{{ $t('加载更多会话') }}</button>
        <span v-else class="conv-load-more-hint">{{ $t('正在加载更多会话…') }}</span>
      </div>
      <div v-if="!loading && !filteredList.length" class="conv-empty">{{ $t('暂无会话') }}</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { formatAppDate, parseAppTimestamp } from '@/utils/time.js'
import {
  conversationStatusIndicator,
  hasUnreadWorkbenchConversation,
} from '@/stores/ai-runtime-helpers'
import {
  CONVERSATION_ROW_HEIGHT,
  VIRTUAL_THRESHOLD,
  computeVirtualWindow,
} from '@/utils/virtualWindow.js'
import { t } from '@/i18n'

const props = defineProps<{
  conversations: any[]
  /** 已归档会话（用户 2026-09-25：会话只能归档不能删除，归档的从这里恢复）。 */
  archivedConversations?: any[]
  /** 是否显示「定时任务」入口（用户 2026-09-25：从菜单栏挪到这一行；无权限/无处理函数时不显示）。 */
  showScheduledTasks?: boolean
  /** 「定时任务」入口是否处于选中态（右栏当前停在任务中心）。 */
  scheduledTasksActive?: boolean
  activeId?: string | null
  loading?: boolean
  /** 头部形态：'title'（默认，标题 + 小加号，独立 AI 工作台页用）
   *  | 'new-button'（项目左栏用；用户 2026-09-25 起头部合并为「新建/已归档/搜索」一行）。 */
  headerVariant?: 'title' | 'new-button'
  /** 还有下一页会话（用户 2026-10-16：左栏分页，宿主从 store 的 has_more 传下来）。 */
  hasMore?: boolean
  /** 正在加载下一页（显示加载中而不是按钮）。 */
  loadingMore?: boolean
}>()

const emit = defineEmits<{
  (e: 'select', id: string): void
  (e: 'create'): void
  (e: 'archive', id: string, event: MouseEvent | KeyboardEvent): void
  (e: 'restore', id: string): void
  (e: 'openScheduledTasks'): void
  /** 请求加载下一页会话（宿主调 store.loadMore…）。 */
  (e: 'loadMore'): void
}>()

const search = ref('')
const searchOpen = ref(false)
const searchInputRef = ref<HTMLInputElement | null>(null)
const archivedOpen = ref(false)
const archivedList = computed(() => props.archivedConversations || [])

function toggleSearch() {
  searchOpen.value = true
  nextTick(() => searchInputRef.value?.focus())
}

function closeSearch() {
  searchOpen.value = false
  search.value = ''
}

function restoreArchived(conversationId: string) {
  archivedOpen.value = false
  emit('restore', conversationId)
}

const filteredList = computed(() => {
  const q = search.value.trim().toLowerCase()
  const list = props.conversations || []
  if (!q) return list
  return list.filter((item) => [
    item.title,
    item.conversation_id,
    item.current_summary,
  ].some((value) => String(value || '').toLowerCase().includes(q)))
})
const showInitialLoading = computed(() => Boolean(props.loading && !filteredList.value.length))

/**
 * **会话列表窗口化**（用户 2026-10-16：会话很多时列表要虚拟滚动）。
 *
 * 口径：条数 ≤ `VIRTUAL_THRESHOLD`（60）时**完全不启用**（普通渲染，行为零变化）；
 * 超过阈值才只渲染可视窗口 ± overscan，用上下两个占位块撑出总高度，滚动条与定位保持真实。
 * 行高由 `.conv-items.is-virtual .conv-item { height: 36px }` 固定，避免动态测量抖动。
 */
const itemsEl = ref<HTMLElement | null>(null)
const listScrollTop = ref(0)
const listViewportHeight = ref(0)
const virtualEnabled = computed(() => filteredList.value.length > VIRTUAL_THRESHOLD)
const virtualWindow = computed(() => computeVirtualWindow({
  scrollTop: listScrollTop.value,
  viewportHeight: listViewportHeight.value,
  rowHeight: CONVERSATION_ROW_HEIGHT,
  total: virtualEnabled.value ? filteredList.value.length : 0,
}))
const renderedList = computed(() => (
  virtualEnabled.value
    ? filteredList.value.slice(virtualWindow.value.start, virtualWindow.value.end)
    : filteredList.value
))
const virtualOffsetY = computed(() => (virtualEnabled.value ? virtualWindow.value.offsetY : 0))
const virtualBottomHeight = computed(() => (
  virtualEnabled.value
    ? Math.max(0, virtualWindow.value.totalHeight - virtualOffsetY.value - renderedList.value.length * CONVERSATION_ROW_HEIGHT)
    : 0
))

function syncListMetrics() {
  const el = itemsEl.value
  if (!el) return
  listScrollTop.value = el.scrollTop || 0
  listViewportHeight.value = el.clientHeight || 0
}

/** 滚到接近底部（或列表还没填满视口）时自动请求下一页；`loadingMore` 期间不重复触发。 */
function maybeLoadMore() {
  if (!props.hasMore || props.loadingMore) return
  const el = itemsEl.value
  if (!el) return
  const nearBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 120
  const notScrollable = el.scrollHeight <= el.clientHeight + 8
  if (nearBottom || notScrollable) emit('loadMore')
}

let listResizeObserver: ResizeObserver | null = null
onMounted(() => {
  syncListMetrics()
  const el = itemsEl.value
  if (el && typeof ResizeObserver !== 'undefined') {
    listResizeObserver = new ResizeObserver(() => syncListMetrics())
    listResizeObserver.observe(el)
  }
})
onBeforeUnmount(() => {
  listResizeObserver?.disconnect()
  listResizeObserver = null
})
// 列表变长/搜索过滤变化后，视口高度与滚动位置都要重新对齐一次
function onListScroll() {
  syncListMetrics()
  maybeLoadMore()
}

// 首屏数据到达 / 翻页到达后：视口还没被填满就继续补下一页（只补到填满为止，不会无限循环）
watch(
  () => [filteredList.value.length, props.hasMore, props.loadingMore],
  () => {
    nextTick(() => {
      syncListMetrics()
      maybeLoadMore()
    })
  },
  { immediate: true },
)

function hasUnread(conv: any) {
  return hasUnreadWorkbenchConversation(conv, props.activeId)
}

/**
 * 用户 2026-09-30（对齐 deepseek-harness）：**只保留两种点**——
 * - `running` → **绿点**（正在进行）
 * - `waiting` → **黄点**（待用户确认）
 * - 已结束但**未读** → 也用**黄点**（提醒有新内容）
 * - 其余（已读的已结束会话）→ 返回空串 = 点槽留白（不再有灰点）
 */
function dotKind(conv: any) {
  const key = conversationStatusIndicator(conv).key
  if (key === 'running') return 'running'
  if (key === 'waiting') return 'waiting'
  // 用户 2026-10-09：已结束且**未读** → 绿点（unread）；进行中改由 spinner 表达（见 dotKind 返回值）。
  return hasUnread(conv) ? 'unread' : ''
}

function dotLabel(conv: any) {
  const key = conversationStatusIndicator(conv).key
  if (key === 'running') return t('进行中')
  if (key === 'waiting') return t('等待确认')
  return t('未读')
}

function formatTime(ts: string) {
  if (!ts) return ''
  const timestamp = parseAppTimestamp(ts, NaN)
  if (!Number.isFinite(timestamp)) return ''
  const diff = Date.now() - timestamp
  if (diff < 60000) return t('刚刚')
  if (diff < 3600000) return t('{0}分钟前', [Math.floor(diff / 60000)])
  if (diff < 86400000) return t('{0}小时前', [Math.floor(diff / 3600000)])
  return formatAppDate(timestamp)
}
</script>

<style scoped>
.conv-list { display: flex; flex-direction: column; height: 100%; min-height: 0; overflow: hidden; }
.conv-header { display: flex; align-items: center; gap: 3px; padding: 8px 10px; border-bottom: 1px solid rgba(226, 232, 240, .82); flex-shrink: 0; }
.conv-title-row { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.conv-title { font-size: 14px; font-weight: 800; color: #111827; }
.conv-new-btn { width: 28px; height: 28px; border: 1px solid #dbe3ef; border-radius: 8px; background: #fff; cursor: pointer; color: #4f46e5; font-size: 18px; line-height: 1; }
.conv-new-btn:hover { background: var(--color-accent-soft, #eef2ff); border-color: var(--color-accent-border, #c7d2fe); }
/* 整行「新建会话」：占满左栏宽度、横排图标+文字（用户 2026-09-25） */
.conv-new-btn--wide {
  width: 100%;
  height: 34px;
  margin-bottom: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
}
.conv-new-btn--wide svg { flex: 0 0 auto; }
.conv-search { width: 100%; border: 1px solid #e5e7eb; border-radius: 8px; padding: 7px 9px; font-size: 13px; outline: none; background: #fff; }
.conv-search:focus { border-color: var(--color-accent-border, #c7d2fe); box-shadow: 0 0 0 3px rgba(96,165,250,.12); }
.conv-items { flex: 1; min-height: 0; overflow-y: auto; padding: 8px 8px 10px; }

/* 会话列表窗口化（用户 2026-10-16）：行高固定，窗口外的行不渲染，由上下占位块撑出真实滚动高度。
   只在条数超过阈值时启用（`.is-virtual`），小列表保持原样。 */
.conv-v-spacer { flex: 0 0 auto; width: 100%; pointer-events: none; }

/* 分页出口（用户 2026-10-16）：会话很多时的"加载更多"，与列表同宽、居中轻量样式。 */
.conv-load-more {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 8px 0 4px;
}
.conv-load-more-btn {
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  padding: 4px 12px;
  background: #fff;
  color: #64748b;
  font-size: 12px;
  cursor: pointer;
  transition: border-color .14s ease, color .14s ease, background-color .14s ease;
}
.conv-load-more-btn:hover { border-color: #c7d2fe; color: #4f46e5; background: #f8faff; }
.conv-load-more-hint { color: #94a3b8; font-size: 12px; }
.conv-items.is-virtual .conv-item {
  height: 36px;
  box-sizing: border-box;
  overflow: hidden;
}
.conv-item { width: 100%; display: flex; align-items: center; gap: 7px; padding: 6px 8px; border: 1px solid transparent; border-radius: 8px; background: transparent; text-align: left; cursor: pointer; }
.conv-item:hover { background: rgba(241, 245, 249, .88); }
.conv-item.pinned { background: #fffaf0; border-color: #fdecc8; }
.conv-item.pinned:hover { background: #fff4dc; border-color: #f8d99a; }
/* 选中态：只留浅靛蓝底 + 描边，去掉投影（用户 2026-09-25：不要乱七八糟的阴影） */
.conv-item.active { background: var(--color-accent-soft, #eef2ff); border-color: #c7d2fe; }
.conv-item.active.pinned { background: var(--color-accent-soft, #eef2ff); border-color: #c7d2fe; }
.conv-item-body { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 2px; }
.conv-item-title-row { min-width: 0; display: flex; align-items: center; gap: 5px; }
/* 状态点配色统一到系统色板（用户 2026-09-25）：
   进行中 = 系统靛蓝（保留脉冲），等待确认 = 系统琥珀，已结束 = 石板灰。不用绿色。 */
.conv-status-dot { width: 7px; height: 7px; flex: 0 0 7px; border-radius: 50%; background: #94a3b8; }
.conv-status-dot.conv-status-running { background: #4f46e5; box-shadow: 0 0 0 3px rgba(79, 70, 229, .14); animation: conv-status-pulse 1.6s ease-in-out infinite; }
.conv-status-dot.conv-status-waiting { background: #d97706; box-shadow: 0 0 0 3px rgba(217, 119, 6, .14); animation: conv-status-pulse 1.6s ease-in-out infinite; }
.conv-status-dot.conv-status-ended { background: #94a3b8; }
.conv-item-title { min-width: 0; font-size: 13px; font-weight: 400; color: #334155; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-pin-mark { flex-shrink: 0; font-size: 11px; color: #d97706; line-height: 1; transform: translateY(-.5px); }
.conv-item-meta { display: flex; align-items: center; gap: 6px; min-width: 0; font-size: 11px; color: #94a3b8; }
.conv-item-time { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-unread-dot { width: 7px; height: 7px; border-radius: 50%; background: #4f46e5; flex-shrink: 0; }
.conv-archive-btn { width: 22px; height: 22px; border-radius: 6px; display: inline-flex; align-items: center; justify-content: center; opacity: 0; color: #94a3b8; flex-shrink: 0; cursor: pointer; }
.conv-item:hover .conv-archive-btn { opacity: 1; }
.conv-archive-btn:hover { background: #eef2ff; color: #4338ca; }

/* 头部一行三项（用户 2026-09-25）：新建会话 / 已归档 / 搜索 */
/* 头部一行三项（用户 2026-09-25）：新建会话是唯一显眼的按钮；
   已归档 / 搜索都做低调的"幽灵按钮"（无边框、灰字，hover 才浮出底色）。 */
.conv-head-btn {
  flex: 0 0 auto;
  height: 30px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  /* 图标按钮（归档/定时任务/搜索）挨紧一点，把横向空间让给「新建会话」（用户 2026-09-25） */
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  color: #94a3b8;
  font-size: 12.5px;
  cursor: pointer;
  transition: background-color .16s ease, color .16s ease;
}
.conv-head-btn:hover { background: #f1f5f9; color: #475569; }
.conv-head-btn.active { background: #eef2ff; color: #4338ca; }
/* 主按钮：新建会话（左栏里最显眼的一个） */
.conv-head-btn--primary {
  flex: 1 1 auto;
  min-width: 0;
  justify-content: flex-start;
  padding: 0 12px;
  border-color: var(--color-accent-border);
  background: var(--color-accent-soft);
  color: var(--color-accent-hover);
  font-weight: 500;
}
.conv-head-btn--primary:hover { background: var(--color-accent-soft-hover); border-color: var(--color-accent-border); color: var(--color-accent-active); }
.conv-head-btn--primary span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 已归档入口不再显示数量（用户 2026-09-25） */
.conv-search--row { flex: 1 1 auto; min-width: 0; }
.conv-search--row { flex: 1 1 auto; min-width: 0; }

/* 已归档弹框：小面板，逐条「恢复」 */
.conv-archived-panel { width: 260px; max-height: 320px; display: flex; flex-direction: column; gap: 4px; }
.conv-archived-head { padding: 2px 4px 6px; color: #475569; font-size: 12.5px; font-weight: 600; }
.conv-archived-empty { padding: 10px 4px; color: #94a3b8; font-size: 12.5px; }
.conv-archived-item { display: flex; align-items: center; gap: 8px; padding: 6px 6px 6px 8px; border-radius: 8px; }
.conv-archived-item:hover { background: #f8fafc; }
.conv-archived-title { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #334155; font-size: 12.5px; }
.conv-archived-restore { flex: 0 0 auto; height: 24px; padding: 0 10px; border: 1px solid #c7d2fe; border-radius: 999px; background: #eef2ff; color: #4338ca; font-size: 12px; cursor: pointer; }
.conv-archived-restore:hover { background: #e0e7ff; }
.conv-empty { padding: 24px 12px; text-align: center; color: #94a3b8; font-size: 13px; }
@keyframes conv-status-pulse { 0%, 100% { opacity: 1; } 50% { opacity: .45; } }

</style>





<style scoped>
/* 用户 2026-09-30：会话列表**极致简单化**（对齐 deepseek-harness）——
   ①默认不显示任何状态点（灰点去掉）；②进行中＝一个空心圆圈；③待确认＝闪烁黄点；
   ④时间移到行右侧；⑤未读改为标题加粗（不再用圆点）。 */
.conv-item {
  display: flex;
  align-items: center;
  gap: 8px;
}
.conv-item-body { flex: 1 1 auto; min-width: 0; }
.conv-item-title-row { display: flex; align-items: center; gap: 6px; min-width: 0; }

/* 状态标记：默认隐藏（元素本身在有状态时才渲染，这里再兜一层） */
.conv-status-dot { display: none; }
/* 进行中：空心圆圈（无光晕、无脉冲，简单一个圈） */
.conv-status-dot.conv-status-running {
  display: inline-block;
  width: 10px; height: 10px; flex: 0 0 10px;
  border-radius: 50%;
  background: transparent;
  border: 2px solid #4f46e5;
  box-shadow: none;
  animation: none;
}
/* 待确认：闪烁的黄点 */
.conv-status-dot.conv-status-waiting {
  display: inline-block;
  width: 8px; height: 8px; flex: 0 0 8px;
  border-radius: 50%;
  background: #f59e0b;
  border: 0;
  box-shadow: none;
  animation: conv-waiting-blink 1s steps(1, end) infinite;
}
.conv-status-dot.conv-status-ended { display: none; }
@keyframes conv-waiting-blink { 0%, 49% { opacity: 1; } 50%, 100% { opacity: .15; } }

/* 时间：行右侧、贴齐，字号更小、颜色更淡 */
.conv-item-time {
  flex: 0 0 auto;
  margin-left: auto;
  font-size: 11px;
  line-height: 16px;
  color: #94a3b8;
  white-space: nowrap;
}

/* 未读：标题加粗（替代原来的圆点） */
.conv-item-title.is-unread { font-weight: 650; color: #0f172a; }
/* 原来的未读圆点已不再渲染，这里显式隐藏，避免残留样式 */
.conv-unread-dot { display: none; }
</style>

<style scoped>
/* 用户 2026-09-30：让行的**时间真正贴右** —— 归档按钮原来在流里占位（实测时间距行右 39px）。
   改为悬浮在行右侧（hover 才显形），不占流；时间因此可以贴齐右边缘。 */
.conv-item { position: relative; }
.conv-item .conv-archive-btn {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  background: #fff;
}
.conv-item:hover .conv-archive-btn { background: #f1f5f9; }
.conv-item-time { margin-right: 2px; }
</style>

<style scoped>
/* 用户 2026-09-30：**待确认的黄点不再闪烁**（对齐 deepseek-harness：一个静态色点即可表达状态，
   闪烁反而吵）。运行中的空心圆圈本来就不闪（animation: none）。 */
.conv-status-dot.conv-status-waiting {
  animation: none !important;
}
</style>

<style scoped>
/* 用户 2026-09-30：**会话标题不再随状态改变字重** —— 之前"未读"会把标题加粗到 650，
   选中项也容易被误认为更重；现在统一 400 / 统一字色，状态只靠**底色与左侧状态点**表达。
   （未读信号不再通过字重区分；`.is-unread` 类保留在模板里只作为语义标记，不再有视觉差异。） */
.conv-item-title,
.conv-item-title.is-unread,
.conv-item.active .conv-item-title {
  font-weight: 400 !important;
  color: #080808 !important;
}
</style>


<style scoped>
/* 用户 2026-09-30（对齐 deepseek-harness，覆盖上面旧的点样式）：
   · **点槽固定宽度** —— 没有点时留白，保证所有标题左对齐、不会因有无点而左右跳动；
   · 进行中 = **绿点**（原来是靛蓝）、待确认 / 未读 = **黄点**、已读的已结束会话 = 无点；
   · 灰色（已结束）点不再使用。 */
.conv-status-slot {
  flex: 0 0 10px;
  width: 10px;
  height: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.conv-status-dot {
  width: 7px;
  height: 7px;
  flex: 0 0 7px;
  border-radius: 50%;
}
.conv-status-dot.conv-status-running {
  background: #16a34a;
  box-shadow: 0 0 0 3px rgba(22, 163, 74, .14);
}
.conv-status-dot.conv-status-waiting {
  background: #d97706;
  box-shadow: 0 0 0 3px rgba(217, 119, 6, .14);
}
.conv-status-dot.conv-status-ended { display: none; }
</style>

<style scoped>
/* 用户 2026-09-30（补）：①显式显示，避免被上面的 `.conv-status-dot { display:none }` 兜底藏掉；
   ②黄点**静态**（不再闪烁）—— 它现在同时表示"待确认"和"未读提醒"，闪烁会很吵。 */
.conv-status-dot { display: inline-block; }
.conv-status-dot.conv-status-running,
.conv-status-dot.conv-status-waiting {
  display: inline-block;
  width: 7px;
  height: 7px;
  flex: 0 0 7px;
  border: 0;
  border-radius: 50%;
  animation: none;
}
.conv-status-dot.conv-status-running {
  background: #16a34a;
  box-shadow: 0 0 0 3px rgba(22, 163, 74, .14);
}
.conv-status-dot.conv-status-waiting {
  background: #d97706;
  box-shadow: 0 0 0 3px rgba(217, 119, 6, .14);
}
.conv-status-dot.conv-status-ended { display: none; }
</style>

<style scoped>
/* 用户 2026-10-09：**左侧对话列表**三处调整（实测依据：容器 236px、item 220px、
   标题被挤到只到 111px、时间占到 217px、滚动条实占 0px 但用户环境观感偏宽）。
   ① 收窄右内边距，把空间让给会话标题；② 时间字号 11 → 10px；
   ③ 该区域显式声明**系统统一**的细滚动条（5px、overlay 语义，与 global.css 一致）。 */
.conv-items {
  padding-right: 3px;
  scrollbar-width: thin;
  scrollbar-color: transparent transparent;
}
.conv-items::-webkit-scrollbar {
  width: 5px;
  height: 5px;
}
.conv-items::-webkit-scrollbar-track,
.conv-items::-webkit-scrollbar-corner {
  background: transparent;
}
.conv-items::-webkit-scrollbar-thumb {
  background: transparent;
  border-radius: 999px;
}
.conv-items:hover::-webkit-scrollbar-thumb {
  background: rgba(148, 163, 184, 0.36);
}
.conv-item {
  padding-right: 6px;
}
.conv-item-time {
  font-size: 10px;
  line-height: 1.2;
}
</style>

<style scoped>
/* 用户 2026-10-09：**行前状态点去掉光晕，改成简单实心圆点**。
   原来是 `box-shadow: 0 0 0 3px rgba(..., .14)` 的 3px 光环 + running/waiting 的脉冲/闪烁动效，
   看起来"发光"；现在只保留实心点，状态靠**颜色**区分（靛蓝=执行中、琥珀=等待、灰=已结束）。
   注：本段在文件末尾，与上方同名选择器同特异性、后者生效。 */
.conv-status-dot,
.conv-status-dot.conv-status-running,
.conv-status-dot.conv-status-waiting,
.conv-status-dot.conv-status-ended {
  box-shadow: none;
  animation: none;
  background-clip: padding-box;
}
.conv-status-dot.conv-status-running { background: #4f46e5; }
.conv-status-dot.conv-status-waiting { background: #d97706; }
.conv-status-dot.conv-status-ended { background: #94a3b8; }
</style>


<style scoped>
/* 用户 2026-10-09（对齐 deepseek-harness 的语义）：
   ① **进行中 = 转圈圈**（细环 spinner，不再用圆点、也不发光）；
   ② **绿点 = 会话已结束且未读**；
   ③ 等待用户确认 = 琥珀实心点（不变）；已结束且已读 = 不显示。
   本段在文件末尾，覆盖上方同名规则（同为 scoped，同特异性时后者生效）。 */
.conv-status-dot.conv-status-running {
  width: 11px;
  height: 11px;
  flex: 0 0 11px;
  background: transparent;
  border: 1.5px solid var(--color-accent-border);
  border-top-color: var(--color-accent);
  border-radius: 50%;
  box-shadow: none;
  animation: conv-status-spin .7s linear infinite;
}
@keyframes conv-status-spin {
  to { transform: rotate(360deg); }
}
.conv-status-dot.conv-status-unread {
  background: #22c55e;
  box-shadow: none;
  animation: none;
}
.conv-status-dot.conv-status-waiting {
  background: #d97706;
  box-shadow: none;
  animation: none;
}
.conv-status-dot.conv-status-ended {
  display: none;
}
@media (prefers-reduced-motion: reduce) {
  .conv-status-dot.conv-status-running { animation: none; }
}

/* 对齐 OntoPlato 规范与运维诊断左栏风格（14px 标题，#080808 纯正字色，#666666 / #999999 次级文字） */
.conv-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}
.conv-item:hover {
  background: rgba(0, 0, 0, 0.04);
}
.conv-item.active {
  background: rgba(0, 0, 0, 0.07);
  border-color: transparent;
  color: #080808;
}
.conv-item-title {
  min-width: 0;
  font-size: 14px;
  font-weight: 400;
  color: #080808;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.conv-item.active .conv-item-title {
  font-weight: 600;
}
.conv-item-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 12px;
  color: #999999;
}
.conv-new-btn--wide {
  width: 100%;
  height: 34px;
  margin-bottom: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 500;
  background: #ffffff;
  border: 1px solid #e3e3e3;
  color: #080808;
  border-radius: 6px;
  box-shadow: none;
  cursor: pointer;
}
.conv-new-btn--wide:hover {
  background: rgba(0, 0, 0, 0.04);
  border-color: #d1d5db;
}
.conv-new-btn--wide svg {
  color: #0869ed;
}
.conv-head-btn--ghost {
  color: #666666;
}
.conv-head-btn--ghost:hover {
  background: rgba(0, 0, 0, 0.05);
  color: #080808;
}

</style>



