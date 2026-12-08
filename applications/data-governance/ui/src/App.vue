<script setup>
import { browserStorage as localStorage } from '@/utils/browserStorage.js'
import { message } from 'ant-design-vue'
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import { useNotificationStore } from '@/stores/notification'
import { useTaskStore } from '@/stores/task'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { useArtifactPreviewStore } from '@/stores/artifact-preview.js'
// 用户 2026-09-30：**悬浮 AI 对话框已删除**（组件文件同批删除）—— 项目内已有中栏对话、
// 无项目时也有对话工作台，悬浮窗属重复入口。下面保留 `aiRuntimeStore.workbench*` 相关状态与收尾逻辑
// （无项目工作台仍在用；`shouldSuppressGlobalAIWorkbench` 现在只用于到项目/独立页时收起状态）。
import GlobalArtifactPreviewDrawer from '@/components/artifacts/GlobalArtifactPreviewDrawer.vue'
import PlatformAiNpc from '@/views/platform/PlatformAiNpc.vue'
import { isDevLicenseBypassEnabled } from '@/utils/licensePolicy'
import { isLicenseDenied } from '@/utils/licensePolicy'
import { getCoordinatedLicenseStatus } from '@/utils/licenseStatusCoordinator.js'
import { createUiGuideRuntime } from '@/utils/uiGuideRuntime.js'
import {
  clampNpcDockPosition,
  defaultNpcDockPosition,
  npcDockHiddenStorageKey,
  npcDockStorageKey,
  readNpcDockHidden,
  readNpcDockPosition,
  writeNpcDockHidden,
  writeNpcDockPosition,
} from '@/utils/npcDockPosition.js'
import {
  recordNpcRouteVisit,
} from '@/utils/npcUserSignals.js'
import api from '@/api'
import { t } from '@/i18n'
import { antdLocale } from '@/i18n/ui'

const router = useRouter()
const route = useRoute()
const projectStore = useProjectStore()
const userStore = useUserStore()
const notificationStore = useNotificationStore()
const taskStore = useTaskStore()
const aiRuntimeStore = useAiRuntimeStore()
const artifactPreviewStore = useArtifactPreviewStore()

let appNotificationSocketAttached = false

// WebSocket 可选，站内通知即使没有长连接也会在前台及时刷新。
watch(() => [userStore.isLoggedIn, userStore.userInfo?.id, route.meta.requiresAuth === true], ([loggedIn, userId, requiresAuth], _, onCleanup) => {
  if (!loggedIn || !userId || !requiresAuth) return
  let active = true
  let inFlight = false
  let nextPreferencesRefresh = 0

  async function refreshInbox() {
    if (!active || inFlight || document.visibilityState !== 'visible') return
    inFlight = true
    try {
      if (Date.now() >= nextPreferencesRefresh) {
        const preferences = await notificationStore.fetchPreferences()
        if (preferences) nextPreferencesRefresh = Date.now() + 60000
      }
      if (active) await notificationStore.fetchNotifications({}, { background: true })
    } catch {
      // 前台刷新失败时保留已有通知，等下一轮重试。
    } finally {
      inFlight = false
    }
  }

  const timer = window.setInterval(refreshInbox, 5000)
  document.addEventListener('visibilitychange', refreshInbox)
  void refreshInbox()
  onCleanup(() => {
    active = false
    window.clearInterval(timer)
    document.removeEventListener('visibilitychange', refreshInbox)
  })
}, { immediate: true })
let shellBootstrapPromise = null
let shellBootstrapIdentity = null
let uiGuideRuntime = null
let aiConversationIndicatorTimer = null
/** 轮询所属的项目上下文：只有它变了才需要立刻重拉一次列表 */
let aiConversationIndicatorContextKey = ''

// ---- AI 浮动按钮状态 ----
const aiButtonX = ref(Number(localStorage.getItem(`ai_btn_x_${userStore.userInfo?.id || 0}`)) || 0)
const aiButtonY = ref(Number(localStorage.getItem(`ai_btn_y_${userStore.userInfo?.id || 0}`)) || 0)
const workbenchPosition = computed(() => aiButtonX.value > (window.innerWidth / 2) ? 'right' : 'left')

const isDragging = ref(false)
const dragStartX = ref(0)
const dragStartY = ref(0)
const buttonX = ref(0)
const buttonY = ref(0)
const npcDockPosition = ref({ x: 0, y: 0 })
const npcDockDragging = ref(false)
const npcDockPointerId = ref(null)
const npcDockDragStart = ref({ x: 0, y: 0, dockX: 0, dockY: 0 })
const npcDockMoved = ref(false)
const npcDockHidden = ref(false)
const npcDockSize = computed(() => isProjectManagementRoute.value ? 138 : 146)
const globalWorkbenchRef = ref(null)
let _dragMoved = false
let suppressNextAiButtonClick = false
let suppressNextNpcClick = false

