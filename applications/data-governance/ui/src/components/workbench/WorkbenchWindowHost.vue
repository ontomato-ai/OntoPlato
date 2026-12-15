<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { isClosablePanel, resolvePanelTitle } from './panelRegistry.js'

/**
 * 右栏工作台的标签页宿主（方案 §10.5）。
 *
 * 只负责标签栏与内容槽；面板内容由宿主（ProjectLayout）决定：
 * routeBacked 面板放 `<router-view>`，其余放注册表对应组件。
 * 所有标签单例（D17），默认标签不可关闭。
 */
const props = defineProps({
  panels: { type: Array, default: () => [] },
  active: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  // Fused module: one workbench at a time, so the tab strip is redundant.
  single: { type: Boolean, default: false },
})

const emit = defineEmits(['select', 'close', 'close-others', 'close-all', 'refresh'])

const tabs = computed(() => (props.panels || []).map(key => ({
  key,
  title: resolvePanelTitle(key),
  closable: isClosablePanel(key),
  active: key === props.active,
})))

function handleSelect(key) {
  if (key !== props.active) emit('select', key)
}

/**
 * 顶栏标签横向滚动（用户 2026-09-25）：标签多到放不下时，
 * 鼠标上下滚轮直接推横向滚动（不用按 Shift，也不用去够细滚动条）。
 */
function handleTabsWheel(event) {
  const el = event.currentTarget
  if (!el) return
  // 上下滚轮推横向滚动（模板上有 .prevent，这里只管位移）
  const delta = Math.abs(event.deltaY) >= Math.abs(event.deltaX) ? event.deltaY : event.deltaX
  if (delta) el.scrollLeft += delta
}

const tabScrollRef = ref(null)

/**
 * 用户 2026-09-30：**标签多时自动把当前标签滚进可视区**。
 * 原来只有"滚轮推横向"，从用户菜单/深链打开靠后的标签时，它可能停在可视区之外，用户看不到当前在哪一页。
 * 口径（尽量少滚，避免整条乱滑）：已在可视区内就不动；在左侧就对到左、在右侧就对到右，各留 8px 余量。
 */
function scrollActiveTabIntoView(behavior = 'smooth') {
  const el = tabScrollRef.value
  if (!el) return
  const target = el.querySelector('.window-tab.active')
  if (!target) return
  const pad = 8
  const left = target.offsetLeft
  const right = left + target.offsetWidth
  const viewLeft = el.scrollLeft
  const viewRight = viewLeft + el.clientWidth
  if (left < viewLeft + 1) el.scrollTo({ left: Math.max(0, left - pad), behavior })
  else if (right > viewRight - 1) el.scrollTo({ left: right - el.clientWidth + pad, behavior })
}

// 当前标签变化、或标签数量变化（新开/关闭）时都校正一次滚动位置。
watch(() => [props.active, props.panels.length], async () => {
  await nextTick()
  scrollActiveTabIntoView()
})
onMounted(async () => {
  await nextTick()
  // 首次挂载（含刷新后恢复的标签集）直接对位，不要动画
  scrollActiveTabIntoView('auto')
})

function handleClose(key, event) {
  event?.stopPropagation?.()
  emit('close', key)
}

/** 标签右键菜单（用户 2026-09-25）：关闭当前 / 关闭其他 / 关闭所有。 */
function handleContextMenu({ key }, tabKey) {
  if (key === 'refresh') emit('refresh', tabKey)
  else if (key === 'close') emit('close', tabKey)
  else if (key === 'close-others') emit('close-others', tabKey)
  else if (key === 'close-all') emit('close-all')
}
</script>

