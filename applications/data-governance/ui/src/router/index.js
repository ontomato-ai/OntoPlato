import { createRouter, createWebHistory, isNavigationFailure, NavigationFailureType } from 'vue-router'
import { message } from 'ant-design-vue'
import { useUserStore } from '@/stores/user'
import { useAuthzStore } from '@/stores/authz'
import { isDevLicenseBypassEnabled } from '@/utils/licensePolicy'
import { isLicenseDenied } from '@/utils/licensePolicy'
import { getCoordinatedLicenseStatus, invalidateLicenseStatus } from '@/utils/licenseStatusCoordinator.js'
import { loadPluginManifest } from '@/utils/pluginEntries'
import { ONTOLOGY_MANAGER, VIEWER_ROUTE, ontologyViewerFallback } from '@/utils/ontologyManagerEntry.js'
import { resolveProjectEntryRoute as buildModeAwareProjectEntryRoute } from '@/utils/projectWorkspaceNavigation'
import { normalizeProjectId } from '@/utils/projectRequestContext.js'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import { t } from '@/i18n'

function routeLicenseCacheKey(userStore) {
  return [
    userStore.userInfo?.id || 'anonymous',
    userStore.userInfo?.token_version || 0,
    String(userStore.token || '').slice(-16),
  ].join(':')
}

async function getPluginManifest() {
  return loadPluginManifest()
}

async function isPluginEnabled(pluginName) {
  const manifest = await getPluginManifest()
  return Array.isArray(manifest.plugins)
    && manifest.plugins.some(plugin => plugin.name === pluginName && plugin.enabled !== false)
}

async function getEnabledProjectPluginEntry(pluginKeyOrName) {
  const manifest = await getPluginManifest()
  const plugins = Array.isArray(manifest.plugins) ? manifest.plugins : []
  for (const plugin of plugins) {
    if (plugin.enabled === false) continue
    const entries = Array.isArray(plugin.frontend_entries) ? plugin.frontend_entries : []
    const matched = entries.find(entry => (
      entry.type === 'project_menu'
      && (entry.key === pluginKeyOrName || plugin.name === pluginKeyOrName)
    ))
    if (matched) return { plugin, entry: matched }
  }
  return null
}

async function redirectToDataSyncPlugin(to) {
  const projectId = to.params?.projectId
  const query = { ...(to.query || {}) }
  if (String(Array.isArray(query.view) ? query.view[0] : query.view || '').toLowerCase() === 'sync') {
    delete query.view
  }
  // The fused module declares this entry, so the redirect must not wait for the
  // legacy plugin directory to answer.
  if (import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato') {
    return { path: `/project/${projectId}/plugins/project-data-sync`, query }
  }
  const entry = await getEnabledProjectPluginEntry('project-data-sync')
  if (String(Array.isArray(query.view) ? query.view[0] : query.view || '').toLowerCase() === 'sync') {
    delete query.view
  }
  if (entry) {
    return {
      path: `/project/${projectId}/plugins/${entry.entry.key || 'project-data-sync'}`,
      query,
    }
  }
  return {
    path: `/project/${projectId}/workbench`,
    query: { view: 'ontology' },
  }
}

function isLegacyWorkbenchSyncRoute(to) {
  const view = Array.isArray(to.query?.view) ? to.query.view[0] : to.query?.view
  return to.name === 'project-workbench' && String(view || '').toLowerCase() === 'sync'
}

async function redirectToDataSyncPluginGuard(to, from, next) {
  next(await redirectToDataSyncPlugin(to))
}

const verifiedProjects = new WeakMap()
const projectEntryWarnings = new WeakMap()

function projectlessRedirect(to, warning, unavailableProjectId = null) {
  projectEntryWarnings.set(to.redirectedFrom || to, { warning, unavailableProjectId })
  return { name: 'project-start', query: {}, hash: '' }
}

function unavailableProjectRedirect(to, projectId) {
  return projectlessRedirect(to, '该项目已删除或你已无权访问，已切换到「不选择项目」。', projectId)
}

