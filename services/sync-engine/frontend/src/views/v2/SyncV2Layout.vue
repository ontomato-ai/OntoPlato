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
      <a-spin v-if="!ready" class="sync-v2-boot" />
      <template v-else>
        <a-empty
          v-if="!projectId"
          description="缺少项目上下文，请从项目工作台重新打开数据同步"
        />
        <router-view v-else />
      </template>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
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

// The fused shell exchanges the same-origin platform session for a governance session.
const ready = ref(false)

const allNavItems = [
  { path: '/start', label: '概览', icon: AppstoreOutlined },
  { path: '/api-sources', label: 'API 源', icon: ApiOutlined },
  { path: '/runs', label: '同步任务', icon: HistoryOutlined },
  { path: '/flows', label: '同步编排', icon: BranchesOutlined },
  { path: '/tools', label: '数据工具', icon: ToolOutlined },
]

// The page keeps its original sections in both builds: cutting them to one tab
// made the fused module look like a different product.
const navItems = allNavItems

function isActive(item) {
  // 目标系统只作为概览页里的内嵌区块，没有独立页面。
  return route.path === item.path || route.path.startsWith(`${item.path}/`)
}

function go(path) {
  router.push({ path, query: { ...route.query } }).catch(() => {})
}

onMounted(async () => {
  const params = new URLSearchParams(window.location.search)
  const platformToken = fusionShell ? localStorage.getItem('data_agent_token') : null
  const queryProjectId = params.get('projectId') || params.get('project_id')
  if (queryProjectId) projectStore.setCurrentProject(Number(queryProjectId))
  // 平台 token 只能用于换治理会话；换到后覆盖 accessToken，读写都按治理身份执行。
  if (platformToken) {
    try {
      const query = queryProjectId ? `?projectId=${encodeURIComponent(queryProjectId)}` : ''
      const mount = '/apps/app-datagov-workbench/sync/'
      const position = window.location.pathname.indexOf(mount)
      const prefix = position < 0 ? '' : window.location.pathname.slice(0, position)
      const response = await fetch(`${prefix}/api/datagov-session${query}`, {
        method: 'POST',
        headers: { tk: platformToken },
      })
      if (response.ok) {
        const body = await response.json()
        if (body && typeof body.accessToken === 'string' && body.accessToken) {
          localStorage.setItem('accessToken', body.accessToken)
        }
      }
    } catch {
      // 换票失败时保留平台 token，页面按原有错误提示暴露。
    }
  }
  ready.value = true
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
