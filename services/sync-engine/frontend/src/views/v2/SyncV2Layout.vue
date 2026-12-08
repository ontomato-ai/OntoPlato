<template>
  <div class="sync-v2-shell">
    <header class="sync-v2-header">
      <nav class="sync-v2-nav" aria-label="数据同步功能模块">
        <button
          v-for="item in navItems"
          :key="item.path"
          type="button"
          :class="['sync-v2-nav-item', { active: isActive(item) }]"
          :title="item.label"
          @click="go(item.path)"
        >
          <component :is="item.icon" class="sync-v2-nav-icon" />
          <span>{{ item.label }}</span>
        </button>
      </nav>
    </header>

    <main class="sync-v2-main">
      <a-empty
        v-if="!projectId"
        description="缺少项目上下文，请从项目工作台重新打开数据同步"
      />
      <router-view v-else />
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ApiOutlined,
  AppstoreOutlined,
  BranchesOutlined,
  HistoryOutlined,
  ToolOutlined,
} from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()

const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)

const fusionShell = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'

const allNavItems = [
  { path: '/start', label: '概览', icon: AppstoreOutlined },
  { path: '/api-sources', label: 'API 源', icon: ApiOutlined },
  { path: '/runs', label: '同步任务', icon: HistoryOutlined },
  { path: '/flows', label: '同步编排', icon: BranchesOutlined },
  { path: '/tools', label: '数据工具', icon: ToolOutlined },
]

// In the fused module only the platform-backed list stays: the other pages are
// driven by the legacy product's projects and ontology and must not survive the
// decoupling. Starting a release awaits the platform publication object.
const navItems = fusionShell
  ? allNavItems.filter(item => item.path === '/runs')
  : allNavItems

function isActive(item) {
  // 目标系统只作为概览页里的内嵌区块，没有独立页面。
  return route.path === item.path || route.path.startsWith(`${item.path}/`)
}

function go(path) {
  router.push({ path, query: { ...route.query } }).catch(() => {})
}

onMounted(() => {
  // 嵌入主平台时 token/projectId 通过 iframe query 传入；与老页面保持同一口径，
  // 保证新版页面单独打开时也能完成鉴权与项目上下文。
  const params = new URLSearchParams(window.location.search)
  const token = params.get('token') || params.get('access_token')
  const queryProjectId = params.get('projectId') || params.get('project_id')
  if (token) localStorage.setItem('accessToken', token)
  if (queryProjectId) projectStore.setCurrentProject(Number(queryProjectId))
  if (fusionShell && !navItems.some(item => isActive(item))) {
    router.replace({ path: '/runs', query: { ...route.query } }).catch(() => {})
    return
  }
  const batchId = params.get('batch_id')
  if (params.get('sync_cap') === 'batches' && /^[1-9]\d*$/.test(batchId || '')) {
    router.replace({ path: '/runs', query: { ...route.query, batch_id: batchId } })
  }
})
</script>

<style scoped>
.sync-v2-shell {
  min-height: 100vh;
  background: #f5f6fa;
  color: #1f2937;
}
.sync-v2-header {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 10px 16px 0;
  background: #f5f6fa;
}
.sync-v2-nav {
  display: flex;
  align-items: center;
  gap: 3px;
  width: fit-content;
  max-width: 100%;
  padding: 3px;
  overflow-x: auto;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #ffffff;
  scrollbar-width: none;
}
.sync-v2-nav::-webkit-scrollbar {
  display: none;
}
.sync-v2-nav-item {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: #64748b;
  font-size: 12.5px;
  white-space: nowrap;
  cursor: pointer;
  transition: color 0.16s ease, background 0.16s ease;
}
.sync-v2-nav-icon {
  font-size: 14px;
}
.sync-v2-nav-item:hover {
  background: #f8fafc;
  color: #4338ca;
}
.sync-v2-nav-item.active {
  background: #eef2ff;
  color: #4338ca;
  font-weight: 600;
}
.sync-v2-main {
  max-width: 1320px;
  margin: 0 auto;
  padding: 20px 24px 40px;
}
@media (max-width: 900px) {
  .sync-v2-header {
    justify-content: stretch;
    padding: 8px 12px 0;
  }
  .sync-v2-nav {
    width: 100%;
    flex-wrap: nowrap;
  }
  .sync-v2-nav-item {
    flex: 0 0 auto;
    height: 34px;
    padding: 0 10px;
  }
  .sync-v2-main {
    padding: 14px 14px 28px;
  }
}
@media (max-width: 520px) {
  .sync-v2-nav {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 2px;
    padding: 3px;
  }
  .sync-v2-nav-item {
    width: 100%;
    height: 44px;
    flex-direction: column;
    gap: 1px;
    padding: 3px 2px;
    font-size: 10.5px;
  }
  .sync-v2-nav-icon {
    font-size: 13px;
  }
}
</style>