/**
 * 用户 2026-09-30：平台管理层下沉后，应用入口不再落地平台页。
 * `/` 走这里：有项目 → 进工作台；一个项目都没有 → 极简引导页（新建 / 导入本体迁移包）。
 *
 * 用户 2026-10-19：**落点改为后端决策**（`GET /projects/entry`）。
 * 之前的实现是前端把项目列表按 `projects.updated_at` 倒序取最新 —— 但那不是"用户最近打开"：
 * `updated_at` 会被 project.config、结构变更调度器、Harness 工具、其他用户等非用户主动写入抬高，
 * 而且与左栏下拉的排序（收藏优先 → 最新创建）自相矛盾，导致"关浏览器重登后落到一个没动过的项目"。
 * 现在由 `users.last_project_id`（该用户最近一次进入的项目）决定，跨浏览器 / 清缓存一致。
 */
async function resolveProjectEntry(to, from, next) {
  try {
    const entry = await api.projects.getEntry()
    if (entry?.mode === 'project' && Number(entry.project_id)) {
      next({ path: `/project/${Number(entry.project_id)}/workbench`, query: to.query })
      return
    }
    next({ name: 'project-start', query: to.query })
  } catch {
    // 落点接口异常时退回"服务端项目列表第一项"（与左栏下拉同序），仍有两个兜底不能让用户丢进引导页
    try {
      const store = useProjectStore()
      if (!Array.isArray(store.projects) || !store.projects.length) await store.fetchProjects()
      const first = Array.isArray(store.projects) ? store.projects[0] : null
      if (first?.id) {
        next({ path: `/project/${first.id}/workbench`, query: to.query })
        return
      }
    } catch {
      /* 列表也拿不到就走引导页 */
    }
    next({ name: 'project-start', query: to.query })
  }
}