// ---- 计算属性 ----
const isInProjectContext = computed(() => {
  const p = route.path
  return p.startsWith('/project/')
})
const isProjectManagementRoute = computed(() => route.name === 'platform-projects')
const isPlatformAssetCenterRoute = computed(() => route.name === 'platform-assets')
const isStandalonePage = computed(() => (
  route.name === 'login' || route.name === 'license' || route.name === 'sso-callback'
))
const shouldSuppressGlobalAIWorkbench = computed(() => isInProjectContext.value || isStandalonePage.value)
const showFloatingAiDock = computed(() => false)
// 用户 2026-09-30：**隐藏 NPC 机器人**（需求是"隐藏"而非删除，故保留全部逻辑，只把这一个开关置 false）——
// 置 false 后 `showGlobalNpcDock` 与 `showGlobalNpcRestore` 同时为 false：机器人本体与它旁边的"AI"恢复按钮都不再出现。
// 需要恢复时把这一行改回下面的原始判定即可（位置、拖拽、气泡、访问记录等都未改动）。
const npcDockAllowed = computed(() => false)
// 原始判定（保留备查）：
//   userStore.isLoggedIn && !isInProjectContext.value && !isStandalonePage.value && !isPlatformAssetCenterRoute.value
const showGlobalNpcDock = computed(() => npcDockAllowed.value && !npcDockHidden.value)
const showGlobalNpcRestore = computed(() => npcDockAllowed.value && npcDockHidden.value)
const skipLicenseCheck = computed(() => isDevLicenseBypassEnabled())

const licenseStatusChecked = ref(false)
const licenseAllowed = ref(true)
const licensePluginEnabled = ref(false)
const shouldBlockLicense = computed(() => (
  !skipLicenseCheck.value
  && licensePluginEnabled.value
  && !isStandalonePage.value
  && licenseStatusChecked.value
  && !licenseAllowed.value
))
const activeContextProjectId = computed(() => (
  isInProjectContext.value ? (projectStore.currentProjectId || null) : null
))

async function refreshAiConversationIndicators() {
  if (!userStore.isLoggedIn || isStandalonePage.value) return
  await aiRuntimeStore.fetchWorkbenchConversationList({
    projectId: activeContextProjectId.value || undefined,
    limit: 80,
  }).catch(() => [])
}

function stopAiConversationIndicatorPolling() {
  if (aiConversationIndicatorTimer) {
    window.clearInterval(aiConversationIndicatorTimer)
    aiConversationIndicatorTimer = null
  }
}

/**
 * 启动会话指示轮询（用户 2026-09-25）。
 *
 * 之前每次路由变化都会调用它：内部先 stop 再 start，而 start 会**立刻拉一次会话列表**，
 * 于是每次点开会话（只是 `?conversation_id` 变了）都把左侧会话列表重新拉一遍——
 * 用户明确要求"不要每点开一个会话就刷新左侧列表"。
 * 现在：已经在轮询且项目上下文没变时直接返回（不再重复拉取、不再重置计时器）。
 */
function startAiConversationIndicatorPolling() {
  if (!userStore.isLoggedIn || isStandalonePage.value) {
    stopAiConversationIndicatorPolling()
    return
  }
  const contextKey = String(activeContextProjectId.value ?? '')
  if (aiConversationIndicatorTimer && aiConversationIndicatorContextKey === contextKey) return
  stopAiConversationIndicatorPolling()
  aiConversationIndicatorContextKey = contextKey
  void refreshAiConversationIndicators()
  aiConversationIndicatorTimer = window.setInterval(() => {
    void refreshAiConversationIndicators()
  }, 15000)
}

