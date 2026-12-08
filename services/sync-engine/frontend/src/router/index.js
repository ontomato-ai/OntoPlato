import { createRouter, createWebHistory } from 'vue-router'

/**
 * 数据同步前端路由（2026-11-03 新版）：
 * - 默认入口进入新版页面；
 * - 旧版页面已于 2026-11-06 删除，`/legacy*` 仅保留兼容重定向到新版概览，
 *   避免外部历史链接/AI 继续引用旧页面。
 */
const routes = [
  { path: '/standalone', component: () => import('@/views/StandaloneSyncSetup.vue') },
  {
    path: '/execution',
    name: 'script-execution',
    component: () => import('@/components/ScriptExecutionPanel.vue'),
    props: route => ({ projectId: Number(route.query.project_id || route.query.projectId || 0) }),
  },

  // 旧版入口只做兼容重定向（保留 query 里的 token/projectId），不再保留旧页面组件。
  { path: '/legacy', redirect: to => ({ name: 'sync-v2-start', query: to.query }) },
  { path: '/legacy-app/:pathMatch(.*)*', redirect: to => ({ name: 'sync-v2-start', query: to.query }) },

  // 新版：默认入口。
  {
    path: '/',
    component: () => import('@/views/v2/SyncV2Layout.vue'),
    children: [
      // The fused module opens on the platform-backed list: starting a release needs\n      // the platform publication object, which the legacy wizard cannot provide.\n      {\n        path: '',\n        redirect: to => ({\n          name: import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato' ? 'sync-v2-runs' : 'sync-v2-start',\n          query: to.query,\n        }),\n      },
      {
        path: 'start',
        name: 'sync-v2-start',
        component: () => import('@/views/v2/StartSyncV2.vue'),
      },
      {
        path: 'start/data',
        name: 'sync-v2-data',
        component: () => import('@/views/v2/SyncWizardV2.vue'),
        props: { mode: 'data' },
      },
      {
        path: 'start/semantic',
        name: 'sync-v2-semantic',
        component: () => import('@/views/v2/SyncWizardV2.vue'),
        props: { mode: 'semantic' },
      },
      {
        path: 'api-sources',
        name: 'sync-v2-api-sources',
        component: () => import('@/views/v2/ApiSourcesV2.vue'),
      },
      {
        path: 'runs',
        name: 'sync-v2-runs',
        component: () => import('@/views/v2/SyncRunsV2.vue'),
      },
      {
        path: 'flows',
        name: 'sync-v2-flows',
        component: () => import('@/views/v2/FlowsV2.vue'),
      },
      {
        path: 'tools',
        name: 'sync-v2-tools',
        component: () => import('@/views/v2/DataToolsV2.vue'),
      },
    ],
  },

  // 旧的目标系统页已删除：目标只在概览页内嵌维护，老书签重定向过去并展开区块。
  {
    path: '/targets',
    redirect: to => ({ name: 'sync-v2-start', query: { ...to.query, manage_targets: '1' } }),
  },

  // 兼容旧入口/远程插件别名：统一落到新版首页。
  {
    path: '/plugin',
    alias: [
      '/api/v1/plugins/remote-ui/remote.data_sync_service/ui',
      '/api/v1/plugins/remote-ui/remote.data_sync_service/ui/',
    ],
    redirect: to => ({ name: 'sync-v2-start', query: to.query }),
  },
]

export default createRouter({
  history: createWebHistory(import.meta.env.BASE_URL || '/'),
  routes,
})