const routes = [
  // ===== 根路径（用户 2026-09-30：平台管理层已下沉，入口改为"自动进最近打开的项目"）=====
  {
    path: '/',
    name: 'home',
    // 有项目 → 进最近更新的那个项目工作台；没有任何项目 → 极简引导页（只做新建 / 导入本体迁移包）。
    beforeEnter: resolveProjectEntry,
  },
  // 用户 2026-09-30：**零项目时的外壳** —— 仍然挂完整三栏骨架（ProjectLayout：左栏项目切换/菜单、右栏面板壳都在），
  // 只是中栏换成"开始使用"引导（建项目 / 导入本体迁移包）。这样零项目时页面骨架照样正常显示，
  // 各处（左栏项目切换器显示「选择项目」、右栏常规空态、中栏引导）都在提示先创建项目。
  {
    path: '/start',
    component: () => import('@/layouts/ProjectLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      {
        path: '',
        name: 'project-start',
        component: () => import('@/views/ProjectStartGuide.vue'),
        meta: { requiresAuth: true, title: t('开始使用') },
      },
    ],
  },

  // ===== 全局路由（无布局壳） =====
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/Login.vue'),
    meta: { requiresAuth: false }
  },
  {
    path: '/register',
    name: 'training-register',
    component: () => import('@/views/TrainingInvitationRegister.vue'),
    meta: { requiresAuth: false }
  },
  {
    path: '/license',
    name: 'license',
    component: () => import('@/views/License.vue'),
    meta: { requiresAuth: true, skipLicenseCheck: true }
  },
  {
    path: '/sso/callback',
    name: 'sso-callback',
    component: () => import('@/views/SsoCallback.vue'),
    meta: { requiresAuth: false, skipLicenseCheck: true }
  },
  {
    path: '/integrations/wenshu/ontology-modeling',
    name: 'wenshu-ontology-modeling-entry',
    component: () => import('@/views/WenshuOntologyModelingEntry.vue'),
    meta: { requiresAuth: true, title: t('问数本体建模入口') }
  },
  {
    // 问数跳转落点：一人多项目时先选项目（单项目由后端直接给 target_path）
    path: '/integrations/wenshu/projects',
    name: 'wenshu-project-entry',
    component: () => import('@/views/WenshuProjectEntry.vue'),
    meta: { requiresAuth: true, title: t('选择项目') }
  },
  {
    // 旧通知深链保留别名，但统一落到项目右侧的通知标签，不再独立整页显示。
    path: '/notifications',
    name: 'notifications',
    redirect: to => ({ name: 'home', query: { ...to.query, panel: 'user.notifications' } }),
    meta: { requiresAuth: true }
  },
  {
    path: '/account',
    redirect: '/platform/account'
  },
  {
    path: '/task-center',
    name: 'task-center',
    component: () => import('@/views/TaskCenter.vue'),
    meta: { requiresAuth: true, title: t('任务中心') }
  },

  // ===== 用户级页面（用户 2026-09-30：原挂在平台层 PlatformLayout 外壳下，现已拆出）=====
  // 个人账户中心 / 我的文件 / 帮助中心：由左下角用户头像菜单进入，路由名保持不变（菜单靠 name 跳转）。
  // 平台管理层（项目列表 / 资产中心 / 监测中心 / 系统设置 / AI 治理中心）已全部下沉到项目右栏与用户菜单，
  // 这一层不再有独立页面；旧链接由下方 beforeEach 统一回入口。
  {
    path: '/account',
    name: 'account-center',
    component: () => import('@/views/AccountCenter.vue'),
    meta: { requiresAuth: true }
  },
  {
    path: '/files',
    name: 'my-files',
    component: () => import('@/views/MyFiles.vue'),
    meta: { requiresAuth: true, title: t('文件与回收站') }
  },
  {
    path: '/support',
    name: 'support-docs',
    component: () => import('@/views/support/HelpDocsViewer.vue'),
    meta: { requiresAuth: true, title: t('帮助中心') }
  },

  // ===== 业务流程展示原型：独立静态 Demo，不接入正式业务流程模块 =====
  {
    path: '/business-flow-demo',
    name: 'business-flow-demo',
    component: () => import('@/views/project-workbench/BusinessFlowDemoPage.vue'),
    meta: { requiresAuth: true, title: t('业务流程展示原型') },
  },

  // ===== 交互原型：手动建模画布（2026-10-23）=====
  // 独立于工作台外壳的预览页，用来先确认「左侧矩形表卡 + 右侧小属性节点 + 双向高亮 + 逐表确认」这版交互；
  // 不挂任何正式页面，确认后再落到 `WorkbenchManualModelingCanvas`。
  {
    path: '/canvas-preview/:projectId?',
    name: 'manual-canvas-prototype',
    component: () => import('@/views/project-workbench/canvas-prototype/ManualCanvasPrototypePage.vue'),
    meta: { requiresAuth: true, title: t('手动建模画布原型') },
  },

  // ===== 项目层（ProjectLayout） =====
  {
    path: '/project/:projectId',
    component: () => import('@/layouts/ProjectLayout.vue'),
    meta: {
      requiresAuth: true,
      permissionCode: 'project.view',
      scopeType: 'project',
      scopeParam: 'projectId',
    },
    children: [
      // 项目入口
      {
        path: '',
        name: 'project-entry',
        redirect: to => buildModeAwareProjectEntryRoute(to.params.projectId),
        meta: { requiresAuth: true },
      },
      {
        path: 'overview',
        name: 'project-overview',
        redirect: to => ({
          name: 'project-workbench',
          params: to.params,
          query: { ...to.query, view: 'ontology' }
        }),
        meta: { requiresAuth: true }
      },
      {
        path: 'workbench',
        name: 'project-workbench',
        component: () => import('@/views/project-workbench/ProjectWorkbench.vue'),
        meta: { requiresAuth: true, title: t('本体工作台') }
      },
      {
        // 页面级手动建模画布：弹框内容提升为项目页，避免「弹框里再套模式」
        // 2026-10-29（用户拍板）：入口改为**表级映射画布**（左逐表队列 / 中间逐字段连线 / 右本体树 / 底部样本），
        // modeling-canvas 是唯一正式画布；已废弃的左 ER / 右本体页面及路由已移除。
        path: 'modeling-canvas',
        name: 'project-modeling-canvas',
        component: () => import('@/views/project-workbench/manual-canvas/ManualCanvasPage.vue'),
        meta: { requiresAuth: true, title: t('手动建模画布') }
      },
      {
        path: 'ontology-manager',
        redirect: ontologyViewerFallback
      },
      // 透传工作台已下线（2026-10-10 用户拍板）：原「透传模式」项目的入口与页面全部移除，
      // 数据库直连 JSONRule 改由标准链路输出（data-sync 的 relational-jsonrule）。
      // 这里保留路径做兼容跳转，避免历史收藏/外链落到 404。
      {
        path: 'passthrough',
        redirect: to => ({
          name: 'project-workbench',
          params: to.params,
          query: { view: 'ontology' }
        }),
        meta: { requiresAuth: true }
      },
      {
        path: 'plugins/:pluginKey',
        name: 'project-remote-plugin',
        component: () => import('@/views/plugins/DataSyncPage.vue'),
        meta: { requiresAuth: true, title: t('插件') }
      },


      // 历史数据接入页面已合并进本体工作台，保留路由名做兼容跳转。
      {
        path: 'data-access',
        name: 'project-data-access',
        redirect: to => ({
          name: 'project-workbench',
          params: to.params,
          query: { ...to.query, view: 'ontology', tab: 'datasource' }
        }),
        meta: { requiresAuth: true }
      },
      {
        path: 'data-access/sources',
        name: 'project-data-access-sources',
        redirect: to => ({
          name: 'project-workbench',
          params: to.params,
          query: { ...to.query, view: 'ontology', tab: 'datasource' }
        }),
        meta: { requiresAuth: true }
      },
      {
        path: 'data-access/:id',
        name: 'project-data-access-detail',
        redirect: to => ({
          name: 'project-workbench',
          params: to.params,
          query: { ...to.query, view: 'ontology', tab: 'datasource', datasource_id: to.params.id }
        }),
        meta: { requiresAuth: true }
      },
      {
        path: 'data-access/:id/review',
        name: 'project-data-access-review',
        redirect: to => ({
          name: 'project-workbench',
          params: to.params,
          query: { ...to.query, view: 'ontology', tab: 'datasource', datasource_id: to.params.id }
        }),
        meta: { requiresAuth: true, title: t('文件自动确认结果工作台') }
      },

      // 数据同步
      {
        path: 'data-application/:pathMatch(.*)*',
        beforeEnter: redirectToDataSyncPluginGuard,
        meta: { requiresAuth: true },
      }
    ]
  },

  // ===== 旧路由兼容（带 projectId 自动跳转） =====
  {
    path: '/overview',
    redirect: '/'
  },
  {
    path: '/data-access/:pathMatch(.*)*',
    redirect: '/'
  },
  {
    path: '/data-application/:pathMatch(.*)*',
    redirect: '/',
  },
  {
    path: '/change-management',
    redirect: '/'
  },
  {
    path: '/projects',
    redirect: '/'
  },
  {
    path: '/projects/:id',
    redirect: to => `/project/${to.params.id}/workbench?view=ontology`
  },
  {
    path: '/projects/:id/settings',
    redirect: '/'
  },
  {
    path: '/system-settings',
    redirect: '/platform/settings'
  },
  {
    path: '/system-settings/:pathMatch(.*)*',
    redirect: to => `/platform/settings/${to.params.pathMatch || ''}`
  },
  {
    path: '/system/settings',
    redirect: '/platform/settings'
  },
  {
    path: '/support',
    redirect: '/platform/support'
  },
]

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes
})