// ---- 路由模块解析（与路由名称精确匹配） ----
const resolveRouteModule = (routeName, currentRoute = route) => {
  const routeKey = String(routeName || '')
  // 项目级模块页面
  if (routeKey === 'project-workbench') return 'project_workbench'
  if (routeKey === 'project-remote-plugin' && String(currentRoute.params?.pluginKey || '') === 'project-data-sync') return 'data_sync'
  if (routeKey.startsWith('project-data-access')) return 'data_access'
  if (routeKey === 'project-remote-plugin' && String(currentRoute.params?.pluginKey || '') === 'project-data-sync') return 'data_sync'
  if (routeKey === 'project-overview') return 'project_overview'
  // 平台级页面
  if (routeKey === 'platform-assets') return 'asset_center'
  if (routeKey === 'platform-settings' || routeKey === 'platform-settings-ai') return 'system_settings'
  if (routeKey.startsWith('platform')) return 'platform'
  if (routeKey === 'notifications' || routeKey === 'task-center') return 'workspace'
  if (routeKey === 'my-files') return 'workspace'
  if (routeKey.startsWith('support')) return 'help_docs'
  return 'workspace'
}

const syncGlobalPageContext = () => {
  if (route.name === 'login') {
    aiRuntimeStore.clearCurrentPageContext()
    return
  }
  aiRuntimeStore.registerPageContext({
    module: resolveRouteModule(route.name, route),
    routeName: String(route.name || ''),
    routePath: route.fullPath,
    projectId: activeContextProjectId.value,
    summary: route.meta?.title
      ? t('当前位于「{0}」页面', [route.meta.title])
      : t('当前位于「{0}」页面', [String(route.name || t('当前页面'))]),
  })
}

const refreshLicenseState = async () => {
  if (import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato') {
    // Licensing belongs to the platform; the legacy license-plugin probe is a
    // slow round-trip (measured up to 2s) that the fused module must not wait on.
    licenseAllowed.value = true
    licenseStatusChecked.value = true
    return
  }
  if (!userStore.isLoggedIn || isStandalonePage.value || skipLicenseCheck.value) {
    licenseAllowed.value = true
    licenseStatusChecked.value = true
    return
  }

  try {
    const manifest = await api.plugins.list({ silentError: true })
    const plugins = manifest?.data?.plugins || manifest?.plugins || []
    licensePluginEnabled.value = plugins.some(plugin => plugin.name === 'builtin.product_license' && plugin.enabled !== false)
    if (!licensePluginEnabled.value) {
      licenseAllowed.value = true
      licenseStatusChecked.value = true
      return
    }
    const result = await getCoordinatedLicenseStatus(
      currentShellIdentity(),
      () => api.license.getStatus({ silentError: true }),
    )
    // Do not block the shell when the adapter is temporarily unreachable. A
    // concrete denied response is still enforced by the UI and backend.
    licenseAllowed.value = !isLicenseDenied(result)
  } catch {
    licenseAllowed.value = true
  } finally {
    licenseStatusChecked.value = true
  }
}

// ---- 启动引导 ----
const currentShellIdentity = () => [
  userStore.userInfo?.id || 'anonymous',
  String(userStore.token || '').slice(-16),
].join(':')

const bootstrapAuthenticatedShell = async () => {
  if (!userStore.isLoggedIn || route.name === 'sso-callback') {
    syncGlobalPageContext()
    return
  }
  if (shellBootstrapPromise) {
    const runningIdentity = shellBootstrapIdentity
    await shellBootstrapPromise
    if (userStore.isLoggedIn && runningIdentity !== currentShellIdentity()) {
      await bootstrapAuthenticatedShell()
    }
    return
  }

  const bootstrapIdentity = currentShellIdentity()
  const bootstrapPromise = (async () => {
    try {
      await projectStore.fetchProjects()
      if (projectStore.currentProjectId) {
        projectStore.setCurrentProject(projectStore.currentProjectId)
      }
    } catch (error) {
      console.error('Failed to initialize project context:', error)
    }

    try {
      await Promise.all([
        notificationStore.fetchNotifications(),
        notificationStore.fetchUnreadCount()
      ])
    } catch (error) {
      console.error('Failed to initialize notification menus:', error)
    }

    try {
      await taskStore.fetchPanel({
        project_id: projectStore.currentProjectId || undefined
      })
    } catch (error) {
      console.error('Failed to initialize task panel:', error)
    }

    await refreshLicenseState()

    if (route.name !== 'login' && !appNotificationSocketAttached) {
      notificationStore.connectWebSocket()
      appNotificationSocketAttached = true
    }
    syncGlobalPageContext()
    startAiConversationIndicatorPolling()
  })()
  shellBootstrapIdentity = bootstrapIdentity
  shellBootstrapPromise = bootstrapPromise

  try {
    await bootstrapPromise
  } finally {
    if (shellBootstrapPromise === bootstrapPromise) {
      shellBootstrapPromise = null
      shellBootstrapIdentity = null
    }
  }

  if (userStore.isLoggedIn && bootstrapIdentity !== currentShellIdentity()) {
    await bootstrapAuthenticatedShell()
  }
}