<template>
  <div
    class="window-host"
    data-onboarding="workbench-host"
    data-ai-guide="workbench-host"
    :data-panel-count="tabs.length"
    :data-active-panel="active"
  >

    <div v-if="!single" class="window-host-tabs">
      <!-- 只有标签在滑动区里（用户 2026-09-25）：右侧图标不随标签一起滚走 -->
      <div
        ref="tabScrollRef"
        class="window-tabs-scroll"
        role="tablist"
        :aria-label="$t('工作台面板')"
        @wheel.prevent="handleTabsWheel"
      >
        <a-dropdown
          v-for="tab in tabs"
          :key="tab.key"
          :trigger="['contextmenu']"
          placement="bottomLeft"
        >
          <button
            type="button"
            role="tab"
            class="window-tab"
            :class="{ active: tab.active }"
            :aria-selected="tab.active ? 'true' : 'false'"
            :title="tab.title"
            @click="handleSelect(tab.key)"
          >
            <span class="window-tab-title">{{ tab.title }}</span>
            <span
              v-if="tab.closable"
              class="window-tab-close"
              role="button"
              :aria-label="$t('关闭面板')"
              @click="handleClose(tab.key, $event)"
            >×</span>
          </button>
          <template #overlay>
            <a-menu @click="handleContextMenu($event, tab.key)">
              <!-- 刷新当前面板（用户 2026-09-25）：右栏里的刷新入口统一收在这里（标签内不再放刷新按钮） -->
              <a-menu-item key="refresh"> {{ $t('刷新') }} </a-menu-item>
              <a-menu-item key="close"> {{ $t('关闭当前') }} </a-menu-item>
              <a-menu-item key="close-others"> {{ $t('关闭其他') }} </a-menu-item>
              <a-menu-item key="close-all"> {{ $t('关闭所有') }} </a-menu-item>
            </a-menu>
          </template>
        </a-dropdown>
        <span
          v-if="loading"
          class="window-tab-loading"
        >{{ $t('加载中…') }}</span>
      </div>
      <!-- 尾部动作：固定在右侧、不参与滑动，用圆角边框圈起来（用户 2026-09-25） -->
      <div class="window-tabs-actions">
        <slot name="tabs-extra" />
      </div>
    </div>
    <div class="window-host-body">
      <slot />
    </div>
  </div>
</template>

<style scoped>
.window-host {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.window-host-tabs {
  flex: 0 0 auto;
  /* 与左栏顶部行、中栏会话标题行同高（三栏顶部对齐，用户 2026-09-25） */
  height: var(--shell-top-height, 48px);
  box-sizing: border-box;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 8px;
  border-bottom: 1px solid #e2e8f0;
  background: #fff;
}

/* 标签滑动区：只有标签会左右滚动（用户 2026-09-25） */
.window-tabs-scroll {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 2px;
  overflow-x: auto;
  scrollbar-width: none;
}
.window-tabs-scroll::-webkit-scrollbar { display: none; }

/* 尾部动作（全屏 / 新增等）：固定在右侧不随滑动，用圆角边框圈起来 */
.window-tabs-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
}

.window-tab {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  /* 胶囊（用户 2026-09-25）：与左栏胶囊/按钮同一套观感 */
  padding: 0 8px 0 14px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  color: #94a3b8;
  font-size: 13px;
  cursor: pointer;
  transition: background-color .16s ease, border-color .16s ease, color .16s ease;
}
/* 配色弱化（用户 2026-09-25）：标签只表示"当前位置"，不该抢业务按钮的视觉——
   未选中浅灰、选中中性深灰 + 浅灰底，不用品牌色/描边强调。 */
.window-tab:hover { background: #f5f7ff; color: #4338ca; }
.window-tab.active {
  /* 用户 2026-09-30：激活态用主题强调色浅底 + 强调色文字（原来是石板灰 #f1f5f9，与主题不搭）。 */
  background: var(--color-accent-soft, #eef2ff);
  border-color: #e2e8f0;
  color: #1e293b;
  font-weight: 600;
}
/* 文字展示区适当加宽（用户 2026-09-25）：短标题有呼吸感，长标题再省略 */
.window-tab-title {
  min-width: 64px;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 标签内不放刷新按钮（用户 2026-09-25）：刷新收在标签右键菜单里 */

/* 关闭按钮不做左侧竖条装饰，用圆角底色表达 hover（用户前端规范）。 */
.window-tab-close {
  width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1;
  color: #94a3b8;
}
.window-tab-close:hover { background: var(--color-accent-soft-hover, #e0e7ff); color: #3730a3; }

.window-tab-loading {
  align-self: center;
  margin-left: 6px;
  color: #94a3b8;
  font-size: 12px;
}

.window-host-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  overflow: hidden;
}
</style>








<style scoped>
/* 用户 2026-09-30：右栏 **TAB 条与内容区之间不要分割线**（TAB 自身有底色/选中态已足够区分）。 */
.window-host-tabs { border-bottom: 0 !important; }
</style>

<style scoped>
/* 用户 2026-09-30：右栏 TAB 样式向 deepseek-harness 靠近 ——
   未选中＝灰字透明底；选中＝**白底 + 深色字**（原来是主题浅靛蓝底 + 靛蓝字，偏"彩色标签"）。 */
.window-tab {
  font-size: 13px;
  color: #64748b;
}
.window-tab:hover { background: #f8fafc; color: #0f172a; }
.window-tab.active {
  background: #fff !important;
  color: #0f172a !important;
  border-color: #e2e8f0 !important;
  font-weight: 600;
}
</style>
