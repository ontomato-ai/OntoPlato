<script setup>
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SystemIndustryKnowledgePanel from '@/components/system-settings/SystemIndustryKnowledgePanel.vue'
import SystemModelLibraryPanel from '@/components/system-settings/SystemModelLibraryPanel.vue'

const route = useRoute()
const router = useRouter()

const assetTabKeys = new Set(['industry-knowledge', 'model-library'])
const activeTab = ref('industry-knowledge')

function normalizeTab(tab = route.query.tab) {
  return assetTabKeys.has(tab) ? tab : 'industry-knowledge'
}

function syncActiveTabFromRoute(tab = route.query.tab) {
  activeTab.value = normalizeTab(tab)
}

function selectTab(tab) {
  activeTab.value = normalizeTab(tab)
  // 用户 2026-09-30：本页现在只作为**项目右栏标签**使用，不再是独立路由页
  // （`platform-assets` 路由已随平台管理层下沉删除），所以这里**不再往路由里写 tab**，
  // 否则会跳一条不存在的路由并产生导航告警。
}

syncActiveTabFromRoute()

watch(() => route.query.tab, (tab) => {
  syncActiveTabFromRoute(tab)
})
</script>

<template>
  <div
    class="asset-center-page"
    data-ai-guide="platform-asset-center"
  >
    <div class="page-layout">
      <div class="asset-nav">
        <button
          type="button"
          class="nav-item"
          :class="{ active: activeTab === 'industry-knowledge' }"
          @click="selectTab('industry-knowledge')"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M4 19.5V5a2 2 0 0 1 2-2h11a3 3 0 0 1 3 3v13" />
            <path d="M6 17h14" />
            <path d="M6 21h14" />
            <path d="M8 7h7" />
            <path d="M8 11h5" />
          </svg>
          <span>{{ $t('行业知识素材') }}</span>
        </button>

        <button
          type="button"
          class="nav-item"
          :class="{ active: activeTab === 'model-library' }"
          @click="selectTab('model-library')"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <ellipse
              cx="12"
              cy="5"
              rx="9"
              ry="3"
            />
            <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
            <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
            <line
              x1="3"
              y1="12"
              x2="21"
              y2="12"
            />
          </svg>
          <span>{{ $t('模型库') }}</span>
        </button>
      </div>

      <div class="asset-content">
        <SystemIndustryKnowledgePanel
          v-show="activeTab === 'industry-knowledge'"
        />
        <SystemModelLibraryPanel
          v-show="activeTab === 'model-library'"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.asset-center-page {
  height: calc(100vh - 56px);
  background: #f8fafc;
  /* 用户 2026-09-30（布局规范）：页面留白只在页面这一层给一次，统一 14/16/12（导航条 padding 已归零）。 */
  padding: 14px 16px 12px;
}

.page-layout {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
}

.asset-nav {
  background: #ffffff;
  border-bottom: 1px solid #e2e8f0;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 48px;
  overflow-x: auto;
  overflow-y: hidden;
}

.nav-item {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  height: 34px;
  padding: 0 14px;
  border: none;
  border-radius: 7px;
  background: transparent;
  font-size: 13px;
  font-weight: 600;
  color: #64748b;
  cursor: pointer;
  text-align: center;
  transition: all 0.2s ease;
}

.nav-item:hover {
  background: #f1f5f9;
  color: var(--color-accent-hover);
}

.nav-item.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-hover);
  box-shadow: inset 0 0 0 1px var(--color-accent-border);
  font-weight: 600;
}

.nav-item svg {
  flex-shrink: 0;
}

.asset-content {
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
  padding: 0;
  height: 100%;
  box-sizing: border-box;
}
</style>

<style scoped>
/* 用户 2026-09-30：资产中心（行业素材 / 模型库）现在只作为**项目右栏标签**使用，需要适配窄栏：
   实测两个异常 —— ①根节点只有 436px（右栏 720px）→ 主轴不拉伸、内容被压缩；
   ②模型库内部宽到 1080px → 把整个页面撑开、右边留极大空白。
   处理：根节点占满主轴；内部超宽一律在**容器内横向滚动**，不撑破页面。 */
.asset-center-page {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow-x: hidden;
}
.asset-center-page .page-layout {
  flex: 1 1 auto;
  min-width: 0;
  width: 100%;
}
.asset-center-page .asset-content {
  flex: 1 1 auto;
  min-width: 0;
  width: 100%;
  overflow-x: auto;
}
/* 分区内部的宽内容（表格/矩阵/长卡片行）在窄栏里改为容器内滚动 */
.asset-center-page .model-library-panel,
.asset-center-page .industry-pack-panel {
  min-width: 0;
  max-width: 100%;
}
.asset-center-page .model-library-panel > *,
.asset-center-page .industry-pack-panel > * {
  min-width: 0;
}
</style>