// ---- AI 工作台 ----
const toggleGlobalAiWorkbench = (event) => {
  if (suppressNextAiButtonClick) {
    suppressNextAiButtonClick = false
    event?.preventDefault?.()
    event?.stopPropagation?.()
    return
  }
  aiRuntimeStore.toggleWorkbench()
}

const npcBubbleMessages = computed(() => {
  if (isProjectManagementRoute.value) {
    return [t('需要帮助时，点击我打开 AI 助手。')]
  }
  if (isInProjectContext.value) {
    return [t('有问题时，点击我打开 AI 助手。')]
  }
  return [t('需要帮助时，点击我打开 AI 助手。')]
})

const npcDockStyle = computed(() => ({
  left: `${npcDockPosition.value.x}px`,
  top: `${npcDockPosition.value.y}px`,
  '--global-npc-size': `${npcDockSize.value}px`,
}))

function defaultProjectManagementNpcPosition({ viewportWidth }) {
  const bounds = currentNpcDockBounds()
  return {
    x: Math.max(24, viewportWidth - bounds.size - 86),
    y: Math.max(24, bounds.viewportHeight - bounds.size - 64),
  }
}

function positionWorkbenchNearNpc() {
  const viewportWidth = window.innerWidth || 1440
  const viewportHeight = window.innerHeight || 900
  const width = Math.min(760, Math.max(720, viewportWidth - 32))
  const height = Math.min(620, Math.max(520, viewportHeight - 32))
  aiRuntimeStore.updateWorkbenchLayout({
    width,
    height,
    x: Math.max(12, viewportWidth - width - 230),
    y: Math.max(12, viewportHeight - height - 190),
  })
}

function openGlobalNpcWorkbench(options = {}) {
  if (suppressNextNpcClick) {
    suppressNextNpcClick = false
    return
  }
  if (shouldSuppressGlobalAIWorkbench.value) {
    aiRuntimeStore.closeWorkbench()
    return
  }
  aiRuntimeStore.registerPageContext({
    module: route.name === 'platform-projects' ? 'platform_onboarding' : resolveRouteModule(route.name, route),
    routeName: String(route.name || ''),
    routePath: route.fullPath,
    projectId: activeContextProjectId.value,
    summary: route.name === 'platform-projects'
      ? t('项目管理页 AI 新用户引导')
      : t('当前位于「{0}」页面', [route.meta?.title || String(route.name || t('当前页面'))]),
  })
  positionWorkbenchNearNpc()
  if (options.skipBootstrap) {
    globalWorkbenchRef.value?.skipNextBootstrap?.()
  }
  aiRuntimeStore.openWorkbench()
}

function currentNpcDockBounds() {
  return {
    viewportWidth: window.innerWidth || 1440,
    viewportHeight: window.innerHeight || 900,
    size: npcDockSize.value,
  }
}

function persistNpcDockPosition(position = npcDockPosition.value) {
  if (isProjectManagementRoute.value) return
  writeNpcDockPosition(localStorage, npcDockStorageKey(userStore.userInfo?.id || 'guest'), position)
}

function loadNpcDockHiddenPreference() {
  npcDockHidden.value = readNpcDockHidden(localStorage, npcDockHiddenStorageKey(userStore.userInfo?.id || 'guest'))
}

function hideGlobalNpcDock(event) {
  event?.preventDefault?.()
  event?.stopPropagation?.()
  npcDockHidden.value = true
  npcDockDragging.value = false
  npcDockPointerId.value = null
  suppressNextNpcClick = false
  writeNpcDockHidden(localStorage, npcDockHiddenStorageKey(userStore.userInfo?.id || 'guest'), true)
}

function restoreGlobalNpcDock() {
  npcDockHidden.value = false
  writeNpcDockHidden(localStorage, npcDockHiddenStorageKey(userStore.userInfo?.id || 'guest'), false)
  initNpcDockPosition()
}

function initNpcDockPosition() {
  const bounds = currentNpcDockBounds()
  if (isProjectManagementRoute.value) {
    npcDockPosition.value = clampNpcDockPosition(defaultProjectManagementNpcPosition(bounds), bounds)
    return
  }
  const stored = readNpcDockPosition(localStorage, npcDockStorageKey(userStore.userInfo?.id || 'guest'))
  const fallback = defaultNpcDockPosition(bounds)
  npcDockPosition.value = clampNpcDockPosition(stored || fallback, bounds)
}