router.beforeEach(async (to, from, next) => {
  const userStore = useUserStore()
  const authzStore = useAuthzStore()
  userStore.initUser()

  if (to.meta.requiresAuth && !userStore.isLoggedIn) {
    next({ name: 'login' })
    return
  }

  if (to.name === 'login' && userStore.isLoggedIn && !to.query.reset_token) {
    next({ name: 'project-start' })
    return
  }

  if (to.meta.requiresAuth) {
    try {
      const authenticated = await userStore.checkAuth()
      if (!authenticated) {
        next({ name: 'login' })
        return
      }
    } catch (e) {
      console.warn('[Router Guard] auth check failed:', e)
      next({ name: 'login' })
      return
    }
  }

  // 已退役的插件地址统一进入项目的本体模型。
  if (to.name === 'project-remote-plugin' && [VIEWER_ROUTE, ONTOLOGY_MANAGER].includes(to.params.pluginKey)) {
    next(ontologyViewerFallback(to))
    return
  }

  if (isLegacyWorkbenchSyncRoute(to)) {
    next(await redirectToDataSyncPlugin(to))
    return
  }

  // 用户 2026-09-30：**平台管理层已下沉** —— 旧的 /platform/*、/projects（项目列表）、/system-settings*（系统设置）
  // 链接一律回入口，由 `/` 的守卫决定进"最近打开的项目"还是没有项目时的极简引导页。
  // 注意用 `/projects` 与 `/project/` 区分单复数，避免误伤项目工作台路由。
  if (
    to.path === '/platform' || to.path.startsWith('/platform/')
    || to.path === '/projects' || to.path.startsWith('/projects/')
    || to.path === '/system-settings' || to.path.startsWith('/system-settings/')
    || to.path === '/system/settings'
  ) {
    next('/')
    return
  }

  if (to.name === 'license') invalidateLicenseStatus()

  if (to.name === 'license' && !(await isPluginEnabled('builtin.product_license'))) {
    next({ name: 'project-start' })
    return
  }

  // The platform owns licensing. In the fused module this legacy probe costs a
  // plugin-manifest round-trip on every navigation (measured 0.8-2s) plus a
  // license status call, and it protects nothing the platform does not already
  // enforce at its own gateway.
  if (
    import.meta.env.VITE_DATAGOV_SHELL !== 'ontoplato'
    && to.meta.requiresAuth
    && !to.meta.skipLicenseCheck
    && !isDevLicenseBypassEnabled()
    && await isPluginEnabled('builtin.product_license')
  ) {
    try {
      const result = await getCoordinatedLicenseStatus(
        routeLicenseCacheKey(userStore),
        () => api.license.getStatus({ silentError: true }),
      )
      if (isLicenseDenied(result)) {
        next({ name: 'license', query: { redirect: to.fullPath } })
        return
      }
    } catch {
      // A transient status-check failure must not turn a valid session into a
      // false authorization redirect. The backend remains fail-closed for
      // protected business operations.
    }
  }

  if (to.meta.requiresSuperuser && !userStore.isSuperuser) {
    next({ name: 'project-start' })
    return
  }

  if (to.meta.permissionCode) {
    const permissionCode = String(to.meta.permissionCode)
    const scopeType = to.meta.scopeType || 'system'
    const scopeParam = to.meta.scopeParam
    const scopeQuery = to.meta.scopeQuery
    const scopeId = scopeType === 'project' || scopeType === 'domain'
      ? (
          (scopeParam ? to.params?.[scopeParam] : null) ||
          (scopeQuery ? to.query?.[scopeQuery] : null)
        )
      : null

    let allowed = false
    if (scopeType === 'system') {
      allowed = authzStore.hasSystemPermission(permissionCode)
    } else if (scopeType === 'project') {
      allowed = authzStore.hasProjectPermission(scopeId, permissionCode)
      if (!allowed && permissionCode === 'project.view') {
        allowed = authzStore.isProjectMember(scopeId)
      }
    } else if (scopeType === 'domain') {
      allowed = authzStore.hasDomainPermission(scopeId, permissionCode)
    }

    if (!allowed && !userStore.isSuperuser) {
      next(scopeType === 'project' && permissionCode === 'project.view'
        ? unavailableProjectRedirect(to, normalizeProjectId(scopeId))
        : { name: 'project-start' })
      return
    }

    if (scopeType === 'project' && permissionCode === 'project.view') {
      const projectId = normalizeProjectId(scopeId)
      if (!projectId) {
        next(unavailableProjectRedirect(to, null))
        return
      }
      // 项目详情是可访问性的事实源。进入新项目时必须绕过短缓存，
      // 在挂载工作台之前拦截失效链接；同一项目内改面板或会话不重复检查。
      if (projectId !== normalizeProjectId(from.params.projectId)
        || projectId !== normalizeProjectId(useProjectStore().currentProject?.id)) {
        try {
          const project = await api.projects.get(projectId, { noCache: true, silentError: true })
          verifiedProjects.set(to, project)
        } catch (error) {
          const status = error?.response?.status
          next(status === 404 || status === 403
            ? unavailableProjectRedirect(to, projectId)
            : projectlessRedirect(to, '暂时无法加载该项目，请稍后重试。'))
          return
        }
      }
    }
  }

  next()
})

router.afterEach((to, from, failure) => {
  if (failure && !isNavigationFailure(failure, NavigationFailureType.duplicated)) return

  const project = verifiedProjects.get(to)
  if (project) useProjectStore().setCurrentProject(project.id, project)

  const projectId = normalizeProjectId(to.params.projectId)
  if (!failure && to.meta.scopeType === 'project' && projectId
      && (from.meta.scopeType !== 'project' || projectId !== normalizeProjectId(from.params.projectId))) {
    // 正式项目下的所有页面共用入口，导航不等待兼容任务。
    void api.projects.ensureCompatibility(projectId).catch(() => {})
  }

  // 落到无项目视图后再提示。已在 /start 时也要提示从下拉选到的失效项目。
  if (to.name !== 'project-start') return
  const entry = projectEntryWarnings.get(to.redirectedFrom)
  if (!entry) return
  projectEntryWarnings.delete(to.redirectedFrom)
  const store = useProjectStore()
  if (!failure) {
    useAiRuntimeStore().resetConversationScope()
    store.setCurrentProject(null)
  }
  if (entry.unavailableProjectId) store.forgetUnavailableProject(entry.unavailableProjectId)
  message.warning(t(entry.warning), 8)
})

export default router