function startNpcDockDrag(event) {
  if (!showGlobalNpcDock.value) return
  npcDockDragging.value = true
  npcDockPointerId.value = event.pointerId
  npcDockMoved.value = false
  npcDockDragStart.value = {
    x: event.clientX,
    y: event.clientY,
    dockX: npcDockPosition.value.x,
    dockY: npcDockPosition.value.y,
  }
  event.currentTarget?.setPointerCapture?.(event.pointerId)
}

function onNpcDockDrag(event) {
  if (!npcDockDragging.value || event.pointerId !== npcDockPointerId.value) return
  const start = npcDockDragStart.value
  const next = clampNpcDockPosition({
    x: start.dockX + event.clientX - start.x,
    y: start.dockY + event.clientY - start.y,
  }, currentNpcDockBounds())
  if (Math.abs(event.clientX - start.x) > 4 || Math.abs(event.clientY - start.y) > 4) {
    npcDockMoved.value = true
  }
  npcDockPosition.value = next
}

function stopNpcDockDrag(event) {
  if (!npcDockDragging.value || event.pointerId !== npcDockPointerId.value) return
  npcDockDragging.value = false
  npcDockPointerId.value = null
  event.currentTarget?.releasePointerCapture?.(event.pointerId)
  const clamped = clampNpcDockPosition(npcDockPosition.value, currentNpcDockBounds())
  npcDockPosition.value = clamped
  persistNpcDockPosition(clamped)
  if (npcDockMoved.value) {
    suppressNextNpcClick = true
    window.setTimeout(() => {
      suppressNextNpcClick = false
    }, 180)
  }
}

function handleNpcDockClickCapture(event) {
  if (!suppressNextNpcClick) return
  suppressNextNpcClick = false
  event.preventDefault()
  event.stopPropagation()
}

function handleNpcDockClick(event) {
  if (event.target?.closest?.('.npc-bubble')) return
  openGlobalNpcWorkbench()
}

function handleNpcDockResize() {
  const clamped = clampNpcDockPosition(npcDockPosition.value, currentNpcDockBounds())
  npcDockPosition.value = clamped
  persistNpcDockPosition(clamped)
}

// ---- AI 按钮拖动 ----
function startDragAiButton(event) {
  isDragging.value = true
  _dragMoved = false
  dragStartX.value = event.clientX
  dragStartY.value = event.clientY
  const btn = event.currentTarget
  const rect = btn.getBoundingClientRect()
  buttonX.value = rect.left
  buttonY.value = rect.top
  document.addEventListener('mousemove', onDragAiButton)
  document.addEventListener('mouseup', stopDragAiButton)
  event.preventDefault()
}

function onDragAiButton(event) {
  if (!isDragging.value) return
  const deltaX = event.clientX - dragStartX.value
  const deltaY = event.clientY - dragStartY.value
  if (Math.abs(deltaX) > 3 || Math.abs(deltaY) > 3) _dragMoved = true
  buttonX.value += deltaX
  buttonY.value += deltaY
  dragStartX.value = event.clientX
  dragStartY.value = event.clientY
}

function stopDragAiButton(event) {
  if (!isDragging.value) return
  isDragging.value = false
  document.removeEventListener('mousemove', onDragAiButton)
  document.removeEventListener('mouseup', stopDragAiButton)

  if (_dragMoved) {
    suppressNextAiButtonClick = true
    event.stopPropagation()
    event.preventDefault()
    setTimeout(() => { suppressNextAiButtonClick = false }, 250)
  }

  const uid = userStore.userInfo?.id || 0
  aiButtonX.value = buttonX.value
  aiButtonY.value = buttonY.value
  localStorage.setItem(`ai_btn_x_${uid}`, String(buttonX.value))
  localStorage.setItem(`ai_btn_y_${uid}`, String(buttonY.value))
}

// ---- 生命周期 ----
watch(
  () => userStore.userInfo?.id,
  (userId) => {
    aiRuntimeStore.initWorkbenchLayout(userId || 'guest')
    loadNpcDockHiddenPreference()
    initNpcDockPosition()
  },
  { immediate: true }
)

watch(npcDockSize, () => {
  initNpcDockPosition()
})

watch(
  () => [route.fullPath, projectStore.currentProjectId],
  () => {
    syncGlobalPageContext()
    if (shouldSuppressGlobalAIWorkbench.value && aiRuntimeStore.workbenchOpen) {
      aiRuntimeStore.closeWorkbench()
    } else if (isProjectManagementRoute.value) {
      aiRuntimeStore.closeWorkbench()
    }
    recordNpcRouteVisit(userStore.userInfo?.id || 0, route.name)
  },
  { immediate: true }
)

watch(
  () => route.params.projectId,
  (projectId, previousProjectId) => {
    if (String(projectId ?? '') !== String(previousProjectId ?? '')) {
      artifactPreviewStore.closePreview()
    }
    if (!projectId && projectStore.currentProjectId) {
      void projectStore.setCurrentProject(null)
    }
  },
  { immediate: true },
)

let stopStorageNotice = null
let storageNoticeShown = false
function showStorageNotice() {
  if (storageNoticeShown) return
  storageNoticeShown = true
  message.warning(t('浏览器存储不可用，当前登录和偏好可能无法在刷新后保留。请检查浏览器站点存储设置。'), 8)
}

onMounted(async () => {
  stopStorageNotice = localStorage.subscribe(showStorageNotice)
  if (localStorage.degraded) showStorageNotice()
  uiGuideRuntime = createUiGuideRuntime({ router, route })
  initNpcDockPosition()
  window.addEventListener('resize', handleNpcDockResize)
  window.addEventListener('storage', handleAuthStorageChange)
  userStore.initUser()
  projectStore.clearLegacyProjectSelection()
  await bootstrapAuthenticatedShell()
})

onUnmounted(() => {
  stopStorageNotice?.()
  stopAiConversationIndicatorPolling()
  uiGuideRuntime?.dispose()
  uiGuideRuntime = null
  window.removeEventListener('resize', handleNpcDockResize)
  window.removeEventListener('storage', handleAuthStorageChange)
})

onUnmounted(() => {
  if (appNotificationSocketAttached) {
    notificationStore.disconnectWebSocket(true)
    appNotificationSocketAttached = false
  }
})

/**
 * 注意（用户 2026-09-25）：这两个 watch 的侦听源都改成了**字符串**。
 *
 * 原来写的是 `() => [route.name, activeContextProjectId.value]` / `() => [isLoggedIn, userId]`：
 * Vue 对侦听源的返回值按引用比较，数组每次求值都是新对象，只要依赖被重新求值（例如切会话时
 * 用户/令牌信息被刷新），**即使里面的值一个都没变也会判定为变化并触发回调**——
 * 表现出来就是"每点开一个会话，整个 shell 又 bootstrap 一遍"（projects / license / plugins /
 * 通知 / 任务中心 / 会话列表全被重拉）。
 * 换成字符串后按值比较，值不变就不会触发。
 */
watch(() => `${String(route.name || '')}|${activeContextProjectId.value ?? ''}`, (key, previousKey) => {
  const name = String(key).split('|')[0]
  const previousName = previousKey ? String(previousKey).split('|')[0] : ''
  if (name === 'login' || name === 'license' || name === 'sso-callback') {
    stopAiConversationIndicatorPolling()
    if (appNotificationSocketAttached) {
      notificationStore.disconnectWebSocket(true)
      appNotificationSocketAttached = false
    }
    return
  }
  if (localStorage.getItem('accessToken') && !appNotificationSocketAttached) {
    notificationStore.connectWebSocket()
    appNotificationSocketAttached = true
  }
  startAiConversationIndicatorPolling()
  if (previousName === 'sso-callback' && userStore.isLoggedIn) {
    void bootstrapAuthenticatedShell()
  }
})

watch(() => `${userStore.isLoggedIn ? 'in' : 'out'}|${userStore.userInfo?.id ?? ''}`, async (key, previousKey) => {
  const loggedIn = String(key).startsWith('in|')
  const userId = Number(String(key).split('|')[1]) || null
  const previousUserId = previousKey ? (Number(String(previousKey).split('|')[1]) || null) : null
  if (previousUserId !== userId) {
    artifactPreviewStore.closePreview()
    notificationStore.reset()
    taskStore.reset()
    appNotificationSocketAttached = false
  }
  if (!loggedIn) {
    artifactPreviewStore.closePreview()
    licenseAllowed.value = true
    licenseStatusChecked.value = false
    syncGlobalPageContext()
    return
  }
  recordNpcRouteVisit(userStore.userInfo?.id || 0, route.name)
  await bootstrapAuthenticatedShell()
  startAiConversationIndicatorPolling()
})

async function handleAuthStorageChange(event) {
  if (!localStorage.isNativeStorage(event.storageArea) || event.key !== 'accessToken') return
  const previousUserId = userStore.userInfo?.id ?? null
  userStore.initUser()

  if (!userStore.isLoggedIn) {
    if (route.name !== 'login') await router.replace({ name: 'login' })
    return
  }

  const nextUserId = userStore.userInfo?.id ?? null
  if (String(previousUserId ?? '') !== String(nextUserId ?? '')) {
    // 同上（用户 2026-09-30）：platform-projects 已删除，改为走 `/`（由 resolveProjectEntry 解析到项目工作台）。
      await router.replace('/')
  }
}
</script>

<template>
  <!-- ConfigProvider 承载 Ant Design Vue 内置文案（分页/暂无数据/日期选择等）的本地化，
       它不渲染额外 DOM，因此不会影响 .app-container 的布局。 -->
  <a-config-provider :locale="antdLocale">
    <div class="app-container">
    <!-- 独立页面：登录、授权 -->
    <template v-if="isStandalonePage">
      <router-view />
    </template>

    <!-- 主应用 -->
    <template v-else>
      <router-view />

      <div
        v-if="showGlobalNpcDock"
        class="global-ai-npc-dock"
        :class="{ dragging: npcDockDragging, 'project-management-dock': isProjectManagementRoute }"
        :style="npcDockStyle"
        @pointerdown="startNpcDockDrag"
        @pointermove="onNpcDockDrag"
        @pointerup="stopNpcDockDrag"
        @pointercancel="stopNpcDockDrag"
        @click.capture="handleNpcDockClickCapture"
        @click="handleNpcDockClick"
      >
        <button
          class="global-ai-npc-close"
          type="button"
          :aria-label="$t('关闭 3D 引导')"
          :title="$t('关闭 3D 引导')"
          @pointerdown.stop
          @click.stop="hideGlobalNpcDock"
        >
          ×
        </button>
        <PlatformAiNpc
          :size="npcDockSize"
          :username="userStore.userInfo?.name || userStore.userInfo?.username || $t('用户')"
          :bubble-messages="npcBubbleMessages"
          @open-chat="openGlobalNpcWorkbench({ skipBootstrap: true })"
        />
      </div>

      <button
        v-if="showGlobalNpcRestore"
        class="global-ai-npc-restore"
        type="button"
        :aria-label="$t('恢复 3D 引导')"
        :title="$t('恢复 3D 引导')"
        @click="restoreGlobalNpcDock"
      >
        AI
      </button>

      <!-- 用户 2026-09-30：**去掉悬浮的 AI 对话框**（含悬浮球与浮窗）——
           项目内已有中栏 AI 对话、无项目时也有对话工作台，悬浮窗是重复入口且遮挡内容，故整块移除。
           注意：`aiRuntimeStore.workbench*` 状态**保留**（无项目工作台仍用它），只删 UI 与触发。 -->

    </template>

    <GlobalArtifactPreviewDrawer />

    <div
      v-if="shouldBlockLicense"
      class="license-blocker"
      @click="router.replace({ name: 'license', query: { redirect: route.fullPath } })"
    >
      <div class="license-blocker-card">
        <h2>{{ $t('产品未授权') }}</h2>
        <p>{{ $t('点击任意位置进入授权页面。') }}</p>
        <button type="button">{{ $t('前往授权') }}</button>
      </div>
    </div>
    </div>
  </a-config-provider>
</template>

<style scoped>
.app-container {
  height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--color-background);
  overflow: hidden;
}

.license-blocker {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(15, 23, 42, 0.35);
  backdrop-filter: blur(1px);
  cursor: pointer;
}

.license-blocker-card {
  min-width: 280px;
  max-width: calc(100vw - 48px);
  padding: 20px 24px;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 20px 60px rgba(15, 23, 42, 0.18);
  text-align: center;
}

.license-blocker-card h2 {
  margin: 0 0 8px;
  font-size: 18px;
}

.license-blocker-card p {
  margin: 0 0 16px;
  color: #64748b;
  font-size: 14px;
}

.license-blocker-card button {
  border: 0;
  border-radius: 6px;
  padding: 8px 14px;
  background: #111827;
  color: #fff;
  cursor: pointer;
}

:global(.ai-guide-highlight) {
  position: relative;
  z-index: 1200 !important;
  outline: 3px solid rgba(47, 125, 246, 0.78);
  outline-offset: 4px;
  box-shadow: 0 0 0 9px rgba(47, 125, 246, 0.14), 0 14px 36px rgba(15, 23, 42, 0.18) !important;
  border-radius: 10px;
  transition: outline-color 0.2s ease, box-shadow 0.2s ease;
}

:global(.ai-guide-overlay) {
  position: fixed;
  z-index: 1300;
  max-width: min(320px, calc(100vw - 24px));
  padding: 11px 13px;
  border-radius: 10px;
  background: #ffffff;
  color: #1e293b;
  box-shadow: 0 18px 46px rgba(15, 23, 42, 0.18), inset 0 0 0 1px rgba(191, 219, 254, 0.9);
  pointer-events: none;
}

:global(.ai-guide-overlay strong) {
  display: block;
  margin-bottom: 4px;
  font-size: 13px;
  color: #0f172a;
}

:global(.ai-guide-overlay span) {
  display: block;
  font-size: 12px;
  line-height: 1.45;
  color: #475569;
}

/* AI 浮动按钮 */
.global-ai-npc-dock {
  position: fixed;
  z-index: 970;
  pointer-events: auto;
  width: var(--global-npc-size);
  touch-action: none;
  cursor: grab;
  transition: left 0.22s ease, top 0.22s ease;
  transform-origin: center;
}

.global-ai-npc-dock.dragging {
  z-index: 1002;
  cursor: grabbing;
  transition: none;
}

.global-ai-npc-dock :deep(.platform-ai-npc),
.global-ai-npc-dock :deep(.npc-scene) {
  cursor: inherit;
}

.global-ai-npc-dock.project-management-dock {
  z-index: 975;
  width: var(--global-npc-size);
}

.global-ai-npc-close {
  position: absolute;
  top: 4px;
  right: 4px;
  z-index: 3;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.84);
  color: #64748b;
  box-shadow: 0 8px 22px rgba(15, 23, 42, 0.12);
  cursor: pointer;
  font-size: 17px;
  line-height: 1;
  transition: background 0.16s ease, color 0.16s ease, transform 0.16s ease, box-shadow 0.16s ease;
}

.global-ai-npc-close:hover {
  background: #ffffff;
  color: #0f172a;
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.16);
  transform: translateY(-1px);
}

.global-ai-npc-restore {
  position: fixed;
  right: 22px;
  bottom: 24px;
  z-index: 970;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  height: 34px;
  padding: 0 14px;
  border: 1px solid rgba(79, 70, 229, 0.16);
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.88);
  color: #4338ca;
  box-shadow: 0 14px 34px rgba(67, 56, 202, 0.14);
  backdrop-filter: blur(10px);
  cursor: pointer;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0;
  transition: background 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease;
}

.global-ai-npc-restore:hover {
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(67, 56, 202, 0.2);
  transform: translateY(-1px);
}

.floating-ai-dock {
  position: fixed;
  z-index: 999;
  transition: none;
}

.floating-ai-dock.is-dragging {
  z-index: 1001;
}

.floating-global-ai-btn {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 18px;
  border-radius: 24px;
  border: none;
  background: linear-gradient(135deg, #4F46E5, #7C3AED);
  color: #fff;
  box-shadow: 0 4px 20px rgba(79, 70, 229, 0.35), 0 0 0 4px rgba(79, 70, 229, 0.08);
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
  user-select: none;
  position: relative;
  transition: box-shadow 0.2s, transform 0.2s;
  animation: fab-glow 2.5s ease-in-out infinite;
}

@keyframes fab-glow {
  0%, 100% { box-shadow: 0 4px 20px rgba(79, 70, 229, 0.35), 0 0 0 4px rgba(79, 70, 229, 0.08); }
  50% { box-shadow: 0 4px 28px rgba(79, 70, 229, 0.5), 0 0 0 8px rgba(79, 70, 229, 0.04); }
}

.floating-ai-dock.is-dragging .floating-global-ai-btn {
  box-shadow: 0 8px 36px rgba(79, 70, 229, 0.5), 0 0 0 8px rgba(79, 70, 229, 0.06);
  transform: scale(1.05);
  animation: none;
}

.floating-global-ai-btn:hover {
  box-shadow: 0 6px 32px rgba(79, 70, 229, 0.5), 0 0 0 6px rgba(79, 70, 229, 0.06);
  transform: translateY(-1px);
}

.floating-ai-icon {
  display: flex;
  align-items: center;
}

.fab-badge {
  position: absolute;
  top: 4px;
  right: 4px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #f59e0b;
}

.fab-badge-error {
  background: #ef4444;
}

.fab-running {
  border-color: #8B5CF6;
}

.fab-waiting {
  border-color: #f59e0b;
}

.fab-completed {
  border-color: #10b981;
}

.fab-error {
  border-color: #ef4444;
}

@media (max-width: 720px) {
  .global-ai-npc-dock {
    width: var(--global-npc-size);
  }

  .global-ai-npc-restore {
    right: 14px;
    bottom: 16px;
  }
}
</style>



