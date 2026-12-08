<script setup>
import { browserStorage as localStorage } from '@/utils/browserStorage.js'
import { ref, reactive, computed, provide, watch, watchEffect, nextTick, onMounted, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import { ApartmentOutlined, AppstoreOutlined, ArrowRightOutlined, BarChartOutlined, CheckCircleFilled, ClockCircleOutlined, CloudSyncOutlined, DatabaseOutlined, DownloadOutlined, DownOutlined, EllipsisOutlined, EyeOutlined, FileDoneOutlined, FileTextOutlined, FolderAddOutlined, FolderOutlined, FullscreenExitOutlined, FullscreenOutlined, ImportOutlined, LoadingOutlined, PlayCircleOutlined, PlusOutlined, ProjectOutlined, ReadOutlined, RightOutlined, SafetyCertificateOutlined, SearchOutlined, SyncOutlined, ToolOutlined, UserAddOutlined, WarningOutlined } from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import { useNotificationStore } from '@/stores/notification'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { useAuthzStore } from '@/stores/authz'
import {
  SHELL_CHAT_CONTENT_DEFAULT,
  SHELL_LEFT_COLLAPSED,
  SHELL_RIGHT_DEFAULT,
  SHELL_RIGHT_MIN,
  resolveShellCenterStyle,
  useWorkbenchLayoutStore,
} from '@/stores/workbench-layout'
import ProjectConversationRail from '@/components/app-shell/ProjectConversationRail.vue'
import PanelToggleIcon from '@/components/app-shell/PanelToggleIcon.vue'
import WorkbenchRightPanel from '@/views/project-workbench/WorkbenchRightPanel.vue'
import WorkbenchWindowHost from '@/components/workbench/WorkbenchWindowHost.vue'
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'
import ProjectSkillsPanel from '@/components/workbench/ProjectSkillsPanel.vue'
// 用户 2026-09-30：技能 + AI 工具 二合一（顶部分段 TAB，默认技能）。
import SkillAndToolPanel from '@/components/workbench/SkillAndToolPanel.vue'
// 用户 2026-09-30：文件与回收站改为右栏标签（原来是用户菜单整页跳 /files）。
import MyFiles from '@/views/MyFiles.vue'
import ProjectQualityPanel from '@/components/workbench/ProjectQualityPanel.vue'
import WorkbenchDocumentLibrary from '@/views/project-workbench/WorkbenchDocumentLibrary.vue'
// 用户 2026-09-30：平台管理层下沉 —— 这些原来是 /platform/* 的整页/分区，现在作为项目右栏标签渲染。
import PlatformAssetCenter from '@/views/PlatformAssetCenter.vue'
import AIMonitoringCenter from '@/views/AIMonitoringCenter.vue'
// 用户 2026-09-30：平台管理层下沉 —— 系统设置的分区由**同一个宿主** SystemSettings 按 only-section 渲染
// （裸分区组件是纯展示组件，没有数据与处理器，单独挂会功能不可用）。
import SystemSettings from '@/views/SystemSettings.vue'
import SystemLogPanel from '@/components/system-settings/SystemLogPanel.vue'
import SystemAIGovernancePanel from '@/components/system-settings/SystemAIGovernancePanel.vue'
import SystemLLMPanel from '@/components/system-settings/SystemLLMPanel.vue'
// 用户 2026-09-30：平台层「项目管理」页下沉 —— 导入本体迁移包直接在项目切换下拉里触发（原在 ProjectList 顶部按钮）。
import OntologyPackageImportModal from '@/components/ontology-package/OntologyPackageImportModal.vue'
// 用户 2026-10-19：项目导出入口从「本体模型面板右上角」下移到项目列表每行 —— 迁移包导出走同一个弹框。
import OntologyPackageExportModal from '@/components/ontology-package/OntologyPackageExportModal.vue'
import {
  downloadProjectOntologyExport,
  resolveLatestProjectOntology,
} from '@/utils/projectOntologyExport.js'
// 用户 2026-09-30：原平台层「项目管理」页原样复用（权限/成员、编辑、归档），作为用户菜单里的右栏标签。
import ProjectList from '@/views/ProjectList.vue'
import NotificationCenter from '@/views/NotificationCenter.vue'
import NotificationItemHeading from '@/components/workbench/NotificationItemHeading.vue'
// 用户 2026-09-30：个人账户中心 / 帮助中心也从整页跳转改为右栏标签。
import AccountCenter from '@/views/AccountCenter.vue'
import HelpDocsViewer from '@/views/support/HelpDocsViewer.vue'
// 用户 2026-09-30：安全与合规（三员管理 / 等保）配置面板 —— 全部开关默认关闭、可随时关回。
import SecurityCompliancePanel from '@/components/system-settings/SecurityCompliancePanel.vue'
// 用户 2026-09-30：邀请用户独立入口（自包含组件：自己拉数据、自己增改，不需要宿主带 props）。
import TrainingInvitePanel from '@/components/system-settings/TrainingInvitePanel.vue'
import {
  DEFAULT_PANEL_KEY,
  getPanelMeta,
  panelMatchesRoute,
  resolvePanelKeyFromRouteName,
} from '@/components/workbench/panelRegistry.js'
import { CREATE_DATASOURCE_ACTION, getWorkbenchPrimaryActions } from '@/views/project-workbench/workbenchConfig.js'
import TaskCenterPanel from '@/components/TaskCenterPanel.vue'
import LanguageSwitcher from '@/components/common/LanguageSwitcher.vue'
// 用户 2026-09-30：新建项目统一用这个组件（不再在本文件内联一套）。
import ProjectCreateModal from '@/components/projects/ProjectCreateModal.vue'
import ProjectPipelineTasksPopover from '@/components/projects/ProjectPipelineTasksPopover.vue'
import ProjectSyncRunsModal from '@/components/projects/ProjectSyncRunsModal.vue'
import { normalizeSyncRunsSummary } from '@/utils/syncRunsSummary.js'
import { publishCheckActivity, qualityFindingBadgeCount, refreshPublishCheckActivity, refreshQualityFindingBadge, requestManualCheckOnOpen, requestChangeTodosOnOpen } from '@/views/project-workbench/governanceTodoState.js'
import { changeTodoSummary, loadChangeTodoBadge } from '@/views/project-workbench/changeTodoState.js'
import {
  ensureRailCounts,
  railCounts,
  railOntologyVersions,
  railOntologyRollbacks,
  startRailCountsAutoRefresh,
} from '@/views/project-workbench/railCountsState.js'
// 用户 2026-10-19：项目数据刷新中枢 —— AI 执行完 / 上传完 / 生成完，按域节流刷新左栏统计与各资源树，
// 不做「切会话就整页刷新」那套。
import { describeOntologyRollback } from '@/views/project-workbench/ontologyRollbackState.js'
import { startProjectDataRefreshBridge } from '@/utils/projectDataRefresh.js'
import { DATA_QUALITY_ASSESSMENT_ENABLED, DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE } from '@/utils/dataQualityAssessment.js'

const railCountsRoute = useRoute()

/** 当前项目 id（从左栏所在 URL 里取，避免依赖可能尚未声明的 ref）。 */
function currentRailProjectId() {
  return Number(String(window.location.pathname || '').match(/\/project\/(\d+)/)?.[1] || 0)
}

/** 左栏统计的调度（用户 2026-10-19 提速）：
 *   - 首次进入项目：仍走「空闲 + 2s」，给首屏让位；
 *   - **切换项目**：用户在等数字，立即（最多让一帧）发请求，不再排队到 idle+2s。
 *     已看过的项目会先用会话内缓存秒显，再后台校准。 */
function scheduleRailCounts({ immediate = false, projectId = 0 } = {}) {
  const pid = Number(projectId || currentRailProjectId())
  if (!pid) return
  const run = () => { void ensureRailCounts(pid) }
  if (immediate) {
    if (typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(() => { window.setTimeout(run, 0) })
    } else {
      window.setTimeout(run, 0)
    }
    return
  }
  const delayed = () => { window.setTimeout(run, 2000) }
  if (typeof window.requestIdleCallback === 'function') {
    window.requestIdleCallback(delayed, { timeout: 3000 })
  } else {
    window.setTimeout(delayed, 1500)
  }
}

/** 上一次调度过统计的项目 id：用于区分「切项目」（立即拉）与「同项目路由变化」（TTL 守卫即可）。 */
let lastRailCountsProjectId = 0
/** 首屏仍按懒加载：只有布局挂载后的项目变化才立即预取（避免启动阶段抢首屏带宽）。 */
let railCountsMounted = false


// 用户 2026-09-29：右栏页签状态在 layoutStore 里且**会持久化**，但完全不区分项目 ——
// 于是新建项目 / 切到别的项目 / 刷新进另一个项目，都会带着上一个项目的页签与选中项
// （真机表现：TAB 写着"本体模型"，下面却是别的模块的空页）。
// 口径：**同一项目内刷新保留页签**；只要"页签归属的项目 ≠ 当前项目"就重置。
const SHELL_LAYOUT_PROJECT_KEY = 'datagov_shell_layout_project'

/** 用户 2026-09-30：上一次同步过的项目 id（内存判定，避免只靠 localStorage 漏判）。 */
const lastSyncedProjectId = ref(0)

/** 用户 2026-09-30：当前是否处于"不选择项目"状态（没有项目时左栏模块菜单不可点）。 */
const projectless = computed(() => !(projectStore.currentProjectId || route.params.projectId))

function syncShellLayoutProject() {
  const pid = currentRailProjectId()
  if (!pid) {
    // 用户 2026-09-30：**"不选择项目"时右侧栏页签一律清空** —— 页签都属于某个项目，没有项目就没有页签。
    // （原来这里直接 return，导致从项目切到无项目时旧页签还挂在右栏上。）
    layoutStore.resetLayout()
    lastSyncedProjectId.value = 0
    try {
      localStorage.removeItem(SHELL_LAYOUT_PROJECT_KEY)
    } catch (error) {
      /* 忽略：存不了也不影响功能 */
    }
    return
  }
  // 用户 2026-09-30：判定"项目变了"**优先用内存变量** —— 无项目时我们会清掉 localStorage 的归属键，
  // 若只读 localStorage，从无项目切回项目、或项目↔项目切换时会读到 0 而**漏掉重置**（真机实测到的 BUG）。
  let owner = lastSyncedProjectId.value
  if (!owner) {
    try {
      owner = Number(localStorage.getItem(SHELL_LAYOUT_PROJECT_KEY) || 0)
    } catch (error) {
      owner = 0
    }
  }
  if (owner && owner !== pid) layoutStore.resetLayout()
  // 记录"上一次的项目"（内存 + 本地各一份：内存保证会话内切换可靠，本地保证刷新后仍能识别归属）。
  lastSyncedProjectId.value = pid
  try {
    localStorage.setItem(SHELL_LAYOUT_PROJECT_KEY, String(pid))
  } catch (error) {
    /* 忽略：隐私模式等场景下存不了也不影响功能 */
  }
}

/** 项目数据刷新中枢 + 左栏统计自动刷新的停止函数（布局卸载时释放监听）。 */
let stopProjectDataRefreshBridge = null
let stopRailCountsAutoRefresh = null

onMounted(() => {
  syncShellLayoutProject()
  railCountsMounted = true
  lastRailCountsProjectId = currentRailProjectId()
  // 通知摘要首屏读取后，打开消息菜单立即能看到最新任务状态。
  void notificationStore.fetchNotifications({ limit: 50 }).catch(() => null)
  void notificationStore.fetchUnreadCount().catch(() => null)
  // 用户 2026-10-10：首屏统计仍懒加载（空闲 2s 后才请求，不影响首屏）；
  // 2026-10-19：切项目改为立即拉（见 scheduleRailCounts 的 immediate 分支）。
  scheduleRailCounts()
  // 用户 2026-10-19：AI 执行完 / 上传完 / 生成完后，统计数字按域节流刷新（中枢统一合并频率）。
  // 事件没带 project_id 时用当前 URL 的项目兜底，避免漏刷。
  stopProjectDataRefreshBridge = startProjectDataRefreshBridge({ resolveProjectId: currentRailProjectId })
  stopRailCountsAutoRefresh = startRailCountsAutoRefresh()
})

watch(() => railCountsRoute.path, () => {
  syncShellLayoutProject()
  const pid = currentRailProjectId()
  const projectChanged = Boolean(pid) && pid !== lastRailCountsProjectId
  lastRailCountsProjectId = pid
  if (projectChanged) {
    // 切项目：用户在等数字 → 立即拉（同项目路由变化仍由 TTL 守卫，不重复请求）
    scheduleRailCounts({ immediate: true, projectId: pid })
  } else if (pid) {
    void ensureRailCounts(pid)
  }
})

import { KNOWLEDGE_MODULE_LABEL } from '@/utils/knowledgeNavigation'
import {
  buildProjectEntryRoute,
  buildProjectModuleNavItems,
} from '@/utils/projectWorkspaceMode'
import { resolveProjectWorkspaceRedirect } from '@/utils/projectWorkspaceNavigation'
import {
  loadPluginManifest,
  PLUGIN_MANIFEST_INVALIDATED_EVENT,
  projectPluginMenuItems,
} from '@/utils/pluginEntries'
import api from '@/api'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { formatAppDate, formatAppDateTime, parseAppTimestamp } from '@/utils/time.js'
import OnboardingGuide from '@/components/onboarding/OnboardingGuide.vue'
import { t } from '@/i18n'

const router = useRouter()
const route = useRoute()
const projectStore = useProjectStore()
const userStore = useUserStore()
const authzStore = useAuthzStore()
const notificationStore = useNotificationStore()
const usesOntoPlatoShell = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'

// ---- menu state ----
const showProjectMenu = ref(false)
const showUserMenu = ref(false)
const showNotificationMenu = ref(false)
const taskPanelInitialTab = ref('runs')
/** 右栏「任务中心」标签里的面板实例：用于重复点入口时切到目标视图。 */
const shellTaskCenterRef = ref(null)
const taskPanelFilter = ref('all')
const notificationFilter = ref('all')
const notificationFilterOptions = computed(() => [
  { key: 'unread', label: t('未读') },
  { key: 'all', label: t('全部') },
])
const downloadingPackage = ref(null)
const pluginNavItems = ref([])
/** 插件清单是否已解析（用户 2026-09-25）：它决定「数据同步 / 本体查看」这两行是否已到位。
 *  未就绪时菜单先渲染一个等高占位行，避免插件项晚到把菜单撑高 → 上部分内容位移/被滚动。 */
// Fused module declares its own entries, so the menu must not wait for the plugin directory.
const pluginNavResolved = ref(import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato')

// The fused module declares its own synchronization entry: it must not depend on
// the legacy remote-plugin directory, otherwise the menu row disappears whenever
// that plugin is unhealthy or stopped.
const LOCAL_DATA_SYNC_ITEM = Object.freeze({
  key: 'project-data-sync',
  label: '数据同步',
  pluginName: 'remote.data_sync_service',
  route: '/project/:projectId/plugins/project-data-sync',
  entry: Object.freeze({
    type: 'project_menu', key: 'project-data-sync', label: '数据同步',
    route: '/project/:projectId/plugins/project-data-sync',
  }),
})
const remoteDataSyncNavItem = computed(() => {
  if (fusionSinglePanel) return LOCAL_DATA_SYNC_ITEM
  return pluginNavItems.value.find(item => (
    item.key === 'project-data-sync'
    || item.pluginName === 'remote.data_sync_service'
    || item.entry?.key === 'project-data-sync'
  )) || null
})
let appNotificationSocketAttached = false

// ---- create project modal ----
const showCreateModal = ref(false)
const creating = ref(false)
const createStep = ref('template')
const selectedTemplate = ref(null)
const projectTemplates = ref([])
const projectTemplatesLoading = ref(false)
const projectForm = reactive({ name: '', description: '' })

const blankProjectTemplate = {
  id: 'blank',
  name: '空白项目',
  summary: t('从零开始，自由配置数据源、本体模型和映射规则'),
  tags: [t('完全自定义')],
  bgColor: '#F1F5F9',
  namePlaceholder: t('我的数据治理项目'),
  formDescription: '',
  data: null,
  svgPath: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#475569" stroke-width="1.5"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>',
}

function getIndustryTemplateColor(index) {
  const colors = ['#FEF3C7', '#DBEAFE', '#D1FAE5', '#FEE2E2', '#EDE9FE', '#FCE7F3', '#E0F2FE']
  return colors[index % colors.length]
}

function getIndustryTemplateIcon(index) {
  const icons = [
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#92400E" stroke-width="1.5"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>',
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#1E40AF" stroke-width="1.5"><path d="M2 20a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8l-7 5V8l-7 5V4a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2Z"/></svg>',
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#065F46" stroke-width="1.5"><path d="M12 2v20M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>',
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#991B1B" stroke-width="1.5"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>',
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#5B21B6" stroke-width="1.5"><path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3Z"/><path d="M8.5 10.5h7"/><path d="M8.5 13.5h7"/></svg>',
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#9D174D" stroke-width="1.5"><path d="M4 7h16"/><path d="M7 3v8"/><path d="M17 3v8"/><rect x="4" y="5" width="16" height="16" rx="2"/></svg>',
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#0F766E" stroke-width="1.5"><path d="M4 19h16"/><path d="M6 16V8"/><path d="M12 16V5"/><path d="M18 16v-6"/></svg>',
  ]
  return icons[index % icons.length]
}

// ---- nav items (project level) ----
// 透传模式已下线（2026-10-10）：项目不再有模式分支，菜单统一按标准项目渲染。
const navItems = computed(() => {
  const builtinItems = buildProjectModuleNavItems({
    knowledgeLabel: KNOWLEDGE_MODULE_LABEL,
  })
  const declared = fusionSinglePanel ? [LOCAL_DATA_SYNC_ITEM, ...pluginNavItems.value] : pluginNavItems.value
  const pluginItems = declared.filter((item, index) => (
    declared.findIndex(other => other.key === item.key) === index
    && !builtinItems.some(existing => existing.key === item.key)
  ))
  // 注意：下面的 `.map()` 会产生**新对象**，所以排除"其它插件项"必须按**原始对象**做 identity 比对
  // （`dataSyncSourceItems`）。直接用 map 后的数组 `includes` 会匹配不上，
  // 数据同步会在左栏出现**两行**（一行带胶囊、一行不带）—— 2026-10-11 真机踩到过。
  const dataSyncSourceItems = pluginItems.filter(item => (
    item.key === 'project-data-sync'
    || item.pluginName === 'remote.data_sync_service'
    || item.entry?.key === 'project-data-sync'
  ))
  const dataSyncItems = dataSyncSourceItems.map(item => (
    // 用户 2026-10-11：「数据同步」行右侧挂「同步任务」胶囊（有进行中/刚失败才出现），
    // 与「数据源」行的「后台任务」同一套交互。trailing 是行的挂件契约，见模板的 chips 区。
    { ...item, trailing: [...(item.trailing || []), 'sync-runs'] }
  ))
  const otherPluginItems = pluginItems.filter(item => !dataSyncSourceItems.includes(item))
  return [...builtinItems, ...dataSyncItems, ...otherPluginItems]
})

const selectedKey = ref('project-workbench')

/**
 * 用户 2026-09-25 ①：右栏 TAB 与左栏菜单**双向联动** —— 右栏停在哪个面板，
 * 左栏对应的那一行就保持选中（点「资料库」后左栏不再失焦）。
 * 规则：把 activePanel 依次与 shellMenuItems 的 panelKey / key 对齐；对不上就保持"工作台"。
 */
// 用户 2026-09-25 ①：右栏 TAB 与左栏菜单**双向联动** —— 右栏停在哪个面板，左栏对应行保持选中。
// 注意：shellMenuItems 在本文件更靠后声明；若用 { immediate: true }，回调会在 setup 阶段执行并踩 TDZ
// （真机因此整壳白屏：Cannot access '...' before initialization），所以初次同步必须放到 nextTick（setup 之后）。
function syncSelectedKeyFromPanel(panel) {
  if (!panel) return
  const hit = shellMenuItems.value.find((item) => item.panelKey === panel || item.key === panel)
  selectedKey.value = hit ? hit.key : 'project-workbench'
}
// 用 watchEffect + flush:'post'（而非 immediate watcher）：面板值在 setup 期间就已由 store/query 定好，
// 立即执行的 watcher 会错过"首次即已确定"的情况；post 冲刷还能避开 shellMenuItems 的 TDZ。
// 面板来源优先级：URL 的 ?panel=（左栏菜单点击写的就是它，最可靠）→ 否则用右栏当前面板。
// 真机发现：直接深链 ?panel=files.library 时 shellLayout.activePanel 与之一致性不稳定，
// 只用 activePanel 会导致「资料库」行不高亮，因此以 query 为主。
watchEffect(
  () => syncSelectedKeyFromPanel(String(route.query.panel || '') || rightActivePanel.value),
  { flush: 'post' },
)

// ---- 项目内三栏壳（方案 §10 / D14–D18）----
// A 左栏（项目切换 + 菜单 + 会话列表 + 底部）/ B 中栏 AI 对话 / C 右栏工作台；
// 项目内不再有顶栏，平台管理层（PlatformLayout）不受影响。
const aiRuntimeStore = useAiRuntimeStore()
const layoutStore = useWorkbenchLayoutStore()
const shellLayout = computed(() => layoutStore.layout)
const showFullRail = computed(() => usesOntoPlatoShell || shellLayout.value.leftVisible)
// Keep the right-column maximize state reactive; it is a Pinia ref and must not be read as a plain bool.
const rightMaximized = computed(() => layoutStore.rightMaximized)
// The fused module shows one workbench at a time: the left menu is the switcher.
const fusionSinglePanel = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'
watch(
  () => [shellLayout.value.openPanels.length, shellLayout.value.rightVisible],
  ([openCount, rightVisible]) => {
    if ((!openCount || !rightVisible) && rightMaximized.value) layoutStore.toggleRightMaximized(false)
  },
)
let shellLayoutInitialized = false
const shellLeftStyle = computed(() => {
  const width = showFullRail.value
    ? shellLayout.value.leftWidth
    : SHELL_LEFT_COLLAPSED
  return { width: `${width}px`, minWidth: `${width}px` }
})
const shellCenterStyle = computed(() => {
  const style = resolveShellCenterStyle(shellLayout.value)
  return shellLayout.value.rightVisible
    ? { ...style, flex: '1 1 0', minWidth: 'min(24%, 320px)' }
    : style
})
const shellRightStyle = computed(() => {
  // 占满页面（用户 2026-09-25）：左栏与中栏被隐掉，右栏改为自适应铺满整页
  if (rightMaximized.value) return { flex: '1 1 auto', width: 'auto', minWidth: '0' }
  return {
    width: `${shellLayout.value.rightWidth}px`,
    minWidth: `min(${SHELL_RIGHT_MIN}px, 50%)`,
  }
})

/** 中栏 AI 面的模块绑定：项目内所有页面统一 project_workbench。
 *  （会话面取 `pageContext.module || aiModule`，这里是 pageContext 还没送到时的兜底。） */
const shellAiModule = computed(() => 'project_workbench')

/** 右栏标签页（方案 §10.5）：路由型面板由路由决定，其余由 store 的激活标签决定。 */
const routePanelKey = computed(() => resolvePanelKeyFromRouteName(route.name))
const rightActivePanel = computed(() => (
  routePanelKey.value !== DEFAULT_PANEL_KEY
    ? routePanelKey.value
    : shellLayout.value.activePanel
))
const rightShowsRoutePanel = computed(() => panelMatchesRoute(rightActivePanel.value, route.name))

/**
 * 路由型面板的挂载标识（用户 2026-10-19）：
 * 同一路由下切换工作台模块（左栏「本体模型/资料库/知识资产/数据源/问数语义」）
 * 只是 `activePanel` / `?tab=` 变，**不能重挂载整个工作台** —— 否则每点一次左栏菜单，
 * 工作台就会重跑首屏加载（本体+图谱+数据源表结构+知识资产+问数语义+映射+版本），
 * 表现为右侧树/图谱/列表被反复刷新。这里用路由名做挂载键：真正换页面（工作台↔本体查看↔插件）
 * 才重挂载；手工「刷新」由 panelRefreshTicks 单独触发。
 */
const routePanelMountKey = computed(() => 'route:' + String(route.name || rightActivePanel.value || ''))

/** 右栏内容区是否真的有东西可渲染（用于空态引导，用户 2026-09-25）：
 *  没有激活面板、或激活的面板既不是当前路由能渲染的面板、也不是壳自管面板时，会渲染成一片空白——这时给一条极简引导。
 *
 *  用户 2026-09-30 修复：原来是硬编码清单 `SHELL_OWNED_PANELS`，平台管理层下沉新加的 `platform.*` 面板不在清单里
 *  → `rightPanelHasContent` 判为 false → **空占位块与面板同时显示**。
 *  改为**按注册表判定**：注册过、且不是路由承载的面板，都算"壳自管、有内容"，
 *  这样以后再加面板不会再漏（漏了就会重现"内容 + 空态并存"）。 */
const rightPanelHasContent = computed(() => {
  const active = rightActivePanel.value
  if (!active) return false
  if (rightShowsRoutePanel.value) return true
  const meta = getPanelMeta(active)
  return Boolean(meta) && !meta.routeBacked
})
watch(
  routePanelKey,
  (key) => {
    if (key !== DEFAULT_PANEL_KEY) layoutStore.openPanel(key)
  },
  { immediate: true },
)

/**
 * §10.7 URL 契约：URL 只承载可分享/可恢复的最小信息——当前标签 + 已开标签。
 * 面板内部状态（筛选、选中项）不进 URL，避免两套状态源。
 * 未知 key 由注册表的 clamp 静默过滤（不弹错误框）。
 */
/**
 * 深链 `?tab=` → 右栏面板 key（与 panelRegistry 的 module 对应）。
 * 用途：有些入口/旧链接只带 `?tab=knowledge`（没有 `panel`/`open`），刷新后如果
 * 只按**持久化布局**渲染标签，就会出现「TAB 写着本体模型、内容是知识资产」的错配
 * （2026-10-20 用户真机）。这里以 tab 为准补出对应面板。
 */
const TAB_PANEL_KEYS = Object.freeze({
  objects: 'ontology.model',
  data: 'ontology.data',
  datasource: 'ontology.data',
  knowledge: 'ontology.knowledge',
  questions: 'ontology.model',
  analyticsSemantics: 'ontology.analytics',
  analytics: 'ontology.analytics',
})

function applyPanelsFromQuery() {
  let panel = String(route.query.panel || '').trim()
  const open = String(route.query.open || '')
    .split(',')
    .map(item => item.trim())
    .filter(Boolean)
  // 只有 ?tab=（没有 panel/open）时：按 tab 推导面板，避免标签标题来自持久化 activePanel、
  // 内容却来自当前 tab 的错配（用户 2026-10-20 报的"刷新后标题和内容不匹配"）。
  if (!panel) {
    panel = TAB_PANEL_KEYS[String(route.query.tab || '').trim()] || ''
  }
  if (!panel && !open.length) return
  // 用户 2026-11-26：**只做并集，不做裁剪**。
  // 打开标签的唯一事实源是 store（openPanel / closePanel 直接改它），URL 只是它的可恢复快照；
  // 用一个**过期的** URL 去重建标签集，会静默关掉用户刚打开的面板（帮助中心就这么被关掉过）。
  // 反过来"多留一个标签"最多是刷新后多一页，代价远小于丢用户操作。
  const currentOpen = (shellLayout.value.openPanels || []).map(item => String(item)).filter(Boolean)
  const nextOpen = [...new Set([...currentOpen, ...open, panel].filter(Boolean))]
  layoutStore.patchLayout({
    openPanels: nextOpen,
    activePanel: panel || shellLayout.value.activePanel,
  })
  // 深链校正（用户 2026-09-25 报的"数据源有时候没有数据/空态样式不对"）：
  // 只带 ?panel=ontology.data 而不带 ?tab=data 的 URL（手工输入、书签、恢复）会让工作台
  // 停留在**别的模块**（右栏是数据源、左树却是知识资产；空态能力页也会显示成别的模块的）。
  // syncPanelsToQuery 会写 ?tab=，但这里从不回填 → 按当前面板把 tab 校正回来。
  syncModuleTabWithPanel()
}

/** 把 ?tab= 对齐到当前面板所属模块（模块型面板：本体模型 / 数据源 / 知识资产 / 问数语义）。 */
function syncModuleTabWithPanel() {
  const module = getPanelMeta(shellLayout.value.activePanel)?.module
  if (!module) return
  if (String(route.query.tab || '').trim() === module) return
  const next = { ...route.query, tab: module }
  if (route.name === 'project-workbench') {
    router.replace({ query: next }).catch(() => {})
    return
  }
  router.push({
    name: 'project-workbench',
    params: { projectId: currentProjectId.value || route.params.projectId },
    query: next,
  }).catch(() => {})
}

function syncPanelsToQuery() {
  const next = { ...route.query }
  // ?open= 必须是**全部**已打开标签：早期版本把默认标签剔除，靠着 clampOpenPanels
  // 强制补回默认标签才没暴露问题；现在没有常驻标签了，剔除会导致切标签时默认标签丢失。
  const all = [...shellLayout.value.openPanels]
  if (all.length) next.open = all.join(',')
  else delete next.open
  if (shellLayout.value.activePanel) next.panel = shellLayout.value.activePanel
  else delete next.panel
  // 模块型面板（本体模型/数据源/知识资产/问数语义）把模块写进 ?tab=，
  // 工作台据此显示对应模块 —— 每个标签一个模块（用户 2026-09-25）。
  const module = getPanelMeta(shellLayout.value.activePanel)?.module
  if (module) next.tab = module
  else delete next.tab
  if (
    String(next.panel || '') === String(route.query.panel || '')
    && String(next.open || '') === String(route.query.open || '')
    && String(next.tab || '') === String(route.query.tab || '')
  ) {
    return
  }
  router.replace({ query: next }).catch(() => {})
}

/**
 * 路由型插件页（数据同步 / 本体查看）**独占右栏** —— `rightActivePanel` 在
 * `routePanelKey !== DEFAULT_PANEL_KEY` 时**由路由决定**，store 里的 activePanel 不参与。
 *
 * 于是「在数据同步标签下点别的标签 / 关掉这个标签」都会失效：store 改了，但右栏仍按路由渲染插件页，
 * 标签栏也一直停在数据同步（2026-10-11 用户报的 BUG）。
 *
 * 修法：store 改完之后判断「路由现在想要的面板是不是还是 store 的激活面板」，
 * 不是就**先把路由切回工作台**（带上最新的 panel/open/tab），再让右栏完全由 store 决定。
 * 只关"别的标签"时路由仍然想要当前面板，此时不切路由（否则会把用户从插件页踢走）。
 */
function routeClaimsRightPanel() {
  return routePanelKey.value !== DEFAULT_PANEL_KEY
}

function routePanelStillWanted() {
  if (!routeClaimsRightPanel()) return true
  return String(shellLayout.value.activePanel || '') === String(routePanelKey.value)
}

/** 把路由切回工作台，并把 store 当前的 panel / 已开标签 / 模块 tab 写进 query（与 syncPanelsToQuery 同口径）。 */
function leaveRoutePanelToWorkbench() {
  const activePanel = String(shellLayout.value.activePanel || '')
  const next = { ...route.query }
  if (activePanel) next.panel = activePanel
  else delete next.panel
  if (!activePanel) {
    delete next.tab
    delete next.view
  }
  const open = (shellLayout.value.openPanels || []).map(item => String(item)).filter(Boolean)
  if (open.length) next.open = open.join(',')
  else delete next.open
  const module = getPanelMeta(activePanel)?.module
  if (module) next.tab = module
  else delete next.tab
  router
    .replace({
      name: 'project-workbench',
      params: { projectId: currentProjectId.value || route.params.projectId },
      query: next,
    })
    .catch(() => {})
}

/** 标签操作（选中 / 关闭 / 关闭其他 / 关闭所有）之后的统一收口。 */
function afterPanelMutation() {
  // 路由型标签若已从 openPanels 移除，路由也必须退回工作台；不能让 router-view 留在
  // 旧路由上（右栏已隐藏、最大化还隐藏左右栏时会整页白屏）。
  if (routeClaimsRightPanel() && !shellLayout.value.openPanels.includes(routePanelKey.value)) {
    leaveRoutePanelToWorkbench()
    return
  }
  // 路由型标签重新激活（也包括关闭当前标签后回落）时，必须恢复其承载路由。
  // 只写 panel=sync.plugin 会仍停在工作台路由，router-view 被隐藏而显示空态。
  const active = shellLayout.value.activePanel
  if (active === 'sync.plugin') {
    const name = 'project-remote-plugin'
    if (route.name !== name) {
      const query = { ...route.query, panel: active, open: shellLayout.value.openPanels.join(',') }
      delete query.tab
      const params = { projectId: currentProjectId.value || route.params.projectId }
      params.pluginKey = remoteDataSyncNavItem.value?.key || 'project-data-sync'
      router.replace({ name, params, query }).catch(() => {})
      return
    }
  }
  if (routePanelStillWanted()) syncPanelsToQuery()
  else leaveRoutePanelToWorkbench()
}

function handleSelectPanel(key) {
  layoutStore.setActivePanel(key)
  afterPanelMutation()
}

function handleClosePanel(key) {
  layoutStore.closePanel(key)
  afterPanelMutation()
}

/** 标签右键：关闭其他 / 关闭所有（用户 2026-09-25）。 */
function handleCloseOtherPanels(key) {
  layoutStore.closeOtherPanels(key)
  afterPanelMutation()
}

/** 标签右键「刷新」（用户 2026-09-25）：让该面板重挂载一次＝重新拉数据。
 *  用 key 自增而不是给每个面板加 refresh 方法，面板多、形态杂时最省事且不侵入各面板。 */
const panelRefreshTicks = ref({})
function panelRefreshKey(key) {
  // 不用模板字符串：避免任何外部脚本改写时把 ${} 吃掉。
  // **键里必须带当前项目 id**（2026-10-12 用户报「切换项目后右侧 TAB 内容没更新」）：
  // 右栏各面板只靠 `:key` 决定是否重挂载，而 key 里没有项目 → 切项目时组件实例被复用，
  // 只有自己 watch(projectId) 的面板才会刷新，其余（资料库/质检/任务中心/平台面板…）
  // 会继续显示上一个项目的数据。带上项目 id 后，切项目 = 全部面板重挂载 = 各自重新拉数据。
  // 读 `projectStore.currentProjectId`（本文件早期就声明的 store 实例）而不是后面的
  // `currentProjectId` computed：这个函数可能在 setup 阶段被调用，用后者会 TDZ。
  const projectScope = String(projectStore.currentProjectId || route.params.projectId || 'none')
  return 'panel-' + projectScope + '-' + String(key) + '-' + String(panelRefreshTicks.value[key] || 0)
}
function handleRefreshPanel(key) {
  const target = String(key || '')
  if (!target) return
  const next = { ...panelRefreshTicks.value }
  next[target] = (next[target] || 0) + 1
  // 用户 2026-09-30 修复：路由型面板用的是带 `route:` 前缀的挂载键，而刷新菜单传进来的是**不带前缀的面板 key**
  // → 原来只 bump 了裸 key，key 根本没变 → 这些主力面板点「刷新」完全没有反应。
  // 2026-10-19：路由型面板的键改为按**路由名**（同一路由下切模块不重挂载），这里同步 bump 该键。
  if (target === String(rightActivePanel.value || '')) {
    const routeKey = routePanelMountKey.value
    next[routeKey] = (next[routeKey] || 0) + 1
  }
  panelRefreshTicks.value = next
}

function handleCloseAllPanels() {
  layoutStore.closeAllPanels()
  afterPanelMutation()
}

function openSkillsPanel() {
  // 用户 2026-09-30：菜单「技能」入口改为打开**技能 + AI 工具 二合一**面板（默认技能那一栏）。
  layoutStore.openPanel('skills.tools')
  // 用 afterPanelMutation 而不是裸 syncPanelsToQuery（2026-10 修）：停在「数据同步 / 本体查看」
  // 这类**路由型面板**上时，只改 store 不会让右栏换内容（右栏由路由决定），
  // 于是面板明明"打开了"却仍显示插件页 —— 必须先按同一套收口逻辑把路由切回工作台。
  afterPanelMutation()
}

function openFilesPanel() {
  layoutStore.openPanel('files.library')
  afterPanelMutation()
}

/** 左栏「数据质量评估」入口：按 §10.6 打开 quality.center 面板（完整质量中心从面板里再进）。 */
function openQualityPanel() {
  if (!DATA_QUALITY_ASSESSMENT_ENABLED) {
    message.warning(DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE)
    return
  }
  layoutStore.openPanel('quality.center')
  afterPanelMutation()
}

/**
 * 资料库空态能力卡「从数据源导入」（用户 2026-09-25）：
 * 复用左栏点击逻辑切到「数据源」模块，那里上传的文件型数据源解析后会汇总进资料库。
 */
function openDataSourceModuleFromLibrary() {
  const item = shellMenuItems.value.find(entry => entry.tab === 'data')
  if (item) handleNavClick(item)
}

watch(
  // 只盯这两个参数**本身**的变化（用户 2026-11-26）：
  // 原来写成 `() => [route.query.panel, route.query.open]`，每次求值都会返回一个**新数组**，
  // 于是任何 query 变化（?doc=、conversation_id、governance_todos…）都会触发 applyPanelsFromQuery，
  // 按当时的 URL 重建整个标签集。帮助中心把选中文档写进 ?doc= 时正是踩到这里：
  // 一次无关的 query 写入就把刚打开的面板标签清掉了（表现为"帮助中心自动关闭"）。
  [() => route.query.panel, () => route.query.open],
  applyPanelsFromQuery,
  { immediate: true },
)

// 深链再兜一次：setup 期 initLayout / 路由重定向都可能晚于首次套用，
// 挂载后补一次（幂等），保证 ?panel= / ?open= 一定能生效。
onMounted(() => {
  applyPanelsFromQuery()
})
const shellConversationOptions = computed(() => (aiRuntimeStore.workbenchConversationList || []).map(item => ({
  value: item.conversation_id,
  label: item.title || item.conversation_id,
  runtime_status: item.runtime_status || item.last_execution_status || item.status,
  has_unread: item.has_unread,
  read_state: item.read_state,
  unread_count: item.unread_count,
  last_message_at: item.last_message_at,
  last_accessed_at: item.last_accessed_at,
  created_at: item.created_at,
  updatedAt: item.last_message_at || item.updated_at || item.created_at,
})))
const shellConversationId = computed(() => aiRuntimeStore.workbenchConversationId || '')

/**
 * 左栏菜单（上）= 右栏面板启动器（方案 §10.3）。
 * 前四项是把工作台内部 rail 的模块**提上来**：它们复用工作台已有的 `?tab=` 深链，
 * 由 ProjectWorkbench 消费（见其 `route.query.tab` watcher）；后两项是原有路由菜单。
 */
/** 左栏「本体」组：每个菜单各自开一个右栏标签（用户 2026-09-25）。
 *  trailing 决定该行右侧挂哪些极简图标入口（后台任务 / 本体发布检查 / 变更待办 / 数据质量）。 */
const WORKBENCH_MODULE_MENU = [
  // 菜单行只留与具体模块强相关的胶囊：数据源行＝后台任务 + 变更待办（有变更才出现，用户 2026-09-25）。
  // 项目级入口的落位：本体发布检查 = 本体模型行右侧胶囊；数据质量评估 = 右栏数据源树顶部（底部强调区已撤掉）。
  // 顺序（用户 2026-09-25）：资料库 → 知识资产 → 数据源 → 本体模型 → 问数语义 → 数据同步 → 本体查看。
  // 资料库（文件库）与数据同步、本体查看在 shellMenuItems 里排位，这里只列本体四模块。
  { key: 'workbench-knowledge', label: t('知识资产'), tab: 'knowledge', panelKey: 'ontology.knowledge', trailing: [] },
  { key: 'workbench-data', label: t('数据源'), tab: 'data', panelKey: 'ontology.data', trailing: ['pipeline', 'changes'] },
  // 本体模型行右侧挂「发布检查」（行内简写；全称「本体发布检查」）（用户 2026-09-25：从底部项目级入口挪到这一行的右侧）
  { key: 'workbench-ontology', label: t('本体模型'), tab: 'objects', panelKey: 'ontology.model', trailing: ['governance'] },
  { key: 'workbench-analytics', label: t('问数语义'), tab: 'analyticsSemantics', panelKey: 'ontology.analytics', trailing: [] },
]

/** 后台任务弹框（用户 2026-09-25：入口＝数据源行右侧的小图标，点开是弹框；不再是顶栏气泡）。 */
const pipelineTasksOpen = ref(false)
const pipelineTaskCounts = ref({ active: 0, awaiting: 0 })
// 2026-10-15（S6）：文件行准入待确认机器已退役，后台任务只剩「文件接入」进行中的任务
const pipelineTasksTooltip = computed(() => {
  const { active } = pipelineTaskCounts.value
  if (active > 0) return t('后台任务：{0} 项进行中', [active])
  return t('后台任务：文件接入任务')
})

function openPipelineTasks() {
  pipelineTasksOpen.value = true
}

/**
 * 同步任务胶囊（用户 2026-10-11）：入口＝「数据同步」行右侧，点开是弹框。
 * 数据来自主服务代理 `GET /v1/data-sync/runs`（插件侧只读 release_batches 单表）。
 * 轮询策略：有进行中的批次时 15s 一次，空闲时 60s 一次探测新任务——它只是一条轻量只读查询，
 * 但没必要在空闲时也按高频打。
 */
const syncRunsOpen = ref(false)
const syncRunsLoading = ref(false)
const syncRunsSummary = ref({ items: [], active_count: 0, failed_count: 0 })
let syncRunsTimer = null

const syncRunsItems = computed(() => (
  Array.isArray(syncRunsSummary.value?.items) ? syncRunsSummary.value.items : []
))
// 2026-10-21：ONN 一键同步只在 `onn_sync_runs` 里，结构阶段不产生 ReleaseBatch；
// 胶囊必须把两类来源合起来数，否则「本体结构同步中」时左栏没有任何提示。
const syncRunsView = computed(() => normalizeSyncRunsSummary(syncRunsSummary.value))
const syncRunsOnnItems = computed(() => syncRunsView.value.onnItems)
const syncRunsActiveCount = computed(() => syncRunsView.value.activeCount)
// 胶囊只提示"最近一次同步失败且 30 分钟内"的连续失败；历史失败留在同步历史里看，
// 不再让左栏长期挂着红色失败提示（用户 2026-10-21 反馈）。
const syncRunsCapsuleFailedCount = computed(() => syncRunsView.value.capsuleFailedCount)
const syncRunsChipVisible = computed(() => syncRunsActiveCount.value > 0 || syncRunsCapsuleFailedCount.value > 0)
const syncRunsTooltip = computed(() => {
  if (syncRunsActiveCount.value > 0) return t('同步任务：{0} 项进行中', [syncRunsActiveCount.value])
  if (syncRunsCapsuleFailedCount.value > 0) return t('同步任务：最近有 {0} 次失败，可查看详情', [syncRunsCapsuleFailedCount.value])
  return t('同步任务：数据同步批次与执行进度')
})

async function refreshSyncRuns() {
  const projectId = Number(currentProjectId.value || 0)
  if (!projectId) {
    syncRunsSummary.value = { items: [], active_count: 0, failed_count: 0 }
    return
  }
  syncRunsLoading.value = true
  try {
    const data = await api.dataSyncRuns.list(projectId, { limit: 6 })
    // 切项目竞态守卫：旧项目的在途响应回来时，当前项目已经不是它了 —— 丢弃，
    // 否则胶囊会显示上一个项目的进行中/失败数（用户 2026-10-12 报的"没更新"）。
    if (Number(currentProjectId.value || 0) !== projectId) return
    syncRunsSummary.value = {
      ...(data || {}),
      items: Array.isArray(data?.items) ? data.items : [],
    }
  } catch {
    // 提示型入口：取不到就当作"没有任务"，不打错误弹窗（silentError 已在 api 层声明）。
  } finally {
    syncRunsLoading.value = false
  }
}

function scheduleSyncRunsPolling() {
  if (syncRunsTimer) window.clearTimeout(syncRunsTimer)
  const delay = syncRunsActiveCount.value > 0 ? 15000 : 60000
  syncRunsTimer = window.setTimeout(async () => {
    syncRunsTimer = null
    await refreshSyncRuns()
    scheduleSyncRunsPolling()
  }, delay)
}

function openSyncRuns() {
  syncRunsOpen.value = true
  void refreshSyncRuns()
}

/** 同步任务详情 = 数据同步插件里那一次的批次详情（deep link：sync_tab + sync_cap + batch_id）。 */
function openSyncRunDetail(run) {
  syncRunsOpen.value = false
  const pluginKey = remoteDataSyncNavItem.value?.key
  if (!pluginKey) return
  // DAG 执行：深链到数据同步插件的同步开发页并直接打开该运行。
  if (String(run?.kind || '') === 'dag') {
    router.push({
      name: 'project-remote-plugin',
      params: { projectId: currentProjectId.value, pluginKey },
      query: {
        sync_tab: 'flows',
        run_id: String(run?.id ?? ''),
      },
    })
    return
  }
  // ONN 一键同步没有 ReleaseBatch：深链到 ONN 目标页并直接打开该 run 的进度弹框。
  if (String(run?.kind || '') === 'onn') {
    router.push({
      name: 'project-remote-plugin',
      params: { projectId: currentProjectId.value, pluginKey },
      query: {
        sync_tab: 'onn',
        onn_run_id: String(run?.id ?? ''),
      },
    })
    return
  }
  const targetType = String(run?.target_summary?.[0]?.target_type || '').trim()
  router.push({
    name: 'project-remote-plugin',
    params: { projectId: currentProjectId.value, pluginKey },
    query: {
      sync_tab: targetType || 'onn',
      sync_cap: 'batches',
      batch_id: String(run?.id ?? ''),
    },
  })
}

function openSyncModule() {
  syncRunsOpen.value = false
  const pluginKey = remoteDataSyncNavItem.value?.key
  if (!pluginKey) return
  router.push({
    name: 'project-remote-plugin',
    params: { projectId: currentProjectId.value, pluginKey },
    query: { sync_tab: 'home' },
  })
}

/** 定时任务入口的权限门槛：与 AI 面板原实现同口径（超管 或 project.ai_schedule.manage）。 */
const canManageScheduledTasks = computed(() => (
  userStore.isSuperuser
  || authzStore.hasProjectPermission(Number(currentProjectId.value || 0), 'project.ai_schedule.manage')
))

/** 左栏菜单项的极简图标（用户 2026-09-25：每一项都要有图标，
 *  收起左栏后就靠这些图标当导航）。 */
const SHELL_MENU_ICONS = {
  'workbench-ontology': ApartmentOutlined,
  'workbench-data': DatabaseOutlined,
  'workbench-knowledge': ReadOutlined,
  'workbench-analytics': BarChartOutlined,
  'project-workbench': ToolOutlined,
  'project-remote-plugin': CloudSyncOutlined,
  'scheduled-tasks': ClockCircleOutlined,
  'files-library': FolderOutlined,
}
/** 路由型菜单项按 key 找不到时，用路由名兜底，再退到通用图标。 */
function shellMenuIcon(item) {
  return SHELL_MENU_ICONS[item?.key] || SHELL_MENU_ICONS[item?.routeName] || AppstoreOutlined
}

/** 左栏菜单：扁平一项列表，不再分组（用户 2026-09-25）。
 *  技能已移入底部用户名下拉菜单；「问题清单」入口已去掉（本体发布检查已覆盖）；
 *  定时任务也已移出菜单栏（用户 2026-09-25：挪到会话列表头部「新建会话」那一行）。
 *  顺序（用户 2026-10-16 调整）：**本体模型 → 资料库 → 知识资产 → 数据源 → 问数语义 → 数据同步 → 本体查看**。
 *  本体模型提到第一行：它是建模主入口（用户原话"把本体模型挪到左侧菜单栏的第一行"），
 *  资料库 / 知识资产 / 数据源 都服务于它。 */
const shellMenuItems = computed(() => {
  // 复用 WORKBENCH_MODULE_MENU 里那条定义（trailing 徽标、tab、panelKey 都跟着走），不要复制一份
  const ontologyEntry = WORKBENCH_MODULE_MENU.find(item => item.key === 'workbench-ontology')
  const otherModules = WORKBENCH_MODULE_MENU.filter(item => item.key !== 'workbench-ontology')
  const items = [
    ...(ontologyEntry ? [{ ...ontologyEntry, kind: 'workbench' }] : []),
    // 资料库（文件库）排在模块之后（用户 2026-09-25：先看资料，再是知识、数据源、本体…）
    { key: 'files-library', label: t('资料库'), kind: 'panel', panelKey: 'files.library' },
    ...otherModules.map(item => ({ ...item, kind: 'workbench' })),
    // navItems 内部已按「数据同步 → 本体查看」收尾（见 navItems 计算属性）
    ...navItems.value.map(item => ({ ...item, kind: 'route' })),
  ]
  return items
})

/** 展开态菜单右侧的轻量资源统计：只显示数字，不加徽标底色。
 *  取值口径与 railCountsState.js 的键一一对应；本体模型行显示**最新已发布版本**（零额外请求）。 */
function shellMenuCount(item) {
  const pid = currentRailProjectId()
  if (!pid) return ''
  if (item.panelKey === 'ontology.model') {
    // 版本号优先读按项目缓存（切换菜单重挂载时不闪回「未发布」），再退到壳桥发布值。
    return railOntologyVersions[pid] || shellWorkbenchBridge.capabilities.ontologyVersionLabel || ''
  }
  // 用户 2026-09-30 踩过的坑：切项目后统计要等懒加载才刷新，期间 counts 还是**上一个项目的**，
  // 会闪出别的项目的数字。项目对不上就一律不显示（宁缺勿错）。
  if (Number(railCounts.projectId || 0) !== pid) return ''
  const value = railCounts.counts[item.panelKey]
  return Number.isFinite(value) ? String(value) : ''
}

function formatShellMenuCount(value) {
  if (value === null || value === undefined || value === '') return ''
  const text = String(value)
  return text.length > 12 ? `${text.slice(0, 11)}…` : text
}

// 只读当前路由项目的缓存；切项目时不能沿用前一个工作台发布的回退信息。
const shellRollback = computed(() => describeOntologyRollback(
  railOntologyRollbacks[Number(railCountsRoute.params.projectId || 0)],
))

/** 项目级子面板状态跨组件桥（建模计划上下文 / 建模与定时任务动作）。
 *   AI 面板在中栏、工作台在右栏，两者是兄弟组件：这些原本"父子直连"的交互
 *   经此桥转发，避免搬家后功能静默丢失。 */
const shellWorkbenchBridge = reactive({
  modelingPlanContext: {},
  pageContext: null,
  // 工作台发布的能力位（如「管理建模范围」是否可编辑）：左栏菜单按它决定入口显隐，
  // 避免左栏自己再判一套权限（权限事实源在工作台拿到的服务端 payload 里）。
  capabilities: {},
  handlers: {},
  registerWorkbenchHandlers(patch = {}) {
    Object.assign(shellWorkbenchBridge.handlers, patch)
    return () => {
      Object.keys(patch).forEach((key) => {
        if (shellWorkbenchBridge.handlers[key] === patch[key]) {
          delete shellWorkbenchBridge.handlers[key]
        }
      })
    }
  },
  setModelingPlanContext(context) {
    shellWorkbenchBridge.modelingPlanContext = context && typeof context === 'object' ? context : {}
  },
  setPageContext(context) {
    shellWorkbenchBridge.pageContext = context && typeof context === 'object' ? context : null
  },
  setCapabilities(patch) {
    if (patch && typeof patch === 'object') Object.assign(shellWorkbenchBridge.capabilities, patch)
  },
  dispatch(name, ...args) {
    const handler = shellWorkbenchBridge.handlers[name]
    if (typeof handler !== 'function') return
    try {
      handler(...args)
    } catch (error) {
      console.error(`Workbench bridge handler "${name}" failed:`, error)
    }
  },
})
provide('projectShellBridge', shellWorkbenchBridge)

function handleShellModelingAction(action, payload = {}) {
  // 工作台挂着的时候一切照旧：转发给工作台自己的处理器。
  if (typeof shellWorkbenchBridge.handlers.modelingAction === 'function') {
    shellWorkbenchBridge.dispatch('modelingAction', action, payload)
    return
  }
  /**
   * 工作台**没挂载**时（本体模型插件页 / 起始页 / 其它插件页）的兜底（用户六十六次反馈：
   * "在本体模型页面没有打开的情况下，点击 AI 会话框里面的建模画布按钮，打不开建模画布"）。
   *
   * 根因：`dispatch` 找不到处理器时是**静默 return**，而 AI 会话框（`WorkbenchRightPanel`）
   * 在这些页面上照常渲染、动作按钮也照常 `emit` ⇒ 点了完全没有反应、连报错都没有。
   * 这里按"动作 → 工作台深链"跳回去开：画布深链 `?panel=ontology.model&modeling=1`
   * 由工作台自己消费（见 ProjectWorkbench 的 `route.query.modeling`）。
   */
  const projectId = Number(route?.params?.projectId || currentProjectId.value || 0)
  if (!projectId) {
    message.warning(t('缺少项目上下文，无法打开建模画布'))
    return
  }
  const key = String(action || '')
  if (key === 'manual-modeling-canvas') {
    router.push({ path: `/project/${projectId}/workbench`, query: { panel: 'ontology.model', modeling: '1' } })
    return
  }
  router.push({ path: `/project/${projectId}/workbench`, query: { panel: 'ontology.model' } })
  message.info(t('这个动作要在建模工作台里执行，已带你回到工作台'), 3)
}

/** 右栏标签栏「+」面板级创建动作（用户 2026-09-25）。
 *  创建类动作原来堆在资源树顶部，现在统一上提到面板标签栏右侧，树里只留"看/筛/选"。
 *  按**模块 tab**（工作台实际在显示哪个模块）取，而不是按激活面板 key：
 *  深链 `?tab=data` 时面板标签可能还停在本体模型，但右栏显示的确实是数据源。 */
const PANEL_CREATE_ACTIONS = {
  data: [
    ...getWorkbenchPrimaryActions('data').filter(action => action.key === 'upload-file-datasource'),
    CREATE_DATASOURCE_ACTION,
  ],
}
const activePanelModuleTab = computed(() => (
  String(shellWorkbenchBridge.capabilities.activeModuleTab || '')
  || String(getPanelMeta(rightActivePanel.value)?.module || '')
))
const activePanelCreateActions = computed(() => PANEL_CREATE_ACTIONS[activePanelModuleTab.value] || [])
function handlePanelCreateAction(action) {
  shellWorkbenchBridge.dispatch('panelAction', action)
}

/**
 * 数据源项目级动作（用户 2026-09-25）：**项目变更策略 / 管理建模范围** 从"数据源菜单行的 ⋯ 下拉"
 * 挪回**右侧栏数据源资源树的顶部**（与质量评估入口同一行），由壳 provide、资源树 inject 调用。
 * 动作本体仍走壳里的 workbench bridge；能力位也在壳里读，避免两处各判一套权限。
 */
const dataSourceTreeActions = {
  configureChangePolicy: () => shellWorkbenchBridge.dispatch('panelAction', { eventName: 'configure-project-change-policy' }),
  openModelingScope: () => shellWorkbenchBridge.dispatch('openModelingScope'),
  canEditModelingScope: () => Boolean(shellWorkbenchBridge.capabilities.modelingScopeCanEdit),
}
provide('dataSourceTreeActions', dataSourceTreeActions)

function handleShellOpenScheduledTasks() {
  shellWorkbenchBridge.dispatch('openScheduledTasks')
}

function handleShellSaveAsSchedule(payload) {
  shellWorkbenchBridge.dispatch('saveAsSchedule', payload)
}

function ensureConversationShellLoaded() {
  const pid = Number(currentProjectId.value || route.params.projectId || 0)
  if (!pid || !localStorage.getItem('accessToken')) return
  // 会话列表为空时才主动拉一次：工作台挂载后自己也会加载，避免重复请求。
  if ((aiRuntimeStore.workbenchConversationList || []).length) return
  aiRuntimeStore.loadWorkbenchShell({ projectId: pid }).catch(() => {})
}

async function handleShellCreateConversation() {
  aiRuntimeStore.createNewWorkbenchConversation({
    projectId: Number(currentProjectId.value || 0) || undefined,
    projectName: currentProject.value?.name,
    routeName: String(route.name || ''),
    routePath: route.fullPath,
    module: 'ontology_modeling',
  })
}

async function handleShellSwitchConversation(conversationId) {
  if (!conversationId) return
  try {
    await aiRuntimeStore.switchWorkbenchConversation(conversationId)
  } catch (error) {
    console.error('Failed to switch conversation:', error)
    message.error(aiRuntimeStore.error || t('切换会话失败'))
  }
}

async function handleShellBootstrapWorkbench() {
  const pid = Number(currentProjectId.value || 0)
  if (!pid) return
  await aiRuntimeStore.loadWorkbenchShell({ projectId: pid }).catch(() => null)
}

// ---- 三栏拖拽（方案 §10.1：给右栏腾空间靠"折叠左栏 + 压窄中栏"，不设最大化开关）----
const shellResizeState = ref(null)

function startShellResize(kind, event) {
  if (!event || event.button !== 0) return
  shellResizeState.value = {
    kind,
    startX: event.clientX,
    startLeft: shellLayout.value.leftWidth,
    startCenter: shellLayout.value.centerWidth,
    startRight: shellLayout.value.rightWidth,
  }
  // 拖动跨过右侧 iframe 时，iframe 会吞掉 mousemove/mouseup，导致分隔条“粘住”
  // 松开后仍跟着鼠标走。拖拽护罩（模板里的 .shell-resize-shield）覆盖整个视口，
  // 保证事件始终落在主页面；window.blur 兜底浏览器失焦/鼠标移出窗口。
  document.body.classList.add('shell-resizing')
  window.addEventListener('mousemove', onShellResizeMove)
  window.addEventListener('mouseup', stopShellResize)
  window.addEventListener('blur', stopShellResize)
}

function onShellResizeMove(event) {
  const state = shellResizeState.value
  if (!state) return
  const delta = event.clientX - state.startX
  if (state.kind === 'left') {
    layoutStore.setLeftWidth(state.startLeft + delta)
    return
  }
  if (state.kind === 'center') {
    // 中/右栏之间的分隔条＝调"对话区宽度"（用户 2026-09-25）。
    // 关键：右栏可见时必须**同时让出空间**——否则内容宽度一旦达到中栏上限就被夹住，
    // 再拖也看不出变化（用户原话："拖不动"、"要能接着宽一点"）。
    // 于是每拖 1px：内容上限 +1px，右栏 -1px；右栏到最小宽度后就不再继续加内容上限
    // （否则收起右栏时会突然冒出一个被偷偷撑到很大的内容宽度）。
    const startRight = Number(state.startRight) || SHELL_RIGHT_DEFAULT
    const maxGain = shellLayout.value.rightVisible ? Math.max(0, startRight - SHELL_RIGHT_MIN) : Infinity
    const gain = Math.min(delta, maxGain)
    const baseline = Number(state.startCenter) || SHELL_CHAT_CONTENT_DEFAULT
    layoutStore.setCenterWidth(baseline + gain)
    if (shellLayout.value.rightVisible) {
      layoutStore.setRightWidth(Math.max(SHELL_RIGHT_MIN, startRight - gain))
    }
    return
  }
  if (state.kind === 'right') {
    layoutStore.setRightWidth(state.startRight - delta)
  }
}

function stopShellResize() {
  if (shellResizeState.value) layoutStore.persistLayout()
  shellResizeState.value = null
  document.body.classList.remove('shell-resizing')
  window.removeEventListener('mousemove', onShellResizeMove)
  window.removeEventListener('mouseup', stopShellResize)
  window.removeEventListener('blur', stopShellResize)
}

function resetShellLayout() {
  layoutStore.resetLayout()
}


/** 收起态菜单图标下的两个字（用户 2026-09-25）：显式映射为主，兜底取标签前两字。 */
const RAIL_SHORT_LABELS = {
  'files-library': t('资料'),
  'workbench-knowledge': t('知识'),
  'workbench-data': t('数据'),
  'workbench-ontology': t('本体'),
  'workbench-analytics': t('问数'),
  'workbench-datasync': t('同步'),
  'project-data-sync': t('同步'),
  'ontology-manager': t('本体'),
}
function railShortLabel(item = {}) {
  return RAIL_SHORT_LABELS[item.key] || String(item.label || '').slice(0, 2)
}

/**
 * 左栏菜单行的引导锚点（新手引导聚光灯用）。
 *
 * 背景：引导中心原来的锚点（`rail-knowledge` / `header-governance` 等）挂在
 * 已删除的 activity-bar 与项目顶栏上，导致所有高亮节都退化成居中卡片（2026-10 实测）。
 * 现在锚点直接挂在**真实菜单行**上：点击行＝切模块，聚光灯＝这一行。
 *
 * 契约：`guideCatalog.js` 的 `openMenu` / `target` 选择器必须与这里的返回值一致；
 * 增删菜单行或改 key 时同步改这里与 `guideCatalog.js`（见 docs/lessons/linked-changes.md）。
 */
const SHELL_MENU_ANCHORS = {
  'files-library': 'menu-library',
  'workbench-knowledge': 'menu-knowledge',
  'workbench-data': 'menu-data',
  'workbench-ontology': 'menu-ontology',
  'workbench-analytics': 'menu-analytics',
  'project-data-sync': 'menu-sync',
  'project-remote-plugin': 'menu-sync',
  'workbench-datasync': 'menu-sync',
}
function shellMenuAnchor(item = {}) {
  const mapped = SHELL_MENU_ANCHORS[String(item.key || '')]
  if (mapped) return mapped
  // 其它插件菜单项：给一个通用锚点，保证引导不会指向不存在的选择器。
  if (item.pluginName || item.pluginKey) return 'menu-plugin'
  return null
}

function handleNavClick(item) {
  // 用户 2026-09-30：**"不选择项目"时左栏模块菜单不可点** —— 这些模块都依赖当前项目的本体/数据源，
  // 点了只会开出一片空白。这里给一句明确提示，让用户先建项目（或继续在对话里问 AI）。
  if (projectless.value) {
    message.info(t('请先创建或选择一个项目：点左上角项目名可以新建/导入，或直接在对话里让 AI 帮你建。'))
    // 用户 2026-09-30：实测静态 message 在部分时序下不可靠（四个采样点都抓不到），
    // 因此再广播一个事件，由无项目工作台渲染**页面内提示条**（更稳、也更显眼）。
    try {
      window.dispatchEvent(new CustomEvent('datagov:need-project'))
    } catch (error) {
      /* 忽略：极端环境下没有 window 也不影响主流程 */
    }
    return
  }
  selectedKey.value = item.key
  const projectId = projectStore.currentProjectId || route.params.projectId
  // 左栏「资产」组：技能 / 文件 / 定时任务 → 打开右栏对应面板（复用原底部按钮的处理函数）。
  if (item.kind === 'panel') {
    if (item.panelKey === 'skills.project') openSkillsPanel()
    else if (item.panelKey === 'files.library') openFilesPanel()
    else if (item.panelKey === 'task.center') openProjectTaskCenter('scheduled')
    return
  }
  // 左栏"本体"组：每个菜单各自开一个右栏标签（用户 2026-09-25；方案 §10.6 的完整形态）

  if (item.kind === 'workbench') {
    if (item.panelKey) layoutStore.openPanel(item.panelKey)
    // ?open= 写全部已打开标签（含默认标签）：否则回读时会把默认标签当成"未打开"丢掉
    const allPanels = [...shellLayout.value.openPanels]
    const nextQuery = {
      ...route.query,
      view: 'ontology',
      tab: item.tab,
      panel: shellLayout.value.activePanel || item.panelKey,
    }
    if (allPanels.length) nextQuery.open = allPanels.join(',')
    else delete nextQuery.open
    if (route.name === 'project-workbench') router.replace({ query: nextQuery }).catch(() => {})
    else router.push({ name: 'project-workbench', params: { projectId }, query: nextQuery }).catch(() => {})
    return
  }
  if (item.pluginName) {
    router.push({
      name: 'project-remote-plugin',
      params: { projectId, pluginKey: item.key },
    })
    return
  }
  const projectEntryRoute = buildProjectEntryRoute(currentProject.value || projectId)
  const routeMap = {
    'project-workbench': projectEntryRoute,
    'project-remote-plugin': route.params?.pluginKey === 'project-data-sync' ? remoteDataSyncNavItem.value : null
      ? { name: 'project-remote-plugin', params: { projectId, pluginKey: remoteDataSyncNavItem.value.key } }
      : projectEntryRoute,
  }
  router.push(routeMap[item.key] || routeMap['project-workbench'])
}

// ---- computed ----
const currentProject = computed(() => projectStore.currentProject)
const currentProjectId = computed(() => projectStore.currentProjectId)
const projects = computed(() => projectStore.projects)
/** 一个项目都没有的"新用户"：项目下拉改为欢迎卡，不再展示空搜索 + "没有匹配的项目"。 */
const hasProjects = computed(() => (projects.value?.length || 0) > 0)
// 新用户（零项目）左上角不显示"选择项目"这种空指令，改成可直接行动的入口名。
const currentProjectName = computed(() => {
  if (!hasProjects.value) return t('开始使用')
  return currentProject.value?.name || t('选择项目')
})

// 项目级「本体发布检查」徽标：只统计**发布阻断项**（blocking_count），不含建议/提示类待办——
// 用总数会误报：非阻断项长期存在，阻断项一出现数字就暴涨、一处理完又掉回「可发布」，
// 看起来像凭空冒出问题（用户 2026-09-18 反馈）。阻断项为 0 时不显示数字徽标，
// 由「可发布」徽标或纯入口表达状态；建议项在待办中心内逐条可见。
const publishCheckBusy = computed(() => publishCheckActivity.value.projectId === Number(currentProjectId.value)
  && publishCheckActivity.value.active === true)
watch(currentProjectId, (pid, _, onCleanup) => {
  if (!pid) return
  let stopped = false
  let timer
  async function readActivity() {
    await refreshPublishCheckActivity(pid)
    if (!stopped) timer = window.setTimeout(readActivity, 4000)
  }
  void readActivity()
  onCleanup(() => { stopped = true; window.clearTimeout(timer) })
}, { immediate: true })
// 项目级「变更待办」徽标：与工作台变更待办中心同源的待处理变更数
const changeTodoCount = computed(() => Number(changeTodoSummary.value.count || 0))
// 项目级「数据质量中心」徽标：未处理质量问题数（独立于本体模型，未建模项目也能显示）
const qualityFindingCount = computed(() => Number(qualityFindingBadgeCount.value || 0))
watch(currentProjectId, pid => {
  if (pid) {
    void refreshQualityFindingBadge(pid)
    void loadChangeTodoBadge(pid)
  }
}, { immediate: true })

/**
 * 用户 2026-10-19：项目 store 往往先于路由 path 变化 —— 这里提前预取左栏统计，
 * 等路由切过去时缓存已就绪（或请求已在飞），数字出现得更早；同一次切换的两路触发会被
 * railCountsState 的并发合并去重，不会重复发请求。
 */
watch(currentProjectId, (pid) => {
  if (!railCountsMounted) return
  const target = Number(pid || 0)
  if (!target) return
  lastRailCountsProjectId = target
  scheduleRailCounts({ immediate: true, projectId: target })
})

/**
 * 切项目（含新建项目后直接进入）必须**立刻**重取同步任务，并重置轮询节奏。
 * 2026-10-12 用户报「切换项目后数据同步菜单的同步任务没更新」：这里原来只在 onMounted 取一次、
 * 之后靠 15s/60s 轮询 —— 切项目后胶囊会继续显示上一个项目的"进行中/最近失败"最长一分钟，
 * 新增项目后更是会显示根本不存在的任务。
 *
 * ⚠️ 必须放在 `const currentProjectId` 声明**之后**：`watch(currentProjectId, …)` 会在 setup
 * 阶段立刻求值这个 ref，写在声明前会直接 `ReferenceError: Cannot access 'currentProjectId'
 * before initialization`（2026-10-12 真机踩过：整个三栏壳挂不上、页面全白）。
 */
watch(currentProjectId, (pid, previous) => {
  if (Number(pid || 0) === Number(previous || 0)) return
  // 先清空，避免新项目的首帧还挂着上一个项目的数字。
  syncRunsSummary.value = { items: [], active_count: 0, failed_count: 0 }
  if (!pid) {
    if (syncRunsTimer) {
      window.clearTimeout(syncRunsTimer)
      syncRunsTimer = null
    }
    return
  }
  void refreshSyncRuns().then(scheduleSyncRunsPolling)
})

async function openProjectGovernanceTodos() {
  const projectId = Number(route.params.projectId || currentProjectId.value)
  if (!projectId) return
  if (route.name !== 'project-workbench') {
    try {
      await router.push(buildProjectEntryRoute(projectId))
    } catch {
      message.error(t('无法打开发布检查，请重试'))
      return
    }
    if (route.name !== 'project-workbench' || Number(route.params.projectId) !== projectId) {
      message.error(t('无法打开发布检查，请重试'))
      return
    }
  }
  requestManualCheckOnOpen(projectId)
}

async function openProjectChangeTodos() {
  const projectId = Number(route.params.projectId || currentProjectId.value)
  if (!projectId) return
  if (route.name !== 'project-workbench') {
    try {
      await router.push(buildProjectEntryRoute(projectId))
    } catch {
      message.error(t('无法打开变更待办，请重试'))
      return
    }
    if (route.name !== 'project-workbench' || Number(route.params.projectId) !== projectId) return
  }
  layoutStore.openPanel('ontology.data')
  requestChangeTodosOnOpen(projectId)
}

function openProjectQualityCenter() {
  const projectId = currentProjectId.value || route.params.projectId
  if (!projectId) return
  const entry = buildProjectEntryRoute(currentProject.value || projectId)
  router.push({
    ...entry,
    params: { ...(entry.params || {}), projectId },
    query: { ...(entry.query || {}), quality_center: '1' },
  })
}

const sortedProjects = computed(() => {
  return [...projects.value].sort((a, b) => {
    if (a.is_favorite && !b.is_favorite) return -1
    if (!a.is_favorite && b.is_favorite) return 1
    return 0
  })
})

/** 项目切换下拉里的搜索关键词（用户 2026-09-25：项目多了要能搜）。 */
const projectMenuSearch = ref('')
const filteredProjects = computed(() => {
  const keyword = String(projectMenuSearch.value || '').trim().toLowerCase()
  if (!keyword) return sortedProjects.value
  return sortedProjects.value.filter((project) => [
    project?.name,
    project?.code,
    project?.project_code,
    project?.id,
    project?.description,
  ].some((value) => String(value ?? '').toLowerCase().includes(keyword)))
})

/**
 * 用户 2026-10-20：迁移包导入后的「映射规则编译 + Dry Run」在后台跑，
 * 项目列表对应行显示转圈（`projects.config.post_import_compile` → `background_task`）。
 * 这里在有后台任务时低频刷新项目列表，转圈消失即代表后台完成，不再单独造一套任务中心。
 */
const projectsWithBackgroundTask = computed(() => {
  return (projects.value || [])
    .filter((project) => project?.background_task?.status === 'running')
    .map((project) => Number(project.id))
})
let backgroundTaskRefreshTimer = null
watch(
  projectsWithBackgroundTask,
  (ids) => {
    if (backgroundTaskRefreshTimer) {
      clearTimeout(backgroundTaskRefreshTimer)
      backgroundTaskRefreshTimer = null
    }
    if (!ids.length) return
    backgroundTaskRefreshTimer = setTimeout(async () => {
      backgroundTaskRefreshTimer = null
      if (!projectsWithBackgroundTask.value.length) return
      try {
        await projectStore.fetchProjects()
      } catch {
        // 刷新失败下一轮再试；后台任务本身不受影响。
      }
    }, 8000)
  },
  { immediate: true },
)
onUnmounted(() => {
  if (backgroundTaskRefreshTimer) {
    clearTimeout(backgroundTaskRefreshTimer)
    backgroundTaskRefreshTimer = null
  }
})

async function handleToggleFavorite(project) {
  const newState = !project.is_favorite
  project.is_favorite = newState
  try {
    await projectStore.toggleFavorite(project.id, newState)
  } catch {
    project.is_favorite = !newState
    message.error(t('操作失败，请重试'))
  }
}
const username = computed(() => userStore.userInfo?.name || userStore.userInfo?.username || t('用户'))
const isFullscreenRoute = computed(() => (
  route.name === 'project-workbench'
))
const unreadCount = computed(() => notificationStore.unreadCount)
const headerNotifications = computed(() => {
  const list = notificationFilter.value === 'unread'
    ? notificationStore.notifications.filter(item => !item.is_read)
    : notificationStore.notifications
  return list.slice(0, 6)
})

// ---- menu actions ----
function closeAllMenus() {
  showProjectMenu.value = false
  showUserMenu.value = false
  showNotificationMenu.value = false
}

function toggleProjectMenu() {
  const wasOpen = showProjectMenu.value
  closeAllMenus()
  showProjectMenu.value = !wasOpen
}

function toggleUserMenu() {
  showNotificationMenu.value = false
  showUserMenu.value = !showUserMenu.value
}

function toggleNotificationMenu() {
  showUserMenu.value = false
  showNotificationMenu.value = !showNotificationMenu.value
  if (showNotificationMenu.value) {
    void Promise.allSettled([notificationStore.fetchNotifications(), notificationStore.fetchUnreadCount()])
  }
}

async function handleProjectSelect(projectId) {
  closeAllMenus()
  if (projectId) {
    const selectedProject = projects.value.find(project => Number(project.id) === Number(projectId))
    // 用户 2026-10-16：切到**另一个项目**要复位当前会话（中栏不能留上一个项目的会话内容）。
    if (Number(route.params.projectId) !== Number(projectId)) aiRuntimeStore.resetConversationScope()
    projectStore.beginProjectSwitch(projectId)
    try {
      if (selectedProject) {
        await router.push(buildProjectEntryRoute(selectedProject))
      } else {
        await router.push(buildProjectEntryRoute(projectId))
      }
      if (route.name !== 'project-workbench' || Number(route.params.projectId) !== Number(projectId)) {
        projectStore.cancelProjectSwitch(projectId)
      }
    } catch (error) {
      projectStore.cancelProjectSwitch(projectId)
      throw error
    }
  } else {
    await router.push('/platform/projects')
    projectStore.clearCurrentProject()
  }
}

// 用户 2026-09-30：改为在**项目右栏开标签**（原为整页跳转，会离开项目外壳）。
function goToAccountCenter() { openPlatformPanel('user.account') }
/**
 * 用户 2026-09-30：**平台管理层下沉** —— 原来 /platform/* 的整页/分区，现在统一在项目右栏开标签。
 * 这些条目都注册在 panelRegistry.js（platform.* 系列），点开即 `openPanel` + 展开右栏，不跳离项目详情页。
 */
/**
 * 用户 2026-09-30：**「项目管理」页下沉到项目切换下拉** —— 新增项目与导入本体迁移包这两个动作
 * 原来在平台层 ProjectList 页的顶部按钮里，现在直接放进左栏顶部的项目切换菜单底部。
 */
const packageImportOpen = ref(false)

/**
 * 用户 2026-10-19：**项目导出入口从「本体模型面板右上角」移到项目列表每行**。
 * 这样"导入本体迁移包"（下拉底部动作）与"导出本体迁移包"（每行）在同一处，符合用户的
 * "导入和导出放在一起"口径；本体模型面板只保留数据操作（预览等），不再挂导出。
 */
const exportingProjectId = ref(0)
const packageExportOpen = ref(false)
const packageExportTarget = ref({ projectId: 0, ontologyId: 0, namespace: '' })
const packageExportPreparing = ref(false)

/** 项目级导出菜单项（与原画布导出下拉同口径，复用其 i18n 文案 key）。 */
const PROJECT_EXPORT_ITEMS = [
  { key: 'zip', label: '完整导出包（ZIP）· 清单 + 表格 + 快照 + 使用说明' },
  { key: 'json', label: '本体清单（JSON）· 单文件，内置字段说明' },
  { key: 'xlsx', label: 'Excel 表格（XLSX）· 多 Sheet 便于阅读' },
  { key: 'migration-package', label: '导出本体迁移包（.dgpkg）', hint: '内外网搬运：本体 + 字段映射 + 数据映射 + 数据源配置与文件' },
  { key: 'industry-template', label: '导出为本体行业模板', hint: '发布到资产中心 · 模型库，新建项目时可选该模板' },
]

/** 导出需要 ontology.view；超管走 hasProjectPermission 的超级用户旁路。 */
function canExportProject(project) {
  const pid = Number(project?.id || 0)
  if (!pid) return false
  return authzStore.hasProjectPermission(pid, 'ontology.view')
}

const EXPORT_SUCCESS_TEXT = {
  zip: '本体导出包已下载',
  json: '本体清单已下载',
  xlsx: '本体表格已下载',
}

/** 项目列表每行的导出菜单：下载类直接导出；迁移包走口令弹框；行业模板需要工作台上下文，跳过去自动打开。 */
async function handleProjectExport(project, key) {
  const projectId = Number(project?.id || 0)
  if (!projectId || exportingProjectId.value) return
  if (key === 'migration-package') {
    // 先让用户看到导出弹框和准备状态，再异步解析项目最新本体。
    // 旧逻辑只在项目行显示转圈，接口稍慢或失败时看起来像点击无响应。
    showProjectMenu.value = false
    packageExportTarget.value = { projectId, ontologyId: 0, namespace: '' }
    packageExportPreparing.value = true
    packageExportOpen.value = true
    exportingProjectId.value = projectId
    try {
      const ontology = await resolveLatestProjectOntology(projectId)
      if (!ontology?.id) {
        message.warning(t('该项目还没有本体模型，无法导出'))
        return
      }
      packageExportTarget.value = {
        projectId,
        ontologyId: ontology.id,
        namespace: ontology.namespace || '',
      }
      packageExportOpen.value = true
    } catch (error) {
      message.error(error?.message || t('本体导出失败'))
    } finally {
      packageExportPreparing.value = false
      exportingProjectId.value = 0
    }
    return
  }
  if (key === 'industry-template') {
    // 发布行业模板需要工作台的"对象/关系清单 + 发布链路"上下文：带着标记进该项目工作台，
    // 由 ProjectWorkbench 在本体加载完成后打开「导出为本体行业模板」弹框。
    showProjectMenu.value = false
    const query = { view: 'ontology', export_industry_template: '1' }
    if (route.name === 'project-workbench' && Number(route.params.projectId) === projectId) {
      router.replace({ query: { ...route.query, ...query } })
    } else {
      router.push({ name: 'project-workbench', params: { projectId }, query })
    }
    return
  }
  exportingProjectId.value = projectId
  try {
    await downloadProjectOntologyExport(projectId, key)
    message.success(t(EXPORT_SUCCESS_TEXT[key] || '本体已导出'))
  } catch (error) {
    if (error?.message === 'NO_ONTOLOGY') message.warning(t('该项目还没有本体模型，无法导出'))
    else message.error(error?.message || t('本体导出失败'))
  } finally {
    exportingProjectId.value = 0
  }
}

/** 用户 2026-09-30：不选择项目进工作台（无项目也能跟 AI 对话；项目相关动作置灰）。 */
function openProjectlessWorkbench() {
  showProjectMenu.value = false
  // 用户 2026-10-16：换项目范围必须**复位当前会话**，否则中栏还留着上一个项目的会话内容。
  aiRuntimeStore.resetConversationScope()
  // 用户 2026-10-19：`query: {}` 显式清空继承的查询串 —— named push 默认会**保留当前 query**，
  // 切到无项目后 URL 会挂着上一个项目的 ?conversation_id=...（刷新会把无项目页再次当项目会话恢复）。
  router.push({ name: 'project-start', query: {} })
}
function openCreateProjectFromMenu() {
  // 用户 2026-09-30：**改用共享的 ProjectCreateModal** —— 它挂载时自己会加载行业模板，
  // 所以这里不再需要（也不会漂移）任何"加载模板/重置步骤"的逻辑；只负责打开弹框。
  showProjectMenu.value = false
  showCreateModal.value = true
}
/** 共享弹框创建成功后的处理：与合并前的行为一致 —— 直接进入新项目。 */
async function handleProjectCreatedFromLayout(savedProject) {
  if (!savedProject) return
  await router.push(buildProjectEntryRoute(savedProject))
}
function openPackageImportFromMenu() {
  showProjectMenu.value = false
  packageImportOpen.value = true
}
/**
 * 用户 2026-09-30：左上角**项目下拉**里加「项目管理」入口 ——
 * 关掉下拉后打开平台层「项目管理」面板（权限/成员、编辑、归档；与用户菜单里那一项同一个面板）。
 */
function openProjectManagementFromMenu() {
  showProjectMenu.value = false
  openPlatformPanel('platform.projects')
}
async function handlePackageImported(result) {
  // 用户 2026-10-19：导入成功即已新建项目 —— 弹框自动关闭后直接进新项目（与"新建项目"一致），
  // warnings / 待补填凭据由弹框里的通知带出，不再要求用户先看完"导入完成"页。
  await projectStore.fetchProjects()
  const projectId = Number(result?.project_id || 0)
  if (!projectId) return
  if (Number(route.params.projectId || 0) === projectId) {
    const url = new URL(window.location.href)
    url.searchParams.set('view', 'ontology')
    if (result?.ontology_id && !result?.preserve_active_ontology) url.searchParams.set('imported_ontology_id', String(result.ontology_id))
    if (result?.preserve_active_ontology) url.searchParams.delete('imported_ontology_id')
    window.location.assign(url.toString())
    return
  }
  await router.push(buildProjectEntryRoute(projectId))
}

async function handleOntologyPackageExported() {
  await Promise.allSettled([
    notificationStore.fetchNotifications(),
    notificationStore.fetchUnreadCount(),
    notificationStore.fetchStatistics(),
  ])
}

/**
 * 用户 2026-09-30：用户菜单**按 4 组整理**（项数不变，只是加组标题与分隔线，16 项不再平铺）。
 *   AI 能力：技能（模板里显式项）+ TOOL 列表 / 资产中心 / 监测中心
 *   项目    ：项目管理（权限/成员、编辑、归档；新建与导入在左上角项目下拉里）
 *   系统设置：组织与权限 / 审计管理 / 插件管理 / 参数配置 / 集成密钥 / 产品授权
 *   我的    ：文件与回收站 / 个人账户中心 / 帮助中心 / 语言 / 退出登录（模板里为显式项）
 */
const aiMenuEntries = computed(() => {
  const entries = [
    // 与「技能」同组：两者在 SystemAIGovernancePanel 里本就是兄弟分区（Skill 包 / Tool 包）。
    // 用户 2026-10-19：资产中心对普通用户只开放**只读浏览**（行业素材 / 模型库的读取接口只要求登录），保留可见。
    { key: 'platform.assets', label: t('资产中心'), icon: AppstoreOutlined },
    // 用户 2026-10-19：**监测中心是管理员专属** —— 后端 `ai_monitoring.py` 文件头写明
    // "Administrator-only AI monitoring center API"，7 个接口全部要求 `system.user.manage`；
    // 普通用户点开只会 403/空白，因此入口按权限收敛（超管走 hasSystemPermission 的 isSuperuser 旁路）。
    { key: 'platform.monitoring', label: t('监测中心'), icon: BarChartOutlined, permission: 'system.user.manage' },
  ]
  return entries.filter((entry) => !entry.permission || authzStore.hasSystemPermission(entry.permission))
})
const projectMenuEntries = [
  { key: 'platform.projects', label: t('项目管理'), icon: FolderOutlined },
]
/**
 * 用户菜单「系统设置」组。
 * 用户 2026-09-30（三员/等保）：**入口按权限收敛** —— 尤其是「审计管理」需要 `audit.view`，
 * 没有该权限的账号不应在菜单里看到审计入口（等保要求审计独立；这是"入口不可见"，
 * 后端鉴权层还有第二道：开启三员分立后必须持有「审计管理员」角色，否则 403）。
 * 说明：超管走 `hasSystemPermission` 旁的 isSuperuser 旁路，仍然能看到全部入口。
 */
const systemMenuEntries = computed(() => {
  const entries = [
    // 安全与合规（三员管理 / 等保）—— 都是可开关项，默认关闭。
    { key: 'security.policy', label: t('安全与合规'), icon: SafetyCertificateOutlined, permission: 'security.policy.manage' },
    { key: 'platform.audit', label: t('审计管理'), icon: FileDoneOutlined, permission: 'audit.view' },
    { key: 'platform.logs', label: t('日志管理'), icon: FileTextOutlined, permission: 'system.setting.manage' },
    { key: 'platform.plugins', label: t('插件管理'), icon: CloudSyncOutlined, permission: 'system.setting.manage' },
    { key: 'platform.params', label: t('参数配置'), icon: SyncOutlined, permission: 'system.setting.manage' },
    { key: 'platform.integration', label: t('集成密钥'), icon: DatabaseOutlined, permission: 'system.setting.manage' },
    { key: 'platform.license', label: t('产品授权'), icon: SafetyCertificateOutlined, permission: 'system.setting.manage' },
  ]
  return entries.filter((entry) => !entry.permission || authzStore.hasSystemPermission(entry.permission))
})

/**
 * 用户 2026-09-30：新增「用户与组织」组。
 * 「邀请用户」原来放在「系统设置」里并不合适 —— 它管的是"人"，不是平台设置；
 * 与「组织与权限」同组语义最贴（都是人员 / 组织相关），因此把它们一起挪到这个新组。
 */
const memberMenuEntries = computed(() => {
  const entries = [
    { key: 'platform.invite', label: t('邀请用户'), icon: UserAddOutlined, permission: 'system.user.manage' },
    // 用户 2026-10-10：入口放开到「查看用户列表」—— 安全管理员要能看到谁被锁了、并解锁（三员闭环），
    // 但增删改仍是 system.user.manage（面板里的写按钮各有自己的权限判定）。
    // 用 permissions 数组表达"任一命中即可"，兼容"只有 manage、没有 view"的既有自定义角色。
    { key: 'platform.org', label: t('组织与权限'), icon: ApartmentOutlined, permissions: ['system.user.view', 'system.user.manage'] },
  ]
  return entries.filter((entry) => {
    const codes = entry.permissions || (entry.permission ? [entry.permission] : [])
    if (!codes.length) return true
    return codes.some(code => authzStore.hasSystemPermission(code))
  })
})
function openPlatformPanel(key) {
  const target = String(key || '')
  if (!target) return
  closeAllMenus()
  layoutStore.openPanel(target)
  // 同上：路由型面板（数据同步 / 本体查看）占着右栏时，必须走 afterPanelMutation 才能切回工作台。
  afterPanelMutation()
  // 右栏若被收起，先把右栏拉出来，否则用户点了菜单什么也看不到。
  if (!shellLayout.value?.rightVisible) layoutStore.toggleRight()
}
function goToMyFiles() { openPlatformPanel('user.files') }
// 用户 2026-09-30：帮助中心改为在**项目右栏开标签**（原为整页跳转，会离开项目外壳）。
const helpDocRequest = ref(null)
function openGettingStartedDoc(path) {
  helpDocRequest.value = { path }
  openPlatformPanel('user.help')
}
provide('openGettingStartedDoc', openGettingStartedDoc)
function goToSupportCenter() { openPlatformPanel('user.help') }
const notificationFocusId = ref(undefined)
function goToNotifications() {
  notificationFocusId.value = ''
  openPlatformPanel('user.notifications')
}

/** 用户名下拉里的「技能」：打开本项目 Skill 面板（与左栏其它面板同一入口）。 */
function handleUserMenuSkills() {
  closeAllMenus()
  openSkillsPanel()
}

// ---- 帮助中心下拉 + 新手引导 ----
const showHelpMenu = ref(false)
const onboardingRef = ref(null)
function toggleHelpMenu() {
  closeAllMenus()
  showHelpMenu.value = !showHelpMenu.value
}
function closeHelpMenu() { showHelpMenu.value = false }
function openOnboardingGuide() {
  closeAllMenus()
  onboardingRef.value?.open()
}
/** 用户菜单里的「新手引导」：先关菜单再重开引导（忽略"已完成/已跳过"状态）。
 *  背景（2026-11）：原「帮助中心 → 打开引导」入口随帮助中心改为右栏标签后消失，
 *  引导完成后那句「随时可在帮助中心重新打开」指向了不存在的动作——现在入口就在用户菜单里。 */
function openOnboardingGuideFromUserMenu() {
  showUserMenu.value = false
  openOnboardingGuide()
}
function handleHelpMenuClick({ key }) {
  closeHelpMenu()
  if (key === 'support') goToSupportCenter()
  else if (key === 'guide') openOnboardingGuide()
}

// 引导完成后的提示条（localStorage 标记，跨组件共享同一份状态）
const TIP_SEEN_KEY = 'datagov_onboarding_tip_seen'
const showGuideCompletionTip = ref(false)
function handleGuideCompleted() {
  try {
    if (localStorage.getItem(TIP_SEEN_KEY) === '1') return
  } catch { /* noop */ }
  showGuideCompletionTip.value = true
}
function dismissGuideCompletionTip() {
  showGuideCompletionTip.value = false
  try { localStorage.setItem(TIP_SEEN_KEY, '1') } catch { /* noop */ }
}

/** 打开任务中心（用户 2026-09-25：不再开浮层弹框，统一作为右栏标签）。
 *  面板内部保留「运行记录」与「定时任务」两个视图，工作台里的入口也走这里，
 *  避免"菜单进标签、工作台进弹框"两套入口。 */
function openProjectTaskCenter(tab = 'runs') {
  closeAllMenus()
  taskPanelInitialTab.value = tab === 'scheduled' ? 'scheduled' : 'runs'
  layoutStore.openPanel('task.center')
  afterPanelMutation()
  // 标签已经开着时，prop 不变不会触发 watch，这里直接驱动面板切视图
  nextTick(() => shellTaskCenterRef.value?.setTab?.(taskPanelInitialTab.value))
}

provide('openProjectTaskCenter', openProjectTaskCenter)
// 数据源树顶部的「质量评估」入口（用户 2026-09-25：从左栏底部强调区挪过去）
provide('openProjectQualityCenter', () => openQualityPanel())

/** 会话列表头部那一行的「定时任务」入口（用户 2026-09-25：从菜单栏挪下来）：
 *  与菜单项走同一条打开路径，同时把左栏选中态切到定时任务。 */
function openScheduledTasksFromRail() {
  selectedKey.value = 'scheduled-tasks'
  openProjectTaskCenter('scheduled')
}


// 用户 2026-09-30：原 `goBackToPlatform()`（跳平台层项目列表）已随「返回」按钮一并删除 ——
// 平台管理层下沉后该路由不存在，跳转只会被重定向回当前项目。

// 顶栏「后台任务」打开任务详情：确保落在工作台路由（进度弹框只在工作台存在）
function navigateToWorkbenchForPipeline() {
  const projectId = currentProjectId.value || route.params.projectId
  if (!projectId) return
  if (route.name !== 'project-workbench') {
    router.push({ name: 'project-workbench', params: { projectId } })
  }
}

async function handleLogout() {
  closeAllMenus()
  await userStore.logout()
  router.push({ name: 'login' })
}

function markAllNotificationsRead() { notificationStore.markAllAsRead() }

async function openNotificationFromHeader(item) {
  if (item.related_type === 'ontology_package' && item.context_data?.attachment?.filename) {
    if (downloadingPackage.value) return
    downloadingPackage.value = item.id
    try {
      await downloadProtectedFile({
        download_url: `/api/v1/notifications/${encodeURIComponent(item.id)}/download`,
        file_name: item.context_data.attachment.filename,
      })
      await notificationStore.fetchNotifications()
    } catch (err) {
      message.error(err?.message || t('附件下载失败'))
    } finally {
      downloadingPackage.value = null
    }
    return
  }
  if (!item.is_read) await notificationStore.markAsRead(item.id)
  notificationFocusId.value = String(item.id)
  openPlatformPanel('user.notifications')
}

function taskModuleLabel(mod) {
  const map = {
    ontology: '本体建模',
    sync: t('数据同步'),
    'data-application': t('数据同步'),
    quality: t('质量评估'),
    export: t('数据导出'),
    import: t('数据导入'),
    knowledge: t('知识提取')
  }
  return map[mod] || mod || t('治理任务')
}

function taskStatusLabel(status) {
  const map = { queued: t('排队中'), running: t('运行中'), completed: t('已完成'), succeeded: t('已完成'), failed: t('失败'), cancelled: t('已取消') }
  return map[status] || status
}

function formatTaskTime(dateStr) {
  if (!dateStr) return ''
  const timestamp = parseAppTimestamp(dateStr, NaN)
  if (!Number.isFinite(timestamp)) return ''
  const diffMs = Date.now() - timestamp
  if (diffMs < 60000) return t('刚刚')
  if (diffMs < 3600000) return t('{0} 分钟前', [Math.floor(diffMs / 60000)])
  if (diffMs < 86400000) return t('{0} 小时前', [Math.floor(diffMs / 3600000)])
  return formatAppDate(dateStr)
}

function formatProjectUpdatedAt(project = {}) {
  const value = project.updated_at || project.updatedAt || project.last_updated_at || project.lastUpdatedAt || project.created_at || project.createdAt
  if (!value) return t('暂无记录')
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return String(value)
  const diffMs = Date.now() - timestamp
  if (diffMs >= 0 && diffMs < 60000) return t('刚刚')
  if (diffMs >= 0 && diffMs < 3600000) return t('{0} 分钟前', [Math.floor(diffMs / 60000)])
  if (diffMs >= 0 && diffMs < 86400000) return t('{0} 小时前', [Math.floor(diffMs / 3600000)])
  return formatAppDateTime(value, {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

// ---- create project ----
function openCreateModal() {
  closeAllMenus()
  if (!projectTemplates.value.length && !projectTemplatesLoading.value) {
    void loadProjectTemplates()
  }
  createStep.value = 'template'
  selectedTemplate.value = null
  projectForm.name = ''
  projectForm.description = ''
  showCreateModal.value = true
}

function goToFormStep() {
  if (!selectedTemplate.value) {
    selectedTemplate.value = projectTemplates.value[0] || blankProjectTemplate
  }
  createStep.value = 'form'
}

function createBlankProject() {
  selectedTemplate.value = blankProjectTemplate
  createStep.value = 'form'
}

async function loadProjectTemplates() {
  projectTemplatesLoading.value = true
  try {
    const res = await api.modelLibrary.listIndustries()
    const industries = Array.isArray(res) ? res : []
    projectTemplates.value = industries.map((item, index) => ({
      id: `industry_${item.id}`, industryId: item.id, name: item.name,
      summary: item.description || t('作为行业参考参与建模，不直接生成正式本体'),
      tags: [t('行业参考'), t('模型库素材')],
      bgColor: getIndustryTemplateColor(index),
      namePlaceholder: t('{0}数据治理', [item.name]),
      formDescription: item.description || t('{0} 行业模型库将作为参考素材参与建模。', [item.name]),
      data: item.id,
      svgPath: getIndustryTemplateIcon(index),
    }))
  } catch {
    projectTemplates.value = []
    message.error(t('获取行业模板失败'))
  } finally { projectTemplatesLoading.value = false }
}

async function handleCreateProject() {
  if (!projectForm.name.trim()) { message.warning(t('请输入项目名称')); return }
  creating.value = true
  try {
    const payload = {
      name: projectForm.name.trim(),
      description: projectForm.description.trim(),
      work_dir: `./projects/${projectForm.name.trim().replace(/\s+/g, '_')}`,
      industry_template_id: selectedTemplate.value?.data || null,
    }
    const savedProject = await projectStore.createProject(payload)
    showCreateModal.value = false
    message.success(t('项目创建成功'))
    await router.push(buildProjectEntryRoute(savedProject))
  } catch (err) {
    message.error(err?.message || err?.response?.data?.detail || t('项目创建失败'))
  } finally { creating.value = false }
}

// ---- route sync ----
function syncSelectedKeyFromRoute() {
  const name = route.name
  if (!name) return
  const n = name.toString()
  if (n === 'project-workbench') {
    const view = String(route.query.view || 'ontology')
    const viewKeyMap = {
      overview: 'project-workbench',
      ontology: 'project-workbench',
      rules: 'project-workbench',
      sync: remoteDataSyncNavItem.value?.key || 'project-workbench',
    }
    // 左栏"本体"组菜单用 ?tab= 深链工作台模块（objects/data/knowledge/analyticsSemantics），
    // 命中时保留该菜单项高亮，否则回落到原有 view 映射。
    const tabKeyMap = {
      objects: 'workbench-ontology',
      data: 'workbench-data',
      knowledge: 'workbench-knowledge',
      analyticsSemantics: 'workbench-analytics',
    }
    const tabKey = tabKeyMap[String(route.query.tab || '')]
    if (tabKey) {
      selectedKey.value = tabKey
      return
    }
    selectedKey.value = viewKeyMap[view] || 'project-workbench'
  }
  else if (n.startsWith('project-overview') || n === 'project-home') selectedKey.value = 'project-workbench'
  else if (n.startsWith('project-data-access')) selectedKey.value = 'project-data-access'
  else if (n === 'project-remote-plugin' && route.params?.pluginKey === 'project-data-sync') selectedKey.value = remoteDataSyncNavItem.value?.key || 'project-workbench'
  else if (n === 'project-remote-plugin') selectedKey.value = String(route.params.pluginKey || '')
}

async function ensureProjectWorkspaceRoute() {
  const target = resolveProjectWorkspaceRedirect({
    project: currentProject.value,
    routeProjectId: route.params.projectId,
    routeName: route.name,
  })
  if (target) await router.replace(target)
}

watch(() => [route.name, route.query.view, route.query.tab], syncSelectedKeyFromRoute, { immediate: true })
watch(
  () => [currentProject.value?.id, route.name],
  ensureProjectWorkspaceRoute,
  { immediate: true },
)

watch(() => route.params.projectId, (newId) => {
  if (newId && newId !== String(projectStore.currentProjectId || '')) {
    projectStore.setCurrentProject(Number(newId))
  }
  // 用户 2026-10-19：进入项目即记录「该用户最近打开的项目」——登录落点的服务端事实源
  // （`GET /projects/entry` 读的就是它）。只在项目 id 变化时上报，模块内切换不重复写；
  // 失败静默：记录不上最多回退到项目列表第一项，不能阻塞页面。
  const visitedProjectId = Number(newId || 0)
  if (visitedProjectId) {
    api.projects.visit(visitedProjectId).catch(() => {})
  }
}, { immediate: true })

// 三栏布局：按用户恢复持久化偏好；进入项目时确保左栏会话列表可用。
watch(
  () => userStore.userInfo?.id,
  (userId) => {
    layoutStore.initLayout(userId)
    // initLayout 会用持久化值**整体覆盖** layout，所以面板深链（?panel=/?open=）
    // 必须在这之后再套用一次，否则首屏进入会被持久化值盖掉。
    applyPanelsFromQuery()
    shellLayoutInitialized = true
    // 项目入口/刷新常常只带 `?view=ontology`（没有任何 tab/panel）：此时工作台内容由
    // ProjectWorkbench 的 activeRailTab 决定，而它的初始值是 knowledge；右栏标签却按
    // 持久化 activePanel 显示本体模型 → 「标题与内容错配」（用户 2026-10-20 真机）。
    // 按已恢复的 activePanel 把 ?tab= 补齐，两者就同源了。
    if (route.name === 'project-workbench') syncModuleTabWithPanel()
  },
  { immediate: true },
)
/**
 * 运行中（不刷新）切换模块、但 URL 没带 `panel` / 甚至只改了 `?view=` 的场景：
 * 立即把对应面板打开并写回 `panel/open`，保证「标签标题」和「内容模块」始终同源。
 * 刷新场景由 `applyPanelsFromQuery` 的推导兜底（用户 2026-10-20）。
 */
watch(
  () => [route.name, route.query.tab, route.query.panel],
  ([routeName, tab, panel]) => {
    if (!shellLayoutInitialized || routeName !== 'project-workbench') return
    const panelKey = String(panel || '').trim()
    const mapped = TAB_PANEL_KEYS[String(tab || '').trim()]
    if (!String(tab || '').trim() && !panelKey) {
      // 项目入口/站内跳转把 query 清成只剩 view= 时，按持久化面板补 tab。
      syncModuleTabWithPanel()
      return
    }
    if (!mapped || panelKey === mapped) return
    // 有 panel 时走既有「以面板为准」的同步；这里只补「只有 tab、没有 panel」的缺口。
    if (panelKey) {
      syncModuleTabWithPanel()
      return
    }
    layoutStore.openPanel(mapped)
    syncPanelsToQuery()
  },
  { flush: 'post' },
)
watch(
  currentProjectId,
  (pid) => {
    if (pid) ensureConversationShellLoaded()
  },
  { immediate: true },
)

onUnmounted(() => {
  stopShellResize()
  // 释放项目数据刷新中枢与统计自动刷新监听，避免布局重挂载后重复订阅。
  if (typeof stopProjectDataRefreshBridge === 'function') stopProjectDataRefreshBridge()
  stopProjectDataRefreshBridge = null
  if (typeof stopRailCountsAutoRefresh === 'function') stopRailCountsAutoRefresh()
  stopRailCountsAutoRefresh = null
})

function syncDocumentTitle() {
  document.title = currentProject.value?.name
    ? t('{0} - 数据治理平台', [currentProject.value.name])
    : t('数据治理平台')
}

watch(
  () => currentProject.value?.name,
  syncDocumentTitle,
  { immediate: true },
)

// ---- lifecycle ----
let navRequest = 0
async function reloadPluginNavItems(force = false) {
  const request = ++navRequest
  const manifest = await loadPluginManifest(force === true)
  if (request !== navRequest) return
  pluginNavItems.value = projectPluginMenuItems(manifest)
  pluginNavResolved.value = true
  syncSelectedKeyFromRoute()
}

/**
 * 数据同步插件（iframe）的 AI 交接：
 * AI Runtime / 对话 / 工具编排属于主服务；插件只把同步开发请求和上下文交回主服务，
 * 不在插件内复制第二套 AI。
 */
/** The platform chat shown in place over the module instead of navigating away. */
const embeddedChatUrl = ref('')
function handleEmbeddedChatMessage(event) {
  const payload = event?.data
  if (!payload || payload.type !== 'datagov:chat-embed' || typeof payload.url !== 'string') return
  // Only the host page may open it, and only a platform chat address is accepted.
  if (event.source !== window.parent || !/^\/agents\/chat(\?|$)/.test(payload.url)) return
  embeddedChatUrl.value = payload.url
}
function closeEmbeddedChat() { embeddedChatUrl.value = '' }
function handleDataSyncPluginMessage(event) {
  const payload = event?.data
  if (!payload || payload.type !== 'datagov:open-ai-sync-development') return
  const prompt = String(payload.prompt || '').trim()
  if (!prompt) return
  aiRuntimeStore.prefillWorkbenchInput(prompt, {
    origin: 'data_sync_plugin',
    module: 'data_sync',
    ...(Number(payload.projectId || 0) ? { project_id: Number(payload.projectId) } : {}),
  })
  message.success('已把同步开发请求填入 AI 对话框，请确认后发送')
}

onMounted(async () => {
  if (localStorage.getItem('accessToken') && !appNotificationSocketAttached) {
    notificationStore.connectWebSocket()
    appNotificationSocketAttached = true
  }
  window.addEventListener('message', handleDataSyncPluginMessage)
  window.addEventListener('message', handleEmbeddedChatMessage)
  window.addEventListener(PLUGIN_MANIFEST_INVALIDATED_EVENT, reloadPluginNavItems)
  if (fusionSinglePanel) {
    // The module owns its entries: the legacy plugin directory only adds a slow
    // round-trip (measured 0.8s) and a failure mode, and the sync chip below
    // reads the legacy backend, which this page no longer depends on.
    pluginNavResolved.value = true
    // With one workbench at a time an empty right column looks like a missing
    // module, so the module opens its default workbench instead of a placeholder.
    if (!shellLayout.value.openPanels.length) layoutStore.openPanel(DEFAULT_PANEL_KEY)
  } else {
    await reloadPluginNavItems()
    // 同步任务胶囊：进项目就先探一次，再按是否有进行中批次决定轮询频率。
    void refreshSyncRuns().then(scheduleSyncRunsPolling)
  }
})

onUnmounted(() => {
  window.removeEventListener('message', handleDataSyncPluginMessage)
  window.removeEventListener('message', handleEmbeddedChatMessage)
  ++navRequest
  window.removeEventListener(PLUGIN_MANIFEST_INVALIDATED_EVENT, reloadPluginNavItems)
  if (syncRunsTimer) {
    window.clearTimeout(syncRunsTimer)
    syncRunsTimer = null
  }
  if (appNotificationSocketAttached) {
    notificationStore.disconnectWebSocket(true)
    appNotificationSocketAttached = false
  }
})

// click outside
function onDocumentClick() {
  showUserMenu.value = false
  showNotificationMenu.value = false
  showProjectMenu.value = false
}
onMounted(() => document.addEventListener('click', onDocumentClick))
onUnmounted(() => document.removeEventListener('click', onDocumentClick))
</script>

<template>
  <div class="project-layout">
    <!-- 项目内三栏壳（方案 §10 / D14）：A 左栏 / B 中栏 AI 对话 / C 右栏工作台。
         项目内不再有顶栏；平台管理层（PlatformLayout）保持现状。 -->
    <div class="project-shell">
      <aside
        v-show="!rightMaximized"
        class="shell-left"
        :class="{ collapsed: !showFullRail, 'shell-left--ontoplato': usesOntoPlatoShell }"
        :style="shellLeftStyle"
      >
        <!-- 左栏是 flex 列：顶部项目切换 / 菜单（可滚） / 会话列表（唯一滚动区） / 底部入口。
             底部入口必须留在滚动容器之外，否则其下拉菜单会被 overflow 裁掉。 -->
          <!-- 左栏顶部：项目选择 + 收起左栏（用户 2026-09-30：**去掉「返回」按钮** ——
               平台管理层的项目列表页已随下沉删除，返回无处可回（点了只会被重定向回当前项目），
               去掉后项目切换器获得更多宽度。 -->
          <h1 v-if="usesOntoPlatoShell" class="fusion-rail-title">{{ $t('数据治理') }}</h1>
          <div v-else class="header-left">
          <!-- 左上角优锘 LOGO、返回按钮均已去掉（用户 2026-09-25 / 2026-09-30）：左栏顶部只留项目切换 + 收起左栏 -->

          <!-- 项目选择器 -->
          <div class="project-selector">
            <button
              class="project-btn"
              :class="{ open: showProjectMenu }"
              type="button"
              @click.stop="toggleProjectMenu"
            >
              <!-- 用户 2026-09-30（本轮再次调整）：项目图标改用**文件夹 `FolderOutlined`** ——
                   上一版 `ProjectOutlined` 是"看板/线框"字形，用户反馈"感觉怪怪的"；
                   文件夹是"项目 = 装东西的容器"最直观的表达，且与菜单里的「管理」图标同族但不同形。 -->
              <FolderOutlined class="project-btn-icon" />
              <span class="project-btn-content">
                <span class="project-btn-label">{{ currentProjectName }}</span>
              </span>
              <svg
                class="project-btn-chevron"
                width="12"
                height="12"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              >
                <polyline points="6 9 12 15 18 9" />
              </svg>
            </button>

            <div
              v-if="showProjectMenu"
              class="project-menu"
              :class="{ 'is-welcome': !hasProjects }"
              @click.stop
            >
              <!-- 新用户（一个项目都没有）不展示"搜索 + 没有匹配的项目"这种空壳下拉：
                   改成一屏欢迎卡（图标 + 一句话 + 新建/导入两个动作 + 管理入口），
                   极简、有设计感，且第一眼就知道下一步做什么（用户 2026-10-19）。 -->
              <div
                v-if="!hasProjects"
                class="project-welcome"
              >
                <span
                  class="project-welcome-mark"
                  aria-hidden="true"
                >
                  <FolderAddOutlined />
                </span>
                <strong class="project-welcome-title">{{ $t('从第一个项目开始') }}</strong>
                <p class="project-welcome-copy">
                  {{ $t('一个项目对应一套数据源、本体与映射；已有迁移包也可以直接导入继续。') }}
                </p>
                <div class="project-welcome-actions">
                  <button
                    type="button"
                    class="project-welcome-primary"
                    @click.stop="openCreateProjectFromMenu"
                  >
                    <PlusOutlined />
                    <span>{{ $t('新建项目') }}</span>
                  </button>
                  <button
                    type="button"
                    class="project-welcome-secondary"
                    @click.stop="openPackageImportFromMenu"
                  >
                    <ImportOutlined />
                    <span>{{ $t('导入本体迁移包') }}</span>
                  </button>
                </div>
                <button
                  type="button"
                  class="project-welcome-manage"
                  @click.stop="openProjectManagementFromMenu"
                >
                  <span>{{ $t('项目管理') }}</span>
                  <ArrowRightOutlined />
                </button>
              </div>

              <template v-else>
                <!-- 用户 2026-09-30：**去掉下拉顶部的「项目切换」字眼**（用户要求删除）。
                     下拉本身就是项目列表，标题是冗余的；去掉后搜索框直接贴合菜单顶部（仍有菜单 8px 内边距）。 -->
                <!-- 项目搜索（用户 2026-09-25）：项目多起来后按名称/编号/标识筛选 -->
                <div class="project-menu-search">
                  <svg
                    width="13"
                    height="13"
                    viewBox="0 0 16 16"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.6"
                    aria-hidden="true"
                  >
                    <circle cx="7" cy="7" r="4.2" />
                    <path d="M10.2 10.2L14 14" stroke-linecap="round" />
                  </svg>
                  <input
                    v-model="projectMenuSearch"
                    type="search"
                    :placeholder="$t('搜索项目')"
                    :aria-label="$t('搜索项目')"
                    @keydown.esc="projectMenuSearch = ''"
                  >
                </div>
                <div
                  v-for="project in filteredProjects"
                  :key="project.id"
                  class="menu-item"
                  :class="{ active: currentProjectId === project.id }"
                  @click="handleProjectSelect(project.id)"
                >
                  <span
                    class="menu-star"
                    :class="{ starred: project.is_favorite }"
                    @click.stop="handleToggleFavorite(project)"
                  >★</span>
                  <span class="menu-project-main">
                    <span class="menu-project-name">{{ project.name }}</span>
                    <span class="menu-project-meta">{{ $t('最近更新 \u007b0\u007d', [formatProjectUpdatedAt(project)]) }}</span>
                  </span>
                  <!-- 用户 2026-10-20：迁移包导入后的后台编译进行中 → 项目行右侧转圈（替代单独的任务中心） -->
                  <a-tooltip
                    v-if="project.background_task?.status === 'running'"
                    :title="project.background_task?.label || $t('映射规则编译中')"
                  >
                    <span class="menu-project-task-spin" :aria-label="$t('后台任务进行中')">
                      <LoadingOutlined />
                    </span>
                  </a-tooltip>
                  <!-- 用户 2026-10-19：**项目导出入口放在每一行后面**（原「本体模型」面板右上角的导出已移除）。
                       导入本体迁移包在下方动作行，两者同处项目列表；菜单项与原画布导出口径一致。 -->
                  <a-dropdown
                    v-if="canExportProject(project)"
                    :trigger="['click']"
                    placement="bottomRight"
                    overlay-class-name="project-export-menu"
                  >
                    <button
                      type="button"
                      class="menu-project-export"
                      :class="{ 'is-exporting': exportingProjectId === project.id }"
                      :title="$t('导出')"
                      :aria-label="$t('导出')"
                      @click.stop
                    >
                      <LoadingOutlined v-if="exportingProjectId === project.id" />
                      <DownloadOutlined v-else />
                    </button>
                    <template #overlay>
                      <a-menu @click="({ key }) => handleProjectExport(project, key)">
                        <a-menu-item-group :title="$t('导出本体模型定义')">
                          <a-menu-item
                            v-for="item in PROJECT_EXPORT_ITEMS.slice(0, 3)"
                            :key="item.key"
                          >
                            <span>{{ $t(item.label) }}</span>
                          </a-menu-item>
                        </a-menu-item-group>
                        <a-menu-divider />
                        <a-menu-item-group :title="$t('迁移与备份')">
                          <a-menu-item key="migration-package">
                            <div class="menu-export-option">
                              <span class="menu-export-option-title">{{ $t('导出本体迁移包（.dgpkg）') }}</span>
                              <span class="menu-export-option-hint">{{ $t('内外网搬运：本体 + 字段映射 + 数据映射 + 数据源配置与文件') }}</span>
                            </div>
                          </a-menu-item>
                        </a-menu-item-group>
                        <a-menu-divider />
                        <a-menu-item-group :title="$t('沉淀与复用')">
                          <a-menu-item key="industry-template">
                            <div class="menu-export-option">
                              <span class="menu-export-option-title">{{ $t('导出为本体行业模板') }}</span>
                              <span class="menu-export-option-hint">{{ $t('发布到资产中心 · 模型库，新建项目时可选该模板') }}</span>
                            </div>
                          </a-menu-item>
                        </a-menu-item-group>
                      </a-menu>
                    </template>
                  </a-dropdown>
                </div>
                <div
                  v-if="!filteredProjects.length"
                  class="project-menu-empty"
                >
                  <span
                    class="project-menu-empty-icon"
                    aria-hidden="true"
                  >
                    <SearchOutlined />
                  </span>
                  <strong>{{ $t('没有找到匹配的项目') }}</strong>
                  <button
                    type="button"
                    class="project-menu-empty-clear"
                    @click.stop="projectMenuSearch = ''"
                  >
                    {{ $t('清除搜索') }}
                  </button>
                </div>
                <!-- 用户 2026-09-30：原平台层「项目管理」页的动作**下沉到这里**。
                     同日第三改（用户）：①「不选择项目」**不再是行内大按钮**，改为动作行**上方一行不起眼的入口**；
                     ②「新建」**去掉底色强调**，只让图标稍微突出。 -->
                <button
                  type="button"
                  class="project-menu-skip"
                  :title="$t('不选择项目：先跟 AI 聊聊，项目相关动作会置灰')"
                  :aria-label="$t('不选择项目')"
                  @click.stop="openProjectlessWorkbench"
                >
                  <EyeOutlined />
                  <span>{{ $t('不选择项目') }}</span>
                </button>
                <div class="project-menu-actions">
                  <button
                    type="button"
                    class="menu-action-item menu-action-item--primary"
                    :title="$t('新建项目')"
                    :aria-label="$t('新建项目')"
                    @click.stop="openCreateProjectFromMenu"
                  >
                    <PlusOutlined />
                    <span>{{ $t('新建') }}</span>
                  </button>
                  <button
                    type="button"
                    class="menu-action-item"
                    :title="$t('导入本体迁移包')"
                    :aria-label="$t('导入本体迁移包')"
                    @click.stop="openPackageImportFromMenu"
                  >
                    <ImportOutlined />
                    <span>{{ $t('导入') }}</span>
                  </button>
                  <!-- 用户 2026-09-30：**项目管理入口**（用户要求）—— 从这里进"管理所有项目"（权限/成员、编辑、归档）。 -->
                  <button
                    type="button"
                    class="menu-action-item"
                    :title="$t('项目管理：权限/成员、编辑、归档')"
                    :aria-label="$t('项目管理')"
                    @click.stop="openProjectManagementFromMenu"
                  >
                    <FolderOutlined />
                    <span>{{ $t('管理') }}</span>
                  </button>
                </div>
              </template>
            </div>
          </div>

          <!-- 后台任务（ProjectPipelineTasksPopover）已挪到左栏底部，给项目切换腾出宽度 -->
          <!-- 左栏折叠/展开开关：与 DSH 同一个面板图标（用户 2026-09-25）。
               展开态也要有入口，否则 §10.9 第 2/8 条（折叠后再展开、折叠给右栏腾宽）走不通。 -->
          <button
            type="button"
            class="shell-icon-btn rail-collapse-btn"
            data-onboarding="rail-toggle"
            :title="shellLayout.leftVisible ? $t('收起左栏') : $t('展开左栏')"
            :aria-label="shellLayout.leftVisible ? $t('收起左栏') : $t('展开左栏')"
            @click="layoutStore.toggleLeft()"
          >
            <PanelToggleIcon />
          </button>
        </div>

        <!-- 左栏菜单（上）：模块导航＝右栏工作台的模块启动器（方案 §10.3） -->
        <!-- 系统入口（任务中心 / 通知中心）：用户 2026-09-25 要求从左栏底部提到顶部 -->

        <nav
          class="shell-menu"
          data-onboarding="shell-menu"
        >
          <div
            v-for="item in shellMenuItems"
            :key="item.key"
            class="shell-menu-row"
            :class="{ active: selectedKey === item.key, 'is-disabled': projectless }"
            :data-onboarding="shellMenuAnchor(item)"
            :data-ai-guide="shellMenuAnchor(item)"
            @click="handleNavClick(item)"
          >
            <a-tooltip
              :title="showFullRail ? '' : item.label"
              placement="right"
            >
              <!-- 行本身就是可点面（用户 2026-09-25：整行拉通）；这个 button 只承载
                   图标+文字，样式透明，点行内空白也走同一个动作。 -->
              <button
                type="button"
                class="shell-menu-item"
                :class="{ 'has-rollback': item.panelKey === 'ontology.model' && shellRollback }"
                :aria-label="item.label"
                :aria-description="item.panelKey === 'ontology.model' ? shellRollback?.hint : undefined"
                @click.stop="handleNavClick(item)"
              >
                <component
                  :is="shellMenuIcon(item)"
                  class="shell-menu-item-icon"
                />

                <span class="shell-menu-label-short" aria-hidden="true">{{ railShortLabel(item) }}</span>
                <span class="shell-menu-label-wrap">
                  <span class="shell-menu-label">{{ item.label }}</span>
                  <!-- 用户 2026-09-30 曾移除这里的统计数字；2026-10-10 用户要求恢复显示
                       （"不然什么都看不见，不知道整个项目的各种资源的情况"）。
                       口径仍取自 railCountsState（资料库/数据源/知识资产/问数语义）+ 壳桥的本体版本号；
                       样式改为**无底色 + 浅灰小字**（它不是重点），收起态不显示。 -->
                  <span
                    v-if="shellMenuCount(item) !== '' && shellMenuCount(item) != null"
                    class="shell-menu-count"
                  >{{ formatShellMenuCount(shellMenuCount(item)) }}</span>
                  <span
                    v-if="item.panelKey === 'ontology.model' && shellRollback"
                    class="shell-menu-rollback"
                    :title="shellRollback.hint"
                  >{{ shellRollback.label }}</span>
                </span>
              </button>
            </a-tooltip>
            <!-- 紧跟文字的圆角胶囊入口（用户 2026-09-25）：
                 菜单行里只剩与具体模块强相关的入口：后台任务（有任务才出现）
                 + 变更待办（有变更才出现）。spacer 放在胶囊**之前**，把胶囊推到行的右侧。 -->
            <span class="shell-menu-spacer" />
            <!-- 用户 2026-10-19：**无项目时整排项目级胶囊都不显示** —— 发布检查/变更待办/后台任务/
                 同步任务都是上一个项目的计数与入口，留在「不选择项目」状态就是"面板没跟着更新"。 -->
            <span
              v-if="!projectless && (item.trailing || []).length"
              class="shell-menu-chips"
            >
            <!-- 发布检查（用户 2026-09-25）：挂在本体模型行右侧，样式与数据源行的胶囊同族；
                 有阻断待办时显示阻断数（红），否则可发布时显示「可发布」（绿）。 -->
            <a-tooltip
              v-if="(item.trailing || []).includes('governance')"
              :title="publishCheckBusy ? $t('项目内可能仍有 AI 在建模，点击后可确认是否继续') : undefined"
            >
              <span>
                <button class="shell-menu-chip shell-menu-chip--governance" type="button"
                  @click.stop="openProjectGovernanceTodos"
                >{{ $t('发布检查') }}</button>
              </span>
            </a-tooltip>
              <a-tooltip
                v-if="(item.trailing || []).includes('changes') && changeTodoCount > 0"
                :title="$t('变更待办：数据源结构/数据变更提案')"
              >
                <button
                  class="shell-menu-chip shell-menu-chip--danger"
                  type="button"
                  :aria-label="$t('打开变更待办')"
                  @click.stop="openProjectChangeTodos"
                >
                  <SyncOutlined />
                  <span>{{ $t('变更待办') }}</span>
                  <em>{{ changeTodoCount > 99 ? '99+' : changeTodoCount }}</em>
                </button>
              </a-tooltip>
              <a-tooltip
                v-if="(item.trailing || []).includes('pipeline') && (pipelineTaskCounts.active > 0 || pipelineTaskCounts.awaiting > 0)"
                :title="pipelineTasksTooltip"
              >
                <button
                  class="shell-menu-chip"
                  :class="{ 'shell-menu-chip--danger': pipelineTaskCounts.awaiting > 0 }"
                  type="button"
                  :aria-label="$t('后台任务')"
                  @click.stop="openPipelineTasks"
                >
                  <LoadingOutlined v-if="pipelineTaskCounts.active > 0" />
                  <PlayCircleOutlined v-else />
                  <span>{{ $t('后台任务') }}</span>
                  <em v-if="pipelineTaskCounts.awaiting > 0">{{ pipelineTaskCounts.awaiting > 9 ? '9+' : pipelineTaskCounts.awaiting }}</em>
                  <em v-else-if="pipelineTaskCounts.active > 0">{{ pipelineTaskCounts.active > 99 ? '99+' : pipelineTaskCounts.active }}</em>
                </button>
              </a-tooltip>
              <!-- 同步任务（用户 2026-10-11）：「数据同步」行右侧，与「后台任务」同族；
                   有进行中批次或最近失败时出现，点开看清单并直接进某次同步的详情。 -->
              <a-tooltip
                v-if="(item.trailing || []).includes('sync-runs') && syncRunsChipVisible"
                :title="syncRunsTooltip"
              >
                <button
                  class="shell-menu-chip"
                  :class="{ 'shell-menu-chip--danger': syncRunsActiveCount === 0 && syncRunsCapsuleFailedCount > 0 }"
                  type="button"
                  :aria-label="$t('同步任务')"
                  @click.stop="openSyncRuns"
                >
                  <LoadingOutlined v-if="syncRunsActiveCount > 0" />
                  <CloudSyncOutlined v-else />
                  <span>{{ $t('同步任务') }}</span>
                  <em v-if="syncRunsActiveCount > 0">{{ syncRunsActiveCount > 99 ? '99+' : syncRunsActiveCount }}</em>
                  <em v-else>{{ syncRunsCapsuleFailedCount > 9 ? '9+' : syncRunsCapsuleFailedCount }}</em>
                </button>
              </a-tooltip>
            </span>
          </div>
                  <!-- 插件项（数据同步 / 本体查看）来自异步插件清单：未就绪时先占一行等高占位，
               避免它晚到把菜单撑高、导致上部分内容位移（用户 2026-09-25）。 -->
          <div
            v-if="!pluginNavResolved"
            class="shell-menu-row shell-menu-row--placeholder"
            aria-hidden="true"
          >
            <span class="shell-menu-placeholder-bar" />
          </div>
        </nav>


        <!-- 左栏会话列表（下）：点会话标题切中栏会话 -->
        <!-- 定时任务入口也在这一行（用户 2026-09-25：与「已归档」图标并排，不再占用上方菜单栏） -->
        <ProjectConversationRail
          :collapsed="!showFullRail"
          :show-scheduled-tasks="!usesOntoPlatoShell && canManageScheduledTasks"
          :scheduled-tasks-active="rightActivePanel === 'task.center'"
          @open-scheduled-tasks="openScheduledTasksFromRail"
        />

        <!-- 左栏底部：收起开关 + 头像（后台任务入口已挪到「数据源」行右侧的小图标，用户 2026-09-25） -->
        <div v-if="!usesOntoPlatoShell" class="rail-foot">
          <!-- 底部系统入口：只剩通知中心（任务中心入口已移除，用户 2026-09-25：
               定时任务标签即任务入口）。 -->
          <div class="rail-foot-actions">
          <!-- 通知中心 -->
          <div class="notification-dropdown">
            <a-tooltip :title="showNotificationMenu ? null : $t('消息中心')">
              <button
                class="header-icon-btn"
                type="button"
                :aria-label="$t('通知中心')"
                @click.stop="toggleNotificationMenu"
              >
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
                  <path d="M13.73 21a2 2 0 0 1-3.46 0" />
                </svg>
                <span
                  v-if="unreadCount"
                  class="icon-badge"
                >{{ unreadCount }}</span>
              </button>
            </a-tooltip>

            <div
              v-if="showNotificationMenu"
              class="notification-menu"
              @click.stop
            >
              <div class="notification-menu-header">
                <WorkbenchSegmentedTabs
                  v-model="notificationFilter"
                  class="notification-filter"
                  :options="notificationFilterOptions"
                  :aria-label="$t('消息中心')"
                />
                <button
                  class="mini-link-btn"
                  type="button"
                  @click="markAllNotificationsRead"
                > {{ $t('全部已读') }} </button>
              </div>
              <div
                v-if="headerNotifications.length"
                class="notification-menu-list"
              >
                <button
                  v-for="item in headerNotifications"
                  :key="item.id"
                  class="notification-menu-item"
                  :class="{ unread: !item.is_read }"
                  type="button"
                  @click="openNotificationFromHeader(item)"
                >
                  <NotificationItemHeading :item="item" compact />
                  <div class="notification-item-summary">
                    {{ item.related_type === 'ontology_package' && item.context_data?.attachment?.filename
                        ? (downloadingPackage === item.id ? $t('下载中...') : $t('下载本体迁移包'))
                        : item.message || $t('点击查看详情') }}
                  </div>
                </button>
              </div>
              <div
                v-else
                class="notification-empty"
              > {{ notificationFilter === 'unread' ? $t('暂无未读消息') : $t('暂无消息') }} </div>
              <div class="notification-menu-footer">
                <button
                  type="button"
                  class="view-all-link"
                  @click="goToNotifications"
                > {{ $t('查看全部通知 →') }} </button>
              </div>
            </div>
          </div>
          </div>
          <!-- 项目级入口（发布检查/变更待办/质量中心）已按用户 2026-09-25 要求
               迁到左栏菜单对应行右侧的极简图标（本体模型行 / 数据源行）。 -->
          <span class="header-sep" aria-hidden="true" />

          <!-- 用户 2026-09-30：**语言切换不再占用户菜单的一项**，改为底栏里一个最简图标，
               位置在通知图标与用户头像之间（点击弹出语言选择；切换语言仍会整页刷新）。 -->
          <LanguageSwitcher variant="icon" />

          <!-- 帮助中心入口已移入头像下拉菜单（用户 2026-09-25） -->

          <!-- 用户菜单 -->
          <div
            class="notification-dropdown user-menu-dropdown"
            data-onboarding="shell-user-menu"
            data-ai-guide="shell-user-menu"
          >
            <button
              class="user-menu-btn"
              type="button"
              @click.stop="toggleUserMenu"
            >
              <div class="user-avatar">
                {{ username[0] }}
              </div>
              <!-- 整行可点：头像 + 用户名 + 右侧箭头（用户 2026-09-25） -->
              <span class="user-name">{{ username }}</span>
              <svg
                class="user-menu-chevron"
                width="12"
                height="12"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              >
                <polyline points="6 9 12 15 18 9" />
              </svg>
            </button>

            <div
              v-if="showUserMenu"
              class="user-menu"
              @click.stop
            >
              <!-- 用户 2026-09-30：菜单**按 4 组整理**（AI 能力 / 项目 / 系统设置 / 我的）——
                   项数不变，只加组标题与分隔线，避免 16 项平铺让人感觉"功能太多、找不到"。 -->
              <div class="menu-group-title">{{ $t('AI 能力') }}</div>
              <!-- 技能入口（用户 2026-09-25：从左栏上部分菜单挪到"点用户名"之后的地方） -->
              <div
                class="menu-item"
                @click="handleUserMenuSkills"
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <path d="M12 2l2.4 5.2 5.6.7-4.1 4 1 5.6L12 14.8 7.1 17.5l1-5.6-4.1-4 5.6-.7z" />
                </svg>
                <span>{{ $t('技能') }}</span>
              </div>
              <div
                v-for="entry in aiMenuEntries"
                :key="entry.key"
                class="menu-item"
                @click="openPlatformPanel(entry.key)"
              >
                <component :is="entry.icon" />
                <span>{{ entry.label }}</span>
              </div>
              <div class="menu-divider" />
              <div class="menu-group-title">{{ $t('项目') }}</div>
              <div
                v-for="entry in projectMenuEntries"
                :key="entry.key"
                class="menu-item"
                @click="openPlatformPanel(entry.key)"
              >
                <component :is="entry.icon" />
                <span>{{ entry.label }}</span>
              </div>
              <!-- 用户 2026-09-30：新增「用户与组织」组（邀请用户 + 组织与权限）—— 与平台设置区分开 -->
              <!-- 用户 2026-10-19：**空组不显示（父菜单跟随子项）** —— 组内子项都按权限过滤过，
                   当前账号一个子项都看不到时，组标题和它前面的分隔线一起隐藏；
                   否则无权限账号点开头像只会看到「用户与组织」「系统设置」两个没有任何入口的空标题。 -->
              <template v-if="memberMenuEntries.length">
                <div class="menu-divider" />
                <div class="menu-group-title">{{ $t('用户与组织') }}</div>
                <div
                  v-for="entry in memberMenuEntries"
                  :key="entry.key"
                  class="menu-item"
                  @click="openPlatformPanel(entry.key)"
                >
                  <component :is="entry.icon" />
                  <span>{{ entry.label }}</span>
                </div>
              </template>
              <template v-if="systemMenuEntries.length">
                <div class="menu-divider" />
                <div class="menu-group-title">{{ $t('系统设置') }}</div>
                <div
                  v-for="entry in systemMenuEntries"
                  :key="entry.key"
                  class="menu-item"
                  @click="openPlatformPanel(entry.key)"
                >
                  <component :is="entry.icon" />
                  <span>{{ entry.label }}</span>
                </div>
              </template>
              <div class="menu-divider" />
              <div class="menu-group-title">{{ $t('我的') }}</div>
              <div
                class="menu-item"
                @click="goToAccountCenter"
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"                >
                  <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
                  <circle
                    cx="12"
                    cy="7"
                    r="4"
                  />
                </svg>
                <span>{{ $t('账户') }}</span>
              </div>
              <!-- 用户 2026-09-30：**暂时隐藏「文件与回收站」入口**（"好像没有什么作用"）——
                   只摘掉用户菜单里的这一项；以下三处**全部保留**，需要时把本段取消注释即可恢复：
                   ①面板注册 `user.files`（panelRegistry.js）；②右栏渲染分支 `<MyFiles v-else-if="rightActivePanel === 'user.files'" />`；
                   ③路由 `/files`（name: my-files）与 `goToMyFiles()` 处理函数。
                   隐藏前的背景备注：它是**跨项目**文件总表（与项目内「资料库」不同），且**「回收站」曾是恢复已删文件的唯一入口**。 -->
              <!--
              <div
                class="menu-item menu-item--stacked"
                title="跨项目汇总你上传与 AI 生成的文件；删除的文件在这里的回收站恢复（项目内资料请看左侧「资料库」）"
                @click="goToMyFiles"
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
                </svg>
                <span class="menu-item-copy">
                  <span>{{ $t('文件与回收站') }}</span>
                  <small>{{ $t('跨项目 · 含回收站') }}</small>
                </span>
              </div>
              -->
              <div
                class="menu-item"
                data-onboarding="user-menu-guide"
                @click="openOnboardingGuideFromUserMenu"
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <path d="M12 3l2.6 5.6 6.1.8-4.5 4.3 1.1 6.1L12 17l-5.3 2.8 1.1-6.1L3.3 9.4l6.1-.8z" />
                </svg>
                <span>{{ $t('新手引导') }}</span>
              </div>
              <div
                class="menu-item"
                @click="handleHelpMenuClick({ key: 'support' })"
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <circle
                    cx="12"
                    cy="12"
                    r="10"
                  />
                  <path d="M9.09 9a3 3 0 1 1 5.82 1c0 2-3 2-3 4" />
                  <line
                    x1="12"
                    y1="17"
                    x2="12.01"
                    y2="17"
                  />
                </svg>
                <span>{{ $t('帮助中心') }}</span>
              </div>
              <div class="menu-divider" />
              <!-- 用户 2026-09-30：语言切换已从用户菜单移到左栏底栏（通知与头像之间）的最简图标。 -->
              <div
                class="menu-item danger"
                @click="handleLogout"
              >
                <svg
                  width="14"
                  height="14"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                >
                  <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                  <polyline points="16 17 21 12 16 7" />
                  <line
                    x1="21"
                    y1="12"
                    x2="9"
                    y2="12"
                  />
                </svg>
                <span>{{ $t('退出登录') }}</span>
              </div>
            </div>
          </div>
        </div>

        <!-- 后台任务：入口是「数据源」行右侧的小图标，这里只挂弹框本体（mode="modal"；
             用户 2026-09-25：不再用顶栏那种气泡样式）。 -->
        <ProjectPipelineTasksPopover
          v-model:open="pipelineTasksOpen"
          mode="modal"
          :project-id="currentProjectId || route.params.projectId"
          :auto-open-decisions="false"
          @counts="pipelineTaskCounts = $event"
          @navigate-project="navigateToWorkbenchForPipeline"
        />

        <!-- 同步任务：入口是「数据同步」行右侧的胶囊，这里只挂弹框本体。 -->
        <ProjectSyncRunsModal
          v-model:open="syncRunsOpen"
          :project-id="currentProjectId || route.params.projectId"
          :loading="syncRunsLoading"
          :summary="syncRunsSummary"
          :onn-items="syncRunsOnnItems"
          @refresh="refreshSyncRuns"
          @open-detail="openSyncRunDetail"
          @open-module="openSyncModule"
        />
      </aside>

      <div
        v-show="!rightMaximized"
        class="shell-resizer"
        :title="$t('拖动调整左栏宽度')"
        @mousedown="startShellResize('left', $event)"
      />

      <!-- B 中栏：AI 对话（原工作台右栏的会话面搬到这里）。
           右栏「占满页面」时连同左栏一起隐掉（v-show，保留状态）。 -->
      <section
        v-show="!rightMaximized"
        class="shell-center"
        :style="shellCenterStyle"
      >
        <WorkbenchRightPanel
          :ai-collapsed="false"
          ai-panel-position="right"
          hide-panel-chrome
          primary-conversation
          :ai-module="shellAiModule"
          :active-conversation-id="shellConversationId"
          :conversation-options="shellConversationOptions"
          :ai-agent-state="aiRuntimeStore.workbenchAgentState"
          :project-id="Number(currentProjectId || 0)"
          :page-context="shellWorkbenchBridge.pageContext"
          :modeling-plan-context="shellWorkbenchBridge.modelingPlanContext"
          @create-conversation="handleShellCreateConversation"
          @switch-conversation="handleShellSwitchConversation"
          @bootstrap-workbench="handleShellBootstrapWorkbench"
          @resume="aiRuntimeStore.resumeWorkbenchConversation"
          @modeling-action="handleShellModelingAction"
          @open-scheduled-tasks="handleShellOpenScheduledTasks"
          @save-as-schedule="handleShellSaveAsSchedule"
        >
          <!-- 中栏头部右上角：右栏收起/展开按钮（用户 2026-09-25；
               DSH 语义——收起态用镜像图标表示"从右侧把面板拉出来"） -->
          <template #header-actions>
            <a-tooltip
              placement="bottom"
              :title="shellLayout.rightVisible ? $t('收起工作台') : $t('展开工作台')"
            >
              <button
                type="button"
                class="shell-panel-toggle"
                data-onboarding="toggle-right"
                :aria-label="shellLayout.rightVisible ? $t('收起工作台') : $t('展开工作台')"
                @click="layoutStore.toggleRight()"
              >
                <PanelToggleIcon :mirrored="!shellLayout.rightVisible" />
              </button>
            </a-tooltip>
          </template>
        </WorkbenchRightPanel>
      </section>

      <!-- 中栏右侧分隔条：拖它就是调"对话内容列宽度上限"（用户 2026-09-25 可调）。
           右栏收起时也保留，否则收起后就没法调内容宽度了。 -->
      <!-- 中/右栏分隔条（用户 2026-09-25）：
           拖动＝加宽对话区（内容上限 +delta），同时右栏 -delta 让出空间，
           这样右栏显示时对话区也能一直跟着变宽；右栏收起时只调内容宽度。 -->
      <div
        v-show="!rightMaximized"
        class="shell-resizer"
        :title="shellLayout.rightVisible ? $t('拖动调整对话区宽度（右栏同步让位）') : $t('拖动调整对话宽度')"
        @mousedown="startShellResize('center', $event)"
      />

      <!-- C 右栏：工作台（可整体关闭；标签页宿主见方案 §10.5，IA-1 落地） -->
      <section
        v-if="shellLayout.rightVisible"
        class="shell-right"
        :style="shellRightStyle"
      >
        <WorkbenchWindowHost
          :panels="shellLayout.openPanels"
          :single="fusionSinglePanel"
          :active="rightActivePanel"
          @select="handleSelectPanel"
          @close="handleClosePanel"
          @close-others="handleCloseOtherPanels"
          @close-all="handleCloseAllPanels"
          @refresh="handleRefreshPanel"
        >
          <!-- 标签栏最右侧只留「占满页面」：创建类动作（新增数据源 / 上传文件）已上提到工作台的
               「模块功能顶栏」（用户 2026-09-25），标签栏右上角不再有「+」下拉。
               占满＝隐掉左栏与中栏，右栏铺满整页（不是浏览器全屏）。 -->
          <template #tabs-extra>
            <a-tooltip
              placement="bottomRight"
              :title="rightMaximized ? $t('退出占满（还原左栏与中栏）') : $t('占满页面（隐藏左栏与中栏）')"
            >
              <button
                type="button"
                class="shell-maximize-btn"
                data-onboarding="toggle-maximize"
                :aria-label="rightMaximized ? $t('退出占满') : $t('占满页面')"
                @click="layoutStore.toggleRightMaximized()"
              >
                <FullscreenExitOutlined v-if="rightMaximized" />
                <FullscreenOutlined v-else />
              </button>
            </a-tooltip>
          </template>
          <!-- 路由型面板（本体模型 / 数据同步 / 本体查看）用 display 切换而不是 v-if：
               切到次级面板时工作台保持挂载，不丢画布与选中态。 -->
          <div
            :key="panelRefreshKey(routePanelMountKey)"
            class="shell-right-route"
            :style="{ display: rightShowsRoutePanel ? 'flex' : 'none' }"
          >
            <router-view />
          </div>
          <!-- 用户 2026-09-30：技能 + AI 工具 二合一（默认技能；顶部 TAB 切换）。 -->
          <SkillAndToolPanel
            v-if="rightActivePanel === 'skills.tools'"
            :key="panelRefreshKey('skills.tools')"
            data-ai-guide="skills-tools"
            :project-id="Number(currentProjectId || 0)"
            :active="shellLayout.rightVisible"
          />
          <MyFiles
            v-else-if="rightActivePanel === 'user.files'"
            :key="panelRefreshKey('user.files')"
          />
          <NotificationCenter
            v-else-if="rightActivePanel === 'user.notifications'"
            :key="panelRefreshKey('user.notifications')"
            :focus-id="notificationFocusId"
            embedded
          />
          <ProjectSkillsPanel
            v-else-if="rightActivePanel === 'skills.project'"
            :key="panelRefreshKey('skills.project')"
            :project-id="Number(currentProjectId || 0)"
            :active="shellLayout.rightVisible"
          />
          <WorkbenchDocumentLibrary
            v-else-if="rightActivePanel === 'files.library'"
            :key="panelRefreshKey('files.library')"
            data-onboarding="library-panel"
            data-ai-guide="library-panel"
            :project-id="Number(currentProjectId || 0)"
            :conversation-id="shellConversationId"
            @open-datasource="openDataSourceModuleFromLibrary"
          />
          <ProjectQualityPanel
            v-else-if="rightActivePanel === 'quality.center'"
            :key="panelRefreshKey('quality.center')"
            data-ai-guide="quality-center"
            :project-id="Number(currentProjectId || 0)"
            :active="shellLayout.rightVisible"
            @open-full="openProjectQualityCenter"
          />
          <!-- 任务中心（用户 2026-09-25）：作为右栏标签展示，不再开浮层弹框。
               面板内部保留两个视图——运行记录（执行记录）+ 定时任务，功能不丢；
               它同时承担原左栏底部「任务中心」入口的职责（那个入口已移除）。 -->
          <TaskCenterPanel
            v-else-if="rightActivePanel === 'task.center'"
            :key="panelRefreshKey('task.center')"
            ref="shellTaskCenterRef"
            embedded
            data-ai-guide="task-center"
            :project-id="Number(currentProjectId || 0)"
            :initial-tab="taskPanelInitialTab"
          />
          <!-- 用户 2026-09-30：**平台管理层下沉** —— 这些面板由左下角用户头像菜单打开
               （原来分别是 /platform/assets、/platform/monitoring、/platform/settings 的各个分区整页）。
               组件直接复用原页面，`:active` 用于让内部在右栏隐藏时停止轮询。 -->
          <PlatformAssetCenter
            v-else-if="rightActivePanel === 'platform.assets'"
            :key="panelRefreshKey('platform.assets')"
            :project-id="Number(currentProjectId || 0)"
            :active="shellLayout.rightVisible"
          />
          <AIMonitoringCenter
            v-else-if="rightActivePanel === 'platform.monitoring'"
            :key="panelRefreshKey('platform.monitoring')"
            data-ai-guide="monitoring-center"
            :project-id="Number(currentProjectId || 0)"
            :active="shellLayout.rightVisible"
          />
          <!-- 用户 2026-09-30：这几个系统设置分区**改用同一个宿主 `SystemSettings`** 渲染，
               并传 `only-section` 只显示对应分区。原因：`System*Panel` 都是**纯展示组件**（props/emits），
               数据加载与增删改处理器都在 `SystemSettings` 里 —— 只挂裸组件会没有任何 props，功能全不可用。 -->
          <!-- 用户 2026-09-30：**邀请用户**独立入口 —— `TrainingInvitePanel` 自带数据加载与增删改
               （不是纯展示组件，见下面注释里区分的那类），因此可以直接挂载，不需要宿主带 props。 -->
          <TrainingInvitePanel
            v-else-if="rightActivePanel === 'platform.invite'"
            :key="panelRefreshKey('platform.invite')"
            data-ai-guide="invite-users"
          />
          <SystemSettings
            v-else-if="rightActivePanel === 'platform.org'"
            :key="panelRefreshKey('platform.org')"
            only-section="org"
          />
          <SystemSettings
            v-else-if="rightActivePanel === 'platform.audit'"
            :key="panelRefreshKey('platform.audit')"
            only-section="audit"
          />
          <SystemLogPanel
            v-else-if="rightActivePanel === 'platform.logs'"
            :key="panelRefreshKey('platform.logs')"
            embedded
          />
          <SystemSettings
            v-else-if="rightActivePanel === 'platform.plugins'"
            :key="panelRefreshKey('platform.plugins')"
            only-section="plugins"
          />
          <SystemSettings
            v-else-if="rightActivePanel === 'platform.params'"
            :key="panelRefreshKey('platform.params')"
            only-section="performance"
          />
          <SystemSettings
            v-else-if="rightActivePanel === 'platform.integration'"
            :key="panelRefreshKey('platform.integration')"
            only-section="integrations"
          />
          <SystemSettings
            v-else-if="rightActivePanel === 'platform.license'"
            :key="panelRefreshKey('platform.license')"
            only-section="license"
          />
          <!-- AI 治理中心按用户要求**只保留 TOOL 列表**展示（传 only-section 隐藏左侧 Skill/Tool 分区导航）。 -->
          <SystemAIGovernancePanel
            v-else-if="rightActivePanel === 'platform.tools'"
            :key="panelRefreshKey('platform.tools')"
            data-ai-guide="ai-tools"
            only-section="tools"
          />
          <!-- 用户 2026-09-30：**项目管理**（从用户头像菜单打开）—— 原平台层「项目管理」页原样复用：
               权限/成员、编辑项目、归档项目等能力都在（`views/ProjectList.vue`）。 -->
          <ProjectList
            v-else-if="rightActivePanel === 'platform.projects'"
            :key="panelRefreshKey('platform.projects')"
          />
          <!-- 用户 2026-09-30：个人账户中心 / 帮助中心 由"整页跳转"改为**右栏标签**。 -->
          <AccountCenter
            v-else-if="rightActivePanel === 'user.account'"
            :key="panelRefreshKey('user.account')"
            data-ai-guide="account-center"
          />
          <HelpDocsViewer
            v-else-if="rightActivePanel === 'user.help'"
            :key="panelRefreshKey('user.help')"
            :doc-request="helpDocRequest"
            data-ai-guide="help-center"
            @doc-request-handled="helpDocRequest = null"
          />
          <!-- 用户 2026-09-30：安全与合规（三员管理 / 等保）—— 全部开关默认关闭，可随时关回原状。 -->
          <SecurityCompliancePanel
            v-else-if="rightActivePanel === 'security.policy'"
            :key="panelRefreshKey('security.policy')"
            data-ai-guide="security-policy"
          />
          <!-- 用户 2026-09-30：大模型配置 —— 入口在 AI 对话框发送按钮左侧，点开即在此标签内打开原配置面板。 -->
          <SystemLLMPanel
            v-else-if="rightActivePanel === 'platform.llm'"
            :key="panelRefreshKey('platform.llm')"
            data-ai-guide="llm-config"
          />

          <!-- 右栏展开但没有任何内容时的极简引导（用户 2026-09-25）：
               例如标签全关了又把右栏拉出来、或某面板暂时没有可渲染内容。
               只给一行图标 + 一句去哪开，不做花哨空态。 -->
          <div
            v-if="!rightPanelHasContent"
            class="shell-right-empty"
          >
            <AppstoreOutlined class="shell-right-empty-icon" />
            <p class="shell-right-empty-title"> {{ $t('这里还没有内容') }} </p>
            <p class="shell-right-empty-hint"> {{ $t('从左侧菜单打开「本体模型 / 数据源 / 知识资产 / 问数语义」，或中栏右上角按钮收起这一栏。') }} </p>
          </div>
        </WorkbenchWindowHost>
      </section>
      <!-- 右栏收起态不再在壳的右边缘挂竖条按钮：展开入口在中栏头部右上角（与 DSH 一致） -->
    </div>

    <!-- 拖拽护罩：分隔条跨过 iframe 时，iframe 会吞掉 mouseup，
         导致拖动状态“粘住”。全屏透明层保证事件始终回到父页面。 -->
    <teleport to="body">
      <div
        v-if="shellResizeState"
        class="shell-resize-shield"
        @mouseup="stopShellResize"
      />
    </teleport>

    <!-- 主内容区已并入三栏壳的右栏；此处不再有独立的整页 main -->

    <!-- 新手引导浮框（用户 2026-10-19：**不再跟项目挂钩** —— 新账号没有项目时也要能自动出现、
         用户菜单也能随时重开；引导状态改为用户级，不再每个项目弹一次。无项目外壳里
         左栏模块行不可点，传 menu-navigation-enabled=false 让 spot 节只高亮、不点开模块。） -->
    <OnboardingGuide
      ref="onboardingRef"
      :menu-navigation-enabled="!projectless"
      @completed="handleGuideCompleted"
    />

    <!-- 引导完成提示：告诉用户随时可在帮助中心重开 -->
    <teleport to="body">
      <Transition name="guide-tip">
        <div
          v-if="showGuideCompletionTip"
          class="guide-completion-tip"
        >
          <span>{{ $t('💡 随时可在左下角用户菜单里点「新手引导」重新打开') }}</span>
          <button type="button" class="guide-completion-tip-close" @click="dismissGuideCompletionTip">{{ $t('知道了') }}</button>
        </div>
      </Transition>
    </teleport>

    <!-- 导入本体迁移包（用户 2026-09-30：从平台层「项目管理」页并入项目切换下拉） -->
    <OntologyPackageImportModal
      v-model:open="packageImportOpen"
      :current-project-id="Number(route.params.projectId || projectStore.currentProject?.id || 0)"
      :current-project-name="String(projectStore.currentProject?.name || '')"
      @imported="handlePackageImported"
    />

    <!-- 用户 2026-10-19：项目列表每行「导出 → 导出本体迁移包」的口令确认弹框（与导入同处项目下拉） -->
    <OntologyPackageExportModal
      v-model:open="packageExportOpen"
      :project-id="packageExportTarget.projectId"
      :ontology-id="packageExportTarget.ontologyId"
      :ontology-namespace="packageExportTarget.namespace"
      :preparing="packageExportPreparing"
      @exported="handleOntologyPackageExported"
    />

    <!-- 用户 2026-09-30：**合并为同一个弹框**。
         本文件原来的内联"新建项目"实现与 `components/projects/ProjectCreateModal.vue` 逻辑重复（projectForm / 空白项目 / payload 几乎逐行相同），
         而"两套"正是此前两个 bug 的根源：**高度不一致**（两套都只有 max-height）与**下拉入口不加载行业模板**（模板加载只写在另一套里）。
         现改用被 项目列表 / 项目起始页 / 文书建模入口 共用的那个组件（自带模板加载、空态、重试与 emits）。 -->
    <ProjectCreateModal
      v-model:open="showCreateModal"
      @created="handleProjectCreatedFromLayout"
    />

    <!-- Platform chat in place: the module keeps its three panes and address. -->
    <section v-if="embeddedChatUrl" class="embedded-chat" role="dialog" aria-label="治理对话">
      <header class="embedded-chat-head">
        <strong>治理对话</strong>
        <button type="button" @click="closeEmbeddedChat">返回工作台</button>
      </header>
      <iframe class="embedded-chat-frame" :src="embeddedChatUrl" title="治理对话"></iframe>
    </section>
  </div>
</template>

<style scoped>
.project-layout {
  display: flex;
  flex-direction: column;
  height: 100vh;
  background: #f5f7fa;
}

/* ── 项目内三栏壳（方案 §10.1 / D14–D18）──────────────────────────────
   A 左栏（项目切换 + 菜单 + 会话列表 + 底部）/ B 中栏 AI 对话 / C 右栏工作台。
   腾空间靠"折叠左栏 + 压窄中栏"，不设最大化开关。项目内不再有顶栏。 */
.project-shell {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  align-items: stretch;
  background: #fff;
  overflow: hidden;
  /* 三栏顶部行高必须一致（用户 2026-09-25）：左栏顶部行 / 中栏会话标题行 / 右栏标签栏共用它。
     真机实测过不一致的版本是 左129 / 中86 / 右39。 */
  --shell-top-height: 48px;
}

.shell-left {
  flex: 0 0 auto;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  /* 整条左栏**只有一个底色**（用户 2026-09-25：原来白/灰/浅蓝混着，看着乱）。
     取值对齐 deepseek-harness 侧栏口径：neutral-bluish-50 = #f9fafb；
     栏内各段一律透明（含底栏、项目级入口区），要分隔就用 1px hairline；
     真正的"面"（卡片、输入框、浮层）才用白色。 */
  border-right: 1px solid #ecedf0;
  background: #f9fafb;
}

/* 收起态＝图标态（用户 2026-09-25）：不再整块隐藏——顶部只留"展开"按钮、
   菜单只留图标、底部保留任务/通知与用户头像、会话列表只留"新建会话"。
   以前把 .header-left / .shell-menu 直接 display:none，收起后就再也展不开了。 */
.shell-left.collapsed .rail-foot .header-project-actions,
.shell-left.collapsed .rail-foot .header-sep {
  display: none;
}

/* 顶栏：返回 / 切换项目 / 展开左栏三个按钮都要在（用户 2026-09-25），
   收起态栏宽已加到 96px 容得下一行三个；这里只把项目名与下拉箭头收成图标。 */
.shell-left.collapsed .header-left {
  justify-content: center;
  gap: 6px;
  padding: 0 6px;
}
.shell-left.collapsed .project-selector { flex: 0 0 auto; }
.shell-left.collapsed .project-btn {
  width: 32px;
  height: 32px;
  padding: 0;
  justify-content: center;
  gap: 0;
}
.shell-left.collapsed .project-btn-content,
.shell-left.collapsed .project-btn > svg:last-child {
  display: none;
}
.shell-left.collapsed .back-btn { margin-right: 0; }

/* 菜单：图标态，居中、不要文字与行内入口 */
.shell-left.collapsed .shell-menu {
  padding: 8px 6px;
  gap: 2px;
}
.shell-left.collapsed .shell-menu-item {
  justify-content: center;
  padding: 0;
}
.shell-left.collapsed .shell-menu-row {
  justify-content: center;
  padding: 8px 0;
}
.shell-left.collapsed .shell-menu-label,
.shell-left.collapsed .shell-menu-trailing,
.shell-left.collapsed .shell-menu-chips,
.shell-left.collapsed .shell-menu-spacer {
  display: none;
}
.shell-left.collapsed .shell-menu-row { gap: 0; }

/* 收起态底部：56px 放不下"图标 + 图标 + 头像"一行，改成竖排图标列 */
.shell-left.collapsed .rail-foot {
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.shell-left.collapsed .rail-foot-actions {
  flex-direction: column;
  gap: 2px;
}
.shell-left.collapsed .rail-foot .user-name,
.shell-left.collapsed .rail-foot .user-menu-chevron {
  display: none;
}
.shell-left.collapsed .rail-foot .user-menu-btn {
  width: 36px;
  justify-content: center;
  padding: 4px;
}
/* 图标态里下拉菜单不再跟左栏同宽（56px 太窄），给一个可用的固定宽度 */
.shell-left.collapsed .rail-foot .user-menu {
  left: 8px;
  right: auto;
  width: 200px;
}

/* 顶部（单行，与中栏标题行、右栏标签栏同高）：返回 + 项目切换 + 任务中心 + 通知中心。
   后台任务已下沉到 rail-foot，给项目切换腾宽度。 */
.shell-left .header-left {
  flex: 0 0 auto;
  height: var(--shell-top-height);
  box-sizing: border-box;
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  padding: 0 8px;
  border-bottom: 1px solid #eef2f7;
}

/* 菜单（上）：纵向；菜单项没有浮层，所以这里可以滚动 */
.shell-menu {
  flex: 0 1 auto;
  min-height: 0;
  overflow-y: auto;
  /* 行距收紧（用户 2026-09-25：菜单行太稀疏）：容器 gap 8→2，行内边距 7→5 */
  padding: 6px 8px 4px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}


/* 菜单行：**整行一个可点面**（用户 2026-09-25）——
   背景 / hover / 选中都在行上，图标、文字、胶囊都只是这一行里的内容。 */
.shell-menu-row {
  width: 100%;
  box-sizing: border-box;
  display: flex;
  align-items: center;
  gap: 2px;
  /* 紧凑行高（用户 2026-09-25）：7px → 5px */
  padding: 5px 10px;
  border-radius: 8px;
  color: #334155;
  font-size: 13px;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease;
}
.shell-menu-row:hover { background: #f1f5f9; color: #1e293b; }
.shell-menu-row.active { background: var(--color-accent-soft); color: var(--color-accent); font-weight: 600; }

/* 胶囊入口组：紧贴文字，后面的 spacer 把剩余空间吃掉 */
.shell-menu-chips {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  /* 行右对齐（用户 2026-09-25）：spacer 在胶囊之前把它推到右侧；
     右边留 6px，给「可发布」角标伸出胶囊的那一半留位置，避免被菜单裁掉。 */
  margin-left: 4px;
  margin-right: 6px;
}
.shell-menu-spacer { flex: 1 1 auto; }

/* 右栏标签栏最右：占满页面 / 退出占满（用户 2026-09-25） */
.shell-maximize-btn {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  margin: 0 6px 0 2px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  font-size: 14px;
  cursor: pointer;
}
.shell-maximize-btn:hover { background: #eef2ff; color: #4338ca; }
/* 右栏空态引导（用户 2026-09-25）：极简，一行图标 + 两句说明，居中 */
.shell-right-empty {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 24px;
  text-align: center;
}
.shell-right-empty-icon {
  font-size: 22px;
  color: #cbd5e1;
}
.shell-right-empty-title {
  margin: 0;
  color: #475569;
  font-size: 14px;
}
.shell-right-empty-hint {
  margin: 0;
  max-width: 320px;
  color: #94a3b8;
  font-size: 12.5px;
  line-height: 1.7;
}

.shell-menu-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 20px;
  padding: 0 7px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 11px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
}
.shell-menu-chip:hover { background: #e0e7ff; color: #4338ca; }
.shell-menu-chip svg { width: 12px; height: 12px; flex: 0 0 auto; }
/* 发布检查胶囊：中性白底（不要绿色背景——绿色属于「可发布」角标），角标悬浮在右上角 */
.shell-menu-chip--governance { position: relative; }
.shell-menu-chip-badge {
  position: absolute;
  top: -8px;
  /* 跨在胶囊右边缘上：一半在里、一半在外（用户 2026-09-25）。
     用 translateX(50%) 而不是写死负 right，角标宽度变化时仍然保持一半在外。 */
  right: 0;
  transform: translateX(50%);
  z-index: 2;
  display: inline-flex;
  align-items: center;
  height: 15px;
  padding: 0 5px;
  border-radius: 999px;
  background: rgba(220, 252, 231, 0.9);
  color: #15803d;
  font-size: 10px;
  font-weight: 600;
  line-height: 15px;
  white-space: nowrap;
  pointer-events: none;
}
.shell-menu-chip-badge.is-danger {
  background: rgba(254, 226, 226, 0.92);
  color: #b91c1c;
}
/* 计数/状态：内联小角标（不再绝对定位压在图标上） */
.shell-menu-chip em {
  font-style: normal;
  min-width: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: #fff;
  color: #64748b;
  font-size: 10px;
  line-height: 14px;
  text-align: center;
}
.shell-menu-chip--danger { background: #fee2e2; color: #b91c1c; }
.shell-menu-chip--danger:hover { background: #fecaca; color: #991b1b; }
.shell-menu-chip--danger em { background: #fff; color: #b91c1c; }
.shell-menu-chip--ok { background: #dcfce7; color: #15803d; }

/* 图标型胶囊（⋯ 项目级设置）：方形、只有图标；默认隐去，行 hover / 键盘聚焦时才出现
   （用户 2026-09-25：菜单行 hover 才给"更多"，不常驻、也不因为行是当前模块就常显）。 */
.shell-menu-chip--icon {
  width: 20px;
  padding: 0;
  justify-content: center;
  border-radius: 6px;
}
/* 「更多」下拉的样式在文件末尾的全局 style 块里：
   它是 teleport 到 body 的浮层，scoped 选择器加不上 data-v 属性、因此在这里写不生效。 */
.shell-menu-config-trigger {
  opacity: 0;
  transition: opacity .12s ease;
}
.shell-menu-row:hover .shell-menu-config-trigger,
.shell-menu-config-trigger:focus-visible {
  opacity: 1;
}

/* 右栏标签栏右侧的面板级「+ 创建」按钮：与占满页面按钮同款同高。 */
.shell-panel-add-btn {
  flex: 0 0 auto;
  width: 26px;
  height: 26px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-right: 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}
.shell-panel-add-btn:hover { background: #f1f5f9; color: #334155; }

/* 左栏中部的项目级入口区（用户 2026-09-25）：菜单与会话列表之间，
   紧贴左栏底栏之上，与底栏一起构成"底部强调区"（上方阴影把列表与它分开）。
   一行两个：本体发布检查（含「可发布」角标）/ 数据质量评估。 */
.shell-menu-chip--ok:hover { background: #bbf7d0; color: #166534; }

/* 行内的"图标 + 文字"：透明、紧凑，视觉与交互都归外层 .shell-menu-row
   （整行一个可点面，避免把一行拆成几个块）。 */
.shell-menu-item {
  flex: 0 0 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font-size: inherit;
  text-align: left;
  cursor: pointer;
}
.shell-menu-row:hover .shell-menu-item { color: #1e293b; }
.shell-menu-row.active .shell-menu-item { color: var(--color-accent); }

/* 菜单项图标（用户 2026-09-25：每项都有极简图标；收起态只剩它） */
.shell-menu-item-icon {
  flex: 0 0 auto;
  width: 15px;
  height: 15px;
  color: #64748b;
}
.shell-menu-row:hover .shell-menu-item-icon { color: #334155; }
.shell-menu-row.active .shell-menu-item-icon { color: var(--color-accent); }
.shell-menu-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 菜单行标题后的资源数字（用户 2026-10-10 恢复显示）：
   **无底色 + 淡灰小字** —— 用户明确它不是重点，只要"看得见项目里有多少东西"。
   与右侧「发布检查 / 变更待办 / 后台任务」胶囊（带底色）刻意区分，不抢视线。 */
.shell-menu-count {
  /* 垂直居中（用户 2026-10-10 反馈"没有和菜单文字对齐"）：父级 .shell-menu-label-wrap 是
     inline-flex，默认 align-items:stretch 会把这个 11px/16px 的盒子撑到菜单文字的 20.8px 高，
     文字就落在行盒顶部（真机实测偏高 **2px**）。显式居中后偏差降到亚像素（<0.4px）。 */
  align-self: center;
  margin-left: 6px;
  color: #a3aebd;
  font-size: 11px;
  font-weight: 400;
  line-height: 16px;
  white-space: nowrap;
}
.shell-menu-row.active .shell-menu-count { color: #818cf8; }
/* 收起态只有图标 + 两个字，不显示数字（沿用 2026-09-29 首次实现的取舍） */
.shell-left.collapsed .shell-menu-count { display: none; }

/* 回退标识（用户 2026-10-16）：与版本号同排的小胶囊，用底色 + 圆角（不用左侧竖条）。 */
.shell-menu-rollback {
  align-self: center;
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 8px;
  background: rgba(250, 173, 20, 0.16);
  color: #d48806;
  font-size: 11px;
  font-weight: 400;
  line-height: 16px;
  white-space: nowrap;
}
.shell-left.collapsed .shell-menu-rollback { display: none; }
/* 窄栏让版本和回退标识自然换行，不挤出右侧的发布检查入口。 */
.shell-left:not(.collapsed) .shell-menu-item.has-rollback { flex-shrink: 1; }
.has-rollback .shell-menu-label-wrap { flex-wrap: wrap; align-items: center; column-gap: 6px; }
.has-rollback .shell-menu-count, .has-rollback .shell-menu-rollback { margin-left: 0; }

/* 菜单行文字右上角的角标（用户 2026-09-25：本体模型行的「可发布 / 阻断 N」）。
   与下方「发布检查」入口的角标同一套口径：半透明、pointer-events:none、不占布局。 */
.shell-menu-label-wrap {
  position: relative;
  display: inline-flex;
  min-width: 0;
}

/* 会话列表（下）：左栏唯一滚动区 */
.shell-left .conversation-rail {
  border-top: 1px solid #eef2f7;
}

/* 底部：项目级待办/质量 + 系统入口（原顶栏右侧入口下沉）。
   必须留在滚动容器之外，否则下拉菜单会被 overflow 裁掉。 */
.rail-foot {
  flex: 0 0 auto;
  /* 一行放完（用户 2026-09-25）：任务中心 + 通知 + 用户入口；
     用户入口占**剩余宽度**而不是整行，被图标挤占后自然变窄。 */
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 2px;
  padding: 6px 8px 8px;
  /* 不再单画上边框（用户 2026-09-25）：与上面的项目级入口区合成一个底部块 */
}
.rail-foot .header-sep { display: none; }

/* 底部系统入口：任务中心 / 通知中心。视觉顺序在最右（用户 2026-09-25：
   用户区在左、任务与通知在右），用 order 排，不动 DOM 顺序。 */
.rail-foot-actions {
  flex: 0 0 auto;
  order: 2;
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 2px;
}
/* 用户入口在左：内容自适应宽度（被挤时变窄），不再吃掉整行 */
.rail-foot .user-menu-dropdown {
  flex: 0 1 auto;
  min-width: 0;
  order: 1;
}
/* 头像菜单：与左栏同宽的下拉列表（用户 2026-09-25）。
   底部弹层一律向上展开。 */
.shell-left { position: relative; }
.rail-foot .notification-menu,
.rail-foot .user-menu {
  top: auto;
  bottom: 40px;
  right: 0;
  left: auto;
}
/* 头像菜单与左栏同宽（用户 2026-09-25：点底部头像弹出接近左栏宽度的列表菜单）。
   关键：把定位上下文从「头像按钮那个窄容器」提到左栏本身，否则 left/right 只会算在 40px 宽的按钮上
   （真机测量过：菜单只有 44px）。 */
/* 提高特异性：基础规则 `.notification-dropdown{position:relative}` 在本文件更靠后，同优先级会盖掉它 */
.rail-foot .user-menu-dropdown { position: static; }
.rail-foot .user-menu {
  left: 8px;
  right: 8px;
  width: auto;
}

/* 正方形图标按钮（与 DSH 一致）：28×28、细边框、hover 变色，不带文字。 */
.shell-icon-btn {
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
}
.shell-icon-btn:hover { background: #f1f5f9; color: #334155; border-color: #cbd5e1; }
.shell-icon-btn :deep(svg) { width: 14px; height: 14px; }

.rail-collapse-btn { margin-left: auto; }

/* 右栏收起/展开按钮：DSH 的面板按钮样式——28px 圆形、透明底、hover 变色，15px 图标 */
.shell-panel-toggle {
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 6px;
  box-sizing: border-box;
  border: 0;
  border-radius: 28px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}
.shell-panel-toggle:hover { background: #f1f5f9; color: #334155; }

/* 中栏左右两侧的拖动分隔：视觉上只有一根 1px 细线（用户 2026-09-25：不要 4px 灰条），
   但保留 9px 的透明命中区，鼠标仍好抓。
   注意 z-index：两侧邻居里有带 z-index:0 的定位元素（如 .chat-scroll、资源树容器），
   不给这里显式层级时命中区会被它们盖住——真机实测命中范围只剩 ±1px，于是"经常拖不动"。 */
.shell-resizer {
  position: relative;
  z-index: 30;
  flex: 0 0 1px;
  cursor: col-resize;
  background: #e8edf4;
}
.shell-resize-shield {
  position: fixed;
  inset: 0;
  z-index: 9999;
  cursor: col-resize;
  background: transparent;
}
:global(body.shell-resizing) {
  cursor: col-resize !important;
  user-select: none !important;
}
:global(body.shell-resizing *) {
  cursor: col-resize !important;
  user-select: none !important;
}
.shell-resizer::after {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: -5px;
  right: -5px;
}
.shell-resizer:hover { background: rgba(99, 102, 241, 0.55); }

/* B 中栏：AI 对话（不可关闭） */
.shell-center {
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
}
/* 中栏子组件（AI 会话面）必须撑满整列：否则它会按内容收缩，
   真机实测过会话面只有 840px、列高 ~1080 → 底部空 240px。 */
.shell-center > * { flex: 1 1 auto; min-height: 0; }

/* 对话区宽度（用户 2026-09-25 定宽度来源，2026-09-28 定对齐口径）：
   - 上方**对话信息流**＝--shell-chat-content-width（可拖）
   - 下方**输入区**＝内容列宽 + 两侧留白（--chat-gutter），内缘与信息流列**严格对齐**。
     旧口径是 --shell-chat-composer-width＝信息流 + 80（"比例协调地稍宽"），
     用户两次反馈（先要左右对齐、再反馈被改窄）后改成严格对齐；该变量仍由
     workbench-layout 下发，但不再作为输入区的宽度上限。
   - **空白占位区不参与这条比例**（各算各的，由空态组件自己排版）
   注意三点：
   1) 目标是子组件元素，必须 :deep()；
   2) 滚动容器（.chat-scroll）必须**占满整列**，这样它的滚动条才贴第二栏右缘；
      限宽下沉到容器内的每条内容上（否则滚动条会跑到内容列与跳转轨中间）；
   3) 不要把 .ai-chat-body 整块限宽——它下面还有一层 overflow:hidden 的
      .chat-panel，会把输入卡的阴影裁掉。 */
.shell-center :deep(.chat-scroll) > * {
  max-width: var(--shell-chat-content-width, 940px);
  margin-left: auto;
  margin-right: auto;
}
.shell-center :deep(.chat-footer) {
  /* 上限＝内容列宽 + 两侧留白；容器（.chat-footer）自身再出同样一份 --chat-gutter 内边距，
     于是输入卡的内缘正好落在信息流列的边界上：上限生效时内缘 = 内容列宽，
     栏宽不足时内缘 = 栏宽 - 2×留白 —— 两种情况都对齐，且永远不会比信息流窄。 */
  max-width: calc(var(--shell-chat-content-width, 940px) + var(--chat-gutter, 16px) * 2);
  box-sizing: border-box;
  width: 100%;
  margin-left: auto;
  margin-right: auto;
  /* 输入卡下方必须留够阴影半径：.chat-panel 是 overflow:hidden 的裁剪盒，
     底部内边距只有 12px 时卡片阴影会在下边缘被切掉（真机实测 roomBottom=12）。 */
  padding-bottom: 28px;
}

/* C 右栏：工作台（可整体关闭） */
.shell-right {
  flex: 0 1 auto;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  /* 右栏与中栏同为白色主题（用户 2026-09-25）：全页只有左栏是中性灰 #f9fafb。 */
  background: #fff;
  border-left: 1px solid #ecedf0;
}

.shell-right-route { flex: 1 1 auto; min-width: 0; min-height: 0; overflow: auto; }
/* 该容器用 display:flex 做标签切换（见模板 :style），子面板必须显式撑满，
   否则工作台会按内容收缩（真机测量过：719px 容器里只占 545px，右侧空出 174px —— 就是"一大片空白"）。 */
.shell-right-route > * { flex: 1 1 auto; min-width: 0; }


/* 旧顶栏（.project-header / .header-content*）的样式已在三栏壳改造中删除：
   顶栏整块移除（D14），左栏顶部改用 .shell-left .header-left。 */

.header-left {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

/* 用户 2026-09-30：`.back-btn` 样式随「返回」按钮一并删除（左栏顶部不再有返回入口）。 */

/* 优锘 LOGO 已去掉（用户 2026-09-25）：原 .logo / .logo-img 规则随之删除 */
/* 项目选择器：**唯一参与收缩的顶栏元素**（用户 2026-09-25）。
   左栏拖窄时先压窄它，保证返回 / 收起左栏两个图标按钮始终可见、不被挤出栏外。
   注意：**不能加 overflow:hidden** —— 项目下拉（.project-menu）是它的绝对定位子元素，
   一旦这里裁切，菜单即使渲染出来也看不见（用户 2026-09-25 报的「切换项目点不开」就是这个原因）。
   收缩能力靠 min-width:0 就够，不需要 overflow。 */
.project-selector {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
}
.project-btn {
  height: 32px;
  width: 100%;
  min-width: 0;
  display: flex; align-items: center; gap: 6px;
  padding: 0 10px; border-radius: 9px;
  border: 1px solid #e9d5ff; background: #f5f3ff;
  box-shadow: 0 6px 18px rgba(109, 40, 217, 0.06);
  font-size: 13px; color: #4c1d95; cursor: pointer;
  max-width: 180px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease, background 0.16s ease, color 0.16s ease;
}
.project-btn:hover,
.project-btn.open {
  border-color: #c4b5fd;
  background: #ede9fe;
  box-shadow: 0 8px 20px rgba(109, 40, 217, 0.1);
  color: #4f46e5;
}

.project-btn-content {
  min-width: 0;
  display: flex;
  align-items: center;
}
.project-btn-label {
  overflow: hidden;
  color: #312e81;
  font-size: 13px;
  font-weight: 600;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.project-btn:hover .project-btn-label,
.project-btn.open .project-btn-label {
  color: #4338ca;
}
.shell-left--ontoplato {
  background: #f6f6f6;
}
.fusion-rail-title {
  flex: 0 0 auto;
  padding: 16px 20px 8px;
  margin: 0;
  color: #111827;
  font-size: 18px;
  font-weight: 600;
  line-height: 24px;
}
.shell-left--ontoplato .shell-menu {
  padding: 8px 10px;
}
.shell-left--ontoplato .shell-menu-row {
  min-height: 36px;
  border-radius: 8px;
}
.shell-left--ontoplato .shell-menu-row.active,
.shell-left--ontoplato .shell-menu-row.active .shell-menu-item {
  background: #e9e9e9;
  color: #111827;
}
.shell-left--ontoplato .shell-menu-row.active .shell-menu-item-icon {
  color: var(--color-accent);
}

.project-menu {
  position: absolute; top: 38px; left: 0;
  width: 256px; max-height: 390px; overflow-y: auto;
  background: #fff; border-radius: 10px;
  border: 1px solid #e5e7eb;
  box-shadow: 0 14px 36px rgba(15, 23, 42, 0.12);
  padding: 8px; z-index: 300;
  animation: menuSlideIn 0.18s cubic-bezier(0.4, 0, 0.2, 1);
}
@keyframes menuSlideIn {
  from { opacity: 0; transform: translateY(-6px); }
  to { opacity: 1; transform: translateY(0); }
}
/* 项目搜索：吸在菜单顶部，滚动项目列表时保持可见（用户 2026-09-25） */
.project-menu-search {
  position: sticky;
  top: -8px;
  z-index: 1;
  display: flex;
  align-items: center;
  gap: 6px;
  margin: -2px 0 6px;
  padding: 6px 8px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  background: #fff;
  color: #94a3b8;
}
.project-menu-search:focus-within { border-color: #c7d2fe; box-shadow: 0 0 0 3px rgba(99, 102, 241, .12); }
.project-menu-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  font: inherit;
  font-size: 13px;
  color: #334155;
}
.project-menu-search input::placeholder { color: #94a3b8; }
/* 用户 2026-09-30：项目切换下拉底部的两个动作（新建项目 / 导入本体迁移包）——
   与项目列表用一条**横向**分隔线隔开，图标 + 文案，hover 出浅底（无白底、无左侧竖条，符合平台规范）。 */
/* 用户 2026-09-30：两个动作**固定在项目下拉的底部** —— 项目列表滚动时它们不动。
   菜单本身是 `max-height + overflow-y:auto`（整体滚动），所以用 sticky 钉底：
   negative margin 抵消菜单 8px 内边距、实底背景盖住从下方滑过的列表项。 */
.project-menu-actions {
  position: sticky;
  bottom: -8px;
  z-index: 1;
  margin: 6px -8px -8px;
  padding: 6px 8px 8px;
  background: #fff;
  border-top: 1px solid #eef2f7;
  display: grid;
  gap: 2px;
}
.menu-action-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #475569;
  font-size: 12.5px;
  text-align: left;
  cursor: pointer;
}
.menu-action-item:hover { background: #f1f5f9; color: #4338ca; }
.project-menu-empty { padding: 12px 8px; color: #94a3b8; font-size: 12.5px; text-align: center; }
.menu-item {
  display: flex; align-items: center; gap: 8px;
  padding: 7px 9px; border-radius: 8px;
  font-size: 13px; color: #334155; cursor: pointer;
}
.menu-item:hover { background: #f1f5f9; }
.menu-item.active { background: #EEF2FF; color: #4F46E5; font-weight: 600; }
.menu-item.create { color: #4F46E5; }
.menu-divider { height: 1px; background: #e2e8f0; margin: 4px 0; }
.menu-project-main {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: 2px;
}
.menu-project-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu-project-meta {
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 400;
  line-height: 15px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.menu-item.active .menu-project-meta { color: #818cf8; }
.menu-star {
  font-size: 14px; cursor: pointer; color: #d1d5db;
  flex-shrink: 0; line-height: 1; transition: color 0.15s;
}
.menu-star:hover { color: #f59e0b; }
.menu-star.starred { color: #f59e0b; }
.menu-star.starred:hover { color: #d97706; }

/* 用户 2026-10-19：项目行尾的「导出」入口（从本体模型面板移到项目列表）。
   轻量图标按钮：平时低调、hover 出浅底主题色；导出中显示 loading。 */
.menu-project-export {
  flex: 0 0 auto;
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
  transition: background-color .15s ease, color .15s ease;
}
.menu-project-export:hover { background: #eef2ff; color: #4f46e5; }
.menu-project-export:focus-visible { outline: 2px solid #c7d2fe; outline-offset: 1px; }
.menu-project-export.is-exporting { color: #4f46e5; }
.menu-project-export .anticon { font-size: 13px; }
.menu-item.active .menu-project-export { color: #6366f1; }

/* 用户 2026-10-20：项目行尾的「后台任务进行中」转圈（迁移包导入后的规则编译）。
   与导出入口同尺寸，不抢视觉；任务结束后后端不再返回该标记，转圈自然消失。 */
.menu-project-task-spin {
  flex: 0 0 auto;
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  color: #6366f1;
  font-size: 13px;
}

/* 导出菜单里的"标题 + 一句说明"两行项（迁移包 / 行业模板）：与画布导出下拉同文案。 */
.menu-export-option { display: grid; gap: 2px; padding: 2px 0; }
.menu-export-option-title { font-size: 13px; color: #334155; line-height: 18px; }
.menu-export-option-hint { font-size: 11px; color: #94a3b8; line-height: 15px; }

/* .menu-mode-tag（透传模式标签）已随透传模式一并删除（2026-10-10）。 */

/* 旧顶栏中段/右侧的样式（.header-nav / .nav-item* / .header-right）已随顶栏移除删除：
   菜单改用 .shell-menu，底部入口改用 .rail-foot。 */

.header-icon-btn {
  width: 36px; height: 36px;
  display: flex; align-items: center; justify-content: center;
  border-radius: 8px; border: none; background: transparent;
  color: #64748b; cursor: pointer; position: relative;
}
.header-icon-btn:hover { background: #f1f5f9; color: #334155; }

/* 顶栏竖向分隔线：分隔项目级入口与系统级图标 */
.header-sep {
  width: 1px;
  height: 22px;
  flex: 0 0 1px;
  margin: 0 4px;
  background: #e2e8f0;
}

/* 项目级待办/质量入口：位于右侧通知图标左侧；
   几何圆角呼应右侧系统图标，紫色调背景区分“项目级”，带极简文字标签更醒目 */
.header-project-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 4px;
}

.project-governance-trigger {
  position: relative;
  height: 36px;
  min-width: 50px;
  padding: 0 7px;
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  border: 1px solid #e9d5ff;
  border-radius: 8px;
  background: #f5f3ff;
  color: #4c1d95;
  cursor: pointer;
  font-size: 15px;
  transition: background .16s ease, border-color .16s ease, color .16s ease, box-shadow .16s ease;
}

.project-governance-trigger:hover {
  background: #ede9fe;
  border-color: #c4b5fd;
  color: #4f46e5;
  box-shadow: 0 4px 10px rgba(109, 40, 217, 0.08);
}

/* 可发布徽标：右上角绿色小药丸（Ant 图标 + 文案，克制配色） */
.project-governance-trigger__publishable {
  position: absolute;
  top: -6px;
  right: -8px;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 15px;
  padding: 0 6px;
  border-radius: 999px;
  background: #16a34a;
  color: #ffffff;
  font-size: 10px;
  font-weight: 600;
  line-height: 15px;
  white-space: nowrap;
  box-shadow: 0 1px 3px rgba(22, 163, 74, .35);
}

.project-governance-trigger__publishable .anticon {
  font-size: 9px;
}

.project-governance-trigger__label {
  color: #4c1d95;
  font-size: 10px;
  font-weight: 500;
  line-height: 12px;
}

.project-governance-trigger:hover .project-governance-trigger__label {
  color: #4f46e5;
}

.project-governance-trigger__count {
  position: absolute;
  top: -5px;
  right: -6px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 2px solid #fff;
  border-radius: 8px;
  background: #ef4444;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
}

.icon-badge {
  position: absolute; top: 2px; right: 2px;
  min-width: 16px; height: 16px; padding: 0 4px;
  border-radius: 8px; background: #ef4444; color: #fff;
  font-size: 10px; line-height: 16px; text-align: center;
}

.notification-dropdown { position: relative; }

.notification-menu, .user-menu {
  position: absolute; top: 44px; right: 0;
  width: 360px; max-height: 480px;
  background: #fff; border-radius: 12px;
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.12);
  overflow: hidden; z-index: 200;
}
.user-menu { width: 200px; padding: 8px; }

.notification-menu-header {
  display: flex; justify-content: space-between; align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 10px;
}

.notification-menu-header .notification-filter { height: 28px; gap: 2px; padding: 2px; }
.notification-filter :deep(.segmented-tabs__item) { height: 24px; min-width: 0; padding: 0 7px; font-size: 12px; white-space: nowrap; }
.mini-link-btn { background: none; border: none; padding: 0; color: #4F46E5; font-size: 12px; cursor: pointer; white-space: nowrap; }

.notification-menu-list { min-height: 0; max-height: 216px; overflow-y: auto; }
.notification-menu-item {
  display: block; width: 100%; padding: 8px 16px;
  border: none; background: none; text-align: left;
  cursor: pointer; border-bottom: 1px solid #f1f5f9;
}
.notification-menu-item:hover { background: #f8fafc; }
.notification-menu-item.unread { background: #fafbff; }

.task-item-top, .task-item-bottom {
  display: flex; justify-content: space-between; align-items: center;
}
.notification-item-summary {
  margin-top: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: #64748b;
}
.notification-empty { padding: 32px 16px; text-align: center; font-size: 13px; color: #94a3b8; }
.notification-menu-footer { padding: 8px 16px; border-top: 1px solid #f1f5f9; text-align: center; }
.view-all-link { background: none; border: none; color: #4F46E5; font-size: 12px; cursor: pointer; }

.task-module { font-size: 12px; color: #7c3aed; }
.task-time { font-size: 11px; color: #94a3b8; }
.task-status-label { font-size: 11px; padding: 1px 6px; border-radius: 4px; }
.task-status-label.running { background: #dbeafe; color: #4F46E5; }
.task-status-label.failed { background: #fee2e2; color: #dc2626; }
.task-status-label.completed { background: #d1fae5; color: #059669; }
.task-status-label.queued { background: #f1f5f9; color: #64748b; }
.task-status-label.cancelled { background: #f1f5f9; color: #94a3b8; }
.task-progress-text { font-size: 11px; color: #64748b; }
.task-item-title { font-size: 13px; color: #1e293b; margin: 4px 0; }
.task-item-project { font-size: 11px; color: #94a3b8; margin-top: 2px; }

.user-menu-btn {
  /* 用户名整块可点（用户 2026-09-25）：占满所在容器（＝底部一行的剩余宽度），
     与任务中心/通知图标同一行；被挤窄时用户名省略、不换行。 */
  display: flex; align-items: center; gap: 6px;
  width: 100%; box-sizing: border-box;
  padding: 4px 6px; border-radius: 8px; border: none;
  background: transparent; cursor: pointer; text-align: left;
  min-width: 0;
}
.user-menu-btn:hover { background: #f1f5f9; }
.user-name {
  flex: 1 1 auto; min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-size: 13px; color: #334155;
}
.user-menu-chevron { flex: 0 0 auto; margin-left: auto; color: #94a3b8; }
.user-avatar {
  width: 28px; height: 28px; border-radius: 50%;
  background: #4F46E5; color: #fff;
  display: flex; align-items: center; justify-content: center;
  font-size: 13px; font-weight: 600;
}

/* 原来的整页 .main-content 已并入三栏壳右栏（.shell-right / .shell-right-route）。 */


.tpl-icon {
  width: 48px; height: 48px; border-radius: 12px;
  display: flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}
.tpl-info { flex: 1; min-width: 0; }
.tpl-name { font-size: 14px; font-weight: 600; color: #1e293b; }
.tpl-desc { font-size: 12px; color: #64748b; margin: 4px 0 6px; }
.tpl-tags { display: flex; gap: 6px; }
.tpl-tag {
  font-size: 11px; padding: 1px 8px; border-radius: 4px;
  background: #f1f5f9; color: #64748b;
}
.tpl-check {
  width: 22px; height: 22px; border-radius: 50%;
  background: #7c3aed; color: #fff;
  display: flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}
.tpl-preview-icon {
  width: 40px; height: 40px; border-radius: 10px;
  display: flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}
.tpl-preview-info { display: flex; flex-direction: column; }
.tpl-preview-name { font-size: 14px; font-weight: 600; color: #1e293b; }
.tpl-preview-tip { font-size: 12px; color: #94a3b8; margin-top: 2px; }

/* 「本体建模模式选择器」样式已随透传模式删除（2026-10-10）：模板里早已没有 .mode-selector 节点。 */

/* 引导完成提示条 */
.guide-completion-tip {
  position: fixed; right: 20px; top: 68px; z-index: 1990;
  display: flex; align-items: center; gap: 12px;
  padding: 10px 14px; border-radius: 10px;
  background: #1a1a2e; color: #e0e0e0;
  font-size: 13px; box-shadow: 0 10px 30px rgba(0,0,0,0.25);
}
.guide-completion-tip-close {
  padding: 4px 10px; border: none; border-radius: 6px;
  background: rgba(255,255,255,0.12); color: #c0c0d0;
  font-size: 12px; cursor: pointer;
}
.guide-completion-tip-close:hover { background: rgba(255,255,255,0.2); }
.guide-tip-enter-active, .guide-tip-leave-active { transition: opacity 0.25s ease, transform 0.25s ease; }
.guide-tip-enter-from, .guide-tip-leave-to { opacity: 0; transform: translateY(-6px); }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<!-- 「更多」下拉（数据源行）等 teleport 浮层的样式：必须放在**非 scoped** 的 style 里，
     scoped 会给选择器加 data-v 属性，而浮层挂在 body 上、拿不到组件的 data-v（用户 2026-09-25）。 -->






<style scoped>
/* 左栏收起态（用户 2026-09-25）三件事：① 顶部只留展开按钮；② 每个图标下给两个字；③ 底栏对齐修正。 */
.shell-left.collapsed .header-left .back-btn,
.shell-left.collapsed .header-left .project-selector {
  display: none;
}
.shell-left.collapsed .header-left {
  justify-content: center;
  padding: 8px 0;
}

/* 图标 + 两个字（竖排居中）；展开态不显示这行短标签 */
.shell-menu-label-short { display: none; }
.shell-left.collapsed .shell-menu-row {
  flex-direction: column;
  justify-content: center;
  gap: 2px;
  padding: 6px 0;
}
.shell-left.collapsed .shell-menu-label-short {
  display: block;
  font-size: 10px;
  line-height: 12px;
  color: #94a3b8;
}

/* 收起态底栏：通知图标与头像竖排居中，用户名与箭头不参与占位（否则会错位） */
.shell-left.collapsed .rail-foot {
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 8px 0;
}
.shell-left.collapsed .rail-foot-actions {
  flex-direction: column;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.shell-left.collapsed .notification-dropdown,
.shell-left.collapsed .user-menu-dropdown {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
}
.shell-left.collapsed .user-menu-btn {
  justify-content: center;
  padding: 0;
}
.shell-left.collapsed .user-name,
.shell-left.collapsed .user-menu-chevron {
  display: none;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 收起态修正（用户 2026-09-25）：文字要放在图标**下面**（不是右边），展开按钮要在左栏里水平居中。
   之前在 .shell-menu-row 上做 column 没用——真正的横排发生在按钮内部 .shell-menu-item。 */
.shell-left.collapsed .shell-menu-item {
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
}
.shell-left.collapsed .header-left {
  width: 100%;
  justify-content: center;
  align-items: center;
  padding: 8px 0;
}
.shell-left.collapsed .rail-collapse-btn {
  margin: 0 auto;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 收起态更窄（96 → 72）后，图标与两个字略放大更易读（用户 2026-09-25）。 */
.shell-left.collapsed .shell-menu-item-icon {
  width: 18px;
  height: 18px;
}
.shell-left.collapsed .shell-menu-label-short {
  font-size: 11px;
  line-height: 13px;
}

.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>



<style scoped>
/* 收起态「本体发布检查」角标（用户 2026-09-25）：与展开态右侧胶囊徽标同源同值，贴在图标右上角。
   展开态不显示它（有自己的胶囊）。绿点=可发布、红底数字=阻断待办数。 */
.shell-menu-icon-badge { display: none; }
.shell-left.collapsed .shell-menu-item { position: relative; }
.shell-left.collapsed .shell-menu-icon-badge {
  position: absolute;
  top: -3px;
  right: -3px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 8px;
  height: 8px;
  padding: 0 3px;
  border-radius: 999px;
  background: #16a34a;
  color: #fff;
  font-size: 9px;
  line-height: 1;
  box-sizing: content-box;
}
.shell-left.collapsed .shell-menu-icon-badge.is-danger { background: #dc2626; }
/* 只有绿点（可发布、无文字）时保持最小尺寸；有阻断数字时自动变成小胶囊，避免两位数字挤在一起 */
.shell-left.collapsed .shell-menu-icon-badge:empty {
  width: 8px;
  height: 8px;
  padding: 0;
}
.shell-left.collapsed .shell-menu-icon-badge:not(:empty) {
  min-height: 13px;
  padding: 0 4px;
  font-size: 10px;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 左栏顶部区域高度固定（用户 2026-09-25）：原来高度是内容撑出来的（min-height:auto），
   一旦里面少一个元素（项目选择器被隐藏、按钮变化等）就会塌矮，下面的菜单跟着上移。
   这里显式固定 48px 并给 min-height 兜底；展开/收起两态一致。 */
.shell-left .header-left {
  flex: 0 0 auto;
  height: 48px;
  min-height: 48px;
  box-sizing: border-box;
}
.shell-left.collapsed .header-left {
  height: 48px;
  min-height: 48px;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 插件项占位行（用户 2026-09-25）：与真实行同高，避免插件清单晚到时菜单高度跳变。
   展开态用一条浅灰骨架条模拟"图标 + 文字"的占位；收起态只占图标那点高度。 */
.shell-menu-row--placeholder {
  pointer-events: none;
  background: transparent;
}
.shell-menu-placeholder-bar {
  display: block;
  width: 72%;
  height: 12px;
  border-radius: 6px;
  background: #eef1f5;
}
.shell-left.collapsed .shell-menu-row--placeholder {
  flex-direction: column;
  padding: 6px 0;
}
.shell-left.collapsed .shell-menu-placeholder-bar {
  width: 18px;
  height: 18px;
  border-radius: 6px;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 用户 2026-09-25 反馈"上部分高度不固定、内容会被滚动起来"的无条件护栏：
   菜单区不参与滚动、也不被压缩（flex:0 0 auto + overflow:visible）。
   这样即使将来有内容晚到（插件项、会话列表、徽标等），也只是把它**下方**的区块往下推，
   顶部区域自身不会被滚出可视区、也不会变形。 */
.shell-left > .shell-menu {
  flex: 0 0 auto;
  overflow: visible;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>







<style scoped>
/* 用户 2026-09-29：菜单行标题后的统计徽章（极简、低对比，不与治理徽章抢视线）。 */
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>




<style scoped>
/* 用户 2026-09-29：统计徽章配色优化（原来灰底灰字"灰扑扑"）——
   数量用轻靛蓝、版本号用轻绿；低饱和底 + 同色系文字，保持极简但不再发灰。 */
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 消息弹层以左栏左边缘定位，宽度由视口限制，给标题和摘要留出阅读空间。 */
.rail-foot .notification-dropdown { position: static; }
.rail-foot .notification-menu {
  left: 8px;
  right: auto;
  width: min(360px, calc(100vw - 16px));
  max-height: 60vh;
  display: flex;
  flex-direction: column;
}
.rail-foot .notification-menu > :not(.notification-menu-list) { flex-shrink: 0; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>




<style scoped>
/* 用户 2026-09-30：用户菜单里「文件与回收站」用两行（主标题 + 副标题），
   以便一眼看出它和左侧「资料库」的区别（跨项目 + 含回收站）。 */
.rail-foot .menu-item--stacked { align-items: flex-start; }
.rail-foot .menu-item-copy { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.rail-foot .menu-item-copy small { font-size: 11px; line-height: 14px; color: #94a3b8; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：用户菜单的**分组标题**（AI 能力 / 项目 / 系统设置 / 我的）——
   小号灰字 + 左侧对齐，用来把 16 项收成 4 个语义块，不喧宾夺主（平台规范：无左侧竖条）。 */
.rail-foot .menu-group-title {
  padding: 8px 10px 4px;
  font-size: 11px;
  line-height: 14px;
  font-weight: 600;
  letter-spacing: .04em;
  color: #94a3b8;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 用户 2026-09-30：左栏**上半部分模块菜单行距稍微放大** ——
   2026-09-25 那次收紧到了 `gap: 2px` + 行内边距 `5px`，现在看偏挤，这里各加一点。 */
.shell-menu { gap: 4px; }
.shell-menu-row { padding: 6px 10px; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：用户菜单项变多（16 项 + 4 个组标题）后**超出可视高度、看不全** →
   给菜单加上限高与上下滚动（菜单锚在左下角、向上展开，所以限制高度后内部滚动即可）。
   滚动条做细、颜色淡，避免破坏极简观感；overscroll-behavior 防止滚动穿透到页面。 */
.rail-foot .user-menu {
  max-height: min(72vh, 620px);
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: #cbd5e1 transparent;
}
.rail-foot .user-menu::-webkit-scrollbar { width: 6px; }
.rail-foot .user-menu::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 3px; }
.rail-foot .user-menu::-webkit-scrollbar-track { background: transparent; }
/* 分组标题在滚动时吸顶，滚到中段也知道自己在哪一组 */
.rail-foot .user-menu .menu-group-title {
  position: sticky;
  top: 0;
  background: #fff;
  z-index: 1;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>



<style scoped>
/* 用户 2026-09-30：左栏顶部项目切换器三处调整 ——
   ①返回按钮去掉后**铺满**顶栏剩余宽度（原来随内容自适应，右边空着）；
   ②下拉箭头**固定在右侧**（原来紧跟项目名，名字长短会带着箭头跑）；
   ③项目图标由文件夹换成 ProjectOutlined（见模板）。 */
.header-left .project-selector {
  flex: 1 1 auto;
  min-width: 0;
}
.header-left .project-btn {
  width: 100%;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}
.header-left .project-btn-icon { flex: 0 0 auto; font-size: 15px; color: #64748b; }
.header-left .project-btn-content {
  flex: 1 1 auto;
  min-width: 0;
  text-align: left;
}
.header-left .project-btn-label {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 箭头不参与伸缩，永远贴在按钮右端 */
.header-left .project-btn-chevron { flex: 0 0 auto; margin-left: auto; color: #94a3b8; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：三栏边界的线按 deepseek-harness 的口径收敛 ——
   实测发现"灰带太宽"的真相是**两条 1px 贴在一起**：
   · 左边界：.shell-left 的 border-right(1px) + 分隔条(.shell-resizer, 1px)
   · 右边界：分隔条(1px) + .shell-right 的 border-left(1px)
   口径：左栏与对话区**靠底色区分、不要线**；右栏只保留**分隔条那一条最细的线**。 */
.shell-left { border-right: 0 !important; }
.shell-right { border-left: 0 !important; }
/* 分隔条本身保持 1px；颜色再淡一档，读起来就是一条 hairline（拖动热区由 ::after 承担，不占视觉宽度） */
.shell-resizer { background: #eef2f7 !important; }
.shell-resizer:hover, .shell-resizer:active { background: #c7d2fe !important; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 用户 2026-09-30："不选择项目"时左栏模块菜单**不可点**的视觉反馈（点击会弹一句提示）。 */
.shell-menu-row.is-disabled { opacity: .5; cursor: not-allowed; }
.shell-menu-row.is-disabled:hover { background: transparent; color: #334155; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：**左栏与对话区之间连一条 hairline 都不要** —— 靠底色（左栏 #f9fafb vs 对话区白）区分即可。
   分隔条本身仍在（拖动热区与光标照旧），只是把它的视觉底色设为透明；
   中↔右那条保留 1px hairline（用户口径：右栏只用最窄的线）。 */
.shell-left + .shell-resizer {
  background: transparent !important;
}
.shell-left + .shell-resizer:hover,
.shell-left + .shell-resizer:active {
  background: #c7d2fe !important;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 用户 2026-09-30：语言图标要落在**头像与通知图标之间**。
   底栏是靠 CSS `order` 排版的（.rail-foot-actions 通知 = order:2、头像 = order:1），
   新加的语言按钮没有 order 就会落到最左 —— 这里显式指定三段顺序：
   头像(1) → 语言(2) → 通知(3)。 */
.rail-foot .notification-dropdown.user-menu-dropdown { order: 1; }
/* 注意：语言按钮在 LanguageSwitcher 子组件内部，**必须用 :deep() 穿透 scoped** ——
   否则编译出的选择器是 `.rail-foot .language-switcher.is-icon[data-v-本组件]`，
   而该按钮带的是**子组件**的 scope id，规则永远匹配不上（实测一直不生效）。 */
.rail-foot :deep(.language-switcher.is-icon) { order: 2; margin-left: 6px; margin-right: 2px; }
.rail-foot .rail-foot-actions { order: 3; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：左栏各区字号统一到 DSH 口径（正文 13px / 次要 11-12px），避免各区大小不一。 */
.shell-menu-row { font-size: 13px; }
.shell-menu-label { font-size: 13px; }
.project-btn-label { font-size: 13px; }
.conv-item-title { font-size: 13px; }
.conv-item-time { font-size: 11px; }
.rail-foot .user-menu .menu-item { font-size: 13px; }
.rail-foot .menu-group-title { font-size: 11px; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 用户 2026-09-30：项目切换器要**一直延伸到收起左栏按钮旁边**，中间不留空档。
   根因：`.header-left { flex: 0 0 auto }` 只占内容宽，而 `.rail-collapse-btn { margin-left: auto }`
   把按钮推到最右 → 中间空出可见间隙。改为左侧占满剩余空间（切换器在其内 width:100%），
   并把顶栏那一行的间距收到 6px，视觉上就是"切换器贴着收起按钮"。 */
.header-left {
  flex: 1 1 auto;
  min-width: 0;
}
.header-left .project-selector { width: 100%; }
/* 收起按钮不再需要 auto 外边距（左侧已占满） */
.rail-collapse-btn { margin-left: 0; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30（第二次收紧）：项目切换器右缘与收起按钮之间仍有约 36px 空档。
   不再依赖测量，用**确定性约束**把这一段吃掉：左侧容器 gap 归零 + 切换器吃掉全部剩余空间 +
   收起按钮只保留 8px 外边距、自身不参与伸缩。 */
.header-left { gap: 0 !important; flex: 1 1 auto !important; min-width: 0 !important; }
.header-left .project-selector { flex: 1 1 auto !important; min-width: 0 !important; width: auto !important; }
.header-left .project-btn { width: 100% !important; }
.header-left .rail-collapse-btn,
.rail-collapse-btn { flex: 0 0 auto !important; margin-left: 8px !important; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30（修正上一轮的错误）：真正的问题**不是水平间距**（实测切换器右缘 216 与收起按钮左缘 224 只差 8px ✓），
   而是 `.header-left` 高度被撑到 **216px**、内容只有 32px → 上下各空 ~91px，看起来"中间一大块空的"。
   根因：`.shell-left` 是 **flex 列**，上一轮我给 `.header-left` 加的 `flex: 1 1 auto` 让它**纵向撑满**了。
   正解：列方向按内容高（`flex: 0 0 auto`），水平方向仍占满整行（`width: 100%`）；
   切换器 `flex: 1 1 auto` 吃掉剩余宽度，正好停在收起按钮左侧 8px 处。 */
.header-left {
  flex: 0 0 auto !important;
  width: 100% !important;
  min-width: 0 !important;
  min-height: 48px !important;   /* 与中栏标题行、右栏标签栏同高（三栏顶部对齐） */
  max-height: none !important;
  gap: 8px !important;
}
.header-left .project-selector {
  flex: 1 1 auto !important;
  min-width: 0 !important;
  width: auto !important;
}
.header-left .project-btn { width: 100% !important; }
.header-left .rail-collapse-btn { flex: 0 0 auto !important; margin-left: 0 !important; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30（第三次收口）：实测 `.project-selector` 宽 208px，但内部 `.project-btn` 只占 180px
   （`width: 100%` 未能吃掉剩余 28px），于是切换器右缘与收起按钮之间留下 36px 视觉空档。
   这里把 selector 改成 flex、让按钮以 `flex: 1 1 auto` 真正撑满 → 右缘正好停在收起按钮左侧 8px 处。 */
.header-left .project-selector {
  display: flex !important;
  align-items: center !important;
  padding: 0 !important;
}
.header-left .project-btn {
  flex: 1 1 auto !important;
  width: auto !important;
  min-width: 0 !important;
  max-width: none !important;
  box-sizing: border-box !important;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：修「滚动用户菜单时，吸顶组标题上方能透出滚动的字」。
   根因：菜单容器 `.user-menu { padding: 8px }` —— `position: sticky; top: 0` 是相对**滚动视口**吸附的，
   而容器顶部那 8px 内边距属于可滚动内容，标题吸顶后它就成了"透明缝"（左右两侧 8px 同理）。
   修法：① 容器去掉**顶部**内边距，把这段呼吸感交给吸顶标题自己；
        ② 吸顶标题用**负横向外边距**撑满容器左右内边距，左右也不再透；
        ③ 标题背景保持实白 + 提高 z-index + 1px 底部阴影兜住亚像素缝。 */
.rail-foot .user-menu {
  padding-top: 0;
  background: #fff;
}
.rail-foot .user-menu .menu-group-title {
  position: sticky;
  top: 0;
  z-index: 2;
  margin: 0 -8px;
  padding: 10px 16px 4px;
  background: #fff;
  box-shadow: 0 1px 0 #fff;
}
/* 第一组标题本该有的上边距已由上面的 padding-top 提供；分隔线也只横跨内容区即可 */
.rail-foot .user-menu .menu-divider { margin-left: 0; margin-right: 0; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30（两处收口）：
   ① 左栏**收起时彻底不显示**项目下拉区块 —— 原来文件前面已有 `display:none`，但后面更晚的收口规则
      （`.header-left .project-selector { flex: 1 1 auto !important; width: auto !important }`）把它顶掉了，
      所以收起后仍能看到那一条。这里在文件末尾以同等特异性 + !important 明确压过。
   ② 项目下拉里**吸顶的项目搜索框需要有上边距** —— 原写法是 `top: -8px`：为了盖住菜单 8px 内边距，
      结果搜索框被顶到菜单最上沿（视觉上没有上边距）。改成 `top: 0`（正常吸附在内容区顶部，
      天然比菜单上沿低 8px），再用**向上 8px 的白色阴影**盖住那条内边距缝 —— 既留出间距又不透内容。 */
.shell-left.collapsed .header-left .project-selector { display: none !important; }
.project-menu-search {
  top: 0;
  box-shadow: 0 -8px 0 0 #fff;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30 补：搜索框上的白影由 8px 加到 **12px** —— 实测吸附后间距是 9px（菜单 8px 内边距 + 搜索框自身 -2px 外边距），
   8px 阴影会留 1px 缝；加厚后完全覆盖（阴影只是视觉遮盖，不影响命中测试，故验证以截图为准）。 */
.project-menu-search { box-shadow: 0 -12px 0 0 #fff; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：收起左栏时**展开按钮要水平居中**。
   实测：收起态 `.header-left` 已是 `justify-content: center`，但展开按钮自身带
   `margin-right: 44px`（当年"返回按钮还在"时给它留的位置，返回按钮已删，只剩这个遗留）
   → 按钮中心 cx=14，而左栏中心 cx=36，**左偏 22px**。收起态把该边距清零即可居中；
   展开态仍保留该边距（它负责把按钮推到右侧）。 */
.shell-left.collapsed .header-left .rail-collapse-btn {
  margin: 0 !important;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 用户 2026-09-30：
   ①「不选择项目（先聊聊）」文案改短为「不选择项目」（模板已改）；
   ②「新建项目」要**更突出** —— 用主题强调色 + 半粗 + 浅强调底，在三个动作里一眼可辨（不喧宾夺主：不铺满实心）；
   ③头像菜单：**白色底色**，且**宽度与项目下拉一致（256px）**（原为 left/right:8px 的自适应宽 ≈244px）。 */
.project-menu-actions .menu-action-item--primary {
  color: #4f46e5;
  font-weight: 600;
  background: #eef2ff;
}
.project-menu-actions .menu-action-item--primary:hover {
  background: #e0e7ff;
  color: #4338ca;
}
.rail-foot .user-menu {
  left: 8px !important;
  right: auto !important;
  width: 256px !important;
  background: #fff !important;
  border: 1px solid #e5e7eb !important;
  border-radius: 10px !important;
  box-shadow: 0 14px 36px rgba(15, 23, 42, 0.12) !important;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：**左栏变窄时底部头像/语言切换被压缩变形** —— 修复。
   根因：`.rail-foot` 是一行 flex，用户入口是 `flex: 0 1 auto; min-width: 0`（**允许被压缩**），
   栏宽变小时浏览器先压头像那块，而头像默认没有 `flex-shrink: 0`，于是圆头像被挤成椭圆；
   语言图标那边又有一条后写的 `min-width: 44px`（对纯图标过宽），一起加剧了挤压。
   口径：**头像与图标是"不可压缩的定尺元素"**，要收缩只能收缩文字（用户名走省略号）。 */
.rail-foot .user-menu-btn { min-width: 0; }
.rail-foot .user-avatar {
  flex: 0 0 auto;            /* 关键：任何情况下都不压缩 */
  width: 28px;
  height: 28px;
  min-width: 28px;
  border-radius: 50%;        /* 保持正圆，不被拉成椭圆 */
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
/* 用户名是唯一允许收缩的部分：窄了走省略号，而不是把头像/箭头挤变形 */
.rail-foot .user-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rail-foot .user-menu-chevron { flex: 0 0 auto; }
/* 语言切换：图标态固定为正方形图标位，不再用 44px 的"带文字"宽度（收起/中间宽度下都会挤压相邻项） */
.rail-foot .language-switcher {
  flex: 0 0 auto;
  min-width: 28px;
}
/* 收起态（72px）：三项纵向排列，统一 32px 命中区，互不挤压 */
.shell-left.collapsed .rail-foot .user-menu-btn,
.shell-left.collapsed .rail-foot .header-icon-btn,
.shell-left.collapsed .rail-foot .language-switcher.is-icon {
  width: 32px;
  min-width: 32px;
  height: 32px;
  padding: 0;
  justify-content: center;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30 修正：上一步为了"统一 32px 命中区"，把语言切换也定了 28/32px 宽，
   结果把里面的**地球图标挤小了**（28px 放不下 15px 图标 + CN 标签）。正确口径：
   **只禁止压缩（flex: 0 0 auto），不限定宽度** —— 图标与标签各自保持原始尺寸，控件按内容自适应。
   收起态给它一个稳定的高（32px）即可，宽度仍走内容。 */
.rail-foot .language-switcher { flex: 0 0 auto; }
.shell-left.collapsed .rail-foot .language-switcher.is-icon {
  width: auto;
  min-width: 0;
  height: 32px;
  padding: 0 6px;
}
/* 明确保持图标原尺寸（15px），避免任何父级规则把它压小 */
.rail-foot .language-switcher svg { width: 18px; height: 18px; flex: 0 0 auto; }
/* 头像与通知按钮仍是定尺方形（这两项本来就是纯图标，不存在"图标被挤小"的问题） */
.shell-left.collapsed .rail-foot .user-menu-btn,
.shell-left.collapsed .rail-foot .header-icon-btn {
  width: 32px;
  min-width: 32px;
  height: 32px;
  padding: 0;
  justify-content: center;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 用户 2026-09-30：项目下拉底部动作区 —— **四行并作一行**（原为 4 个整行按钮，254×157px，用户反馈"太多"）。
   一行四格：图标在上、2 字短标签在下；完整说明在 `title`（悬停可见）。 */
.project-menu-actions {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  padding: 8px;
}
.project-menu-actions .menu-action-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  width: auto;
  min-width: 0;
  height: 46px;
  padding: 4px 2px;
  border-radius: 9px;
  font-size: 11px;
  line-height: 1.1;
  white-space: nowrap;
}
.project-menu-actions .menu-action-item .anticon,
.project-menu-actions .menu-action-item svg { font-size: 15px; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-09-30：项目下拉底部动作区 —— 三改。
   ① 「不选择项目」从行内大按钮改为**动作行上方一行不起眼的入口**（整行、左对齐、小字、悬停才显浅底）；
   ② 「新建」去掉整块底色强调（不再用 primary 实心/浅底），改为**只让图标用主题色**稍微突出；
   ③ 动作区随之从 4 列回到 **3 列**。 */
.project-menu-skip {
  /* 用户 2026-09-30 三改：①**不能是透明底**（原 transparent 让它在白底上"飘"着）⇒ 用浅面底；
     ②要与下方「新建/导入/管理」**紧贴**。 */
  background: #f6f7fb;
  /* 用户 2026-09-30 四改：真机实测（`actions.top - skip.bottom`）证明动作区视觉高度就是 **55px** ——
     写 40px 会与动作区**重叠 15px**。所以这里恢复 55px（这才是紧贴）。
     用户看到的"缝隙透出文字"另找原因（见下方 `.project-menu` 的底部留白）。 */
  bottom: 55px;
  /* 用户 2026-09-30 五改（真正的元凶）：`.project-menu` 有 `padding: 8px`，而**滚动内容会从 padding 区域后面透出来**
     （padding 是透明的）。这行原先写 `margin: 0` ⇒ 只有内容宽（240px），左右/下方的 8px 条带会把正在滚动的项目文字漏出来。
     与动作区同样用负外边距吃掉这 8px，让本行的浅面底铺满容器宽度。 */
  margin: 0 -8px;
  border-radius: 0;
  /* 用户 2026-09-30 修复：`.project-menu` 是 `max-height:390px + overflow-y:auto`，而底部动作区是**吸底**的；
     本行若留在正常流里会被 168 条项目列表顶到 y≈8800（视口外，用户根本看不到）。
     所以让它也吸底，位置正好贴在动作区（63px 高）之上，并给白底避免列表透出。 */
  position: sticky;
  z-index: 1;
  display: flex;
  align-items: center;
  gap: 6px;
  /* 用户 2026-09-30 五改收尾：这行是 `<button>`，默认 `width:auto` 会**按内容收缩**（实测 97px），
     所以宽度必须显式给；又因为 `margin: 0 -8px` 想向外扩 8px 吃掉容器的 padding，
     宽度要写成 `calc(100% + 16px)`（真机实测目标 ≈254px，与下方动作区同宽）。 */
  width: calc(100% + 16px);
  padding: 6px 10px;
  border: 0;
  border-radius: 8px;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.2;
  text-align: left;
  cursor: pointer;
}
.project-menu-skip:hover { background: #f8fafc; color: #64748b; }
.project-menu-skip .anticon { font-size: 13px; }

.project-menu-actions {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
/* 「新建」：无底色、无描边；只让图标带主题色，视觉上"稍微突出" */
.project-menu-actions .menu-action-item--primary {
  background: transparent;
  border-color: transparent;
  color: #334155;
  /* 用户 2026-09-30：「新建」**不再加粗**，与「导入 / 管理」一致。
     必须写在**最后生效**的这条规则里，前面那条 font-weight:600 才压得住。 */
  font-weight: 400;
}
.project-menu-actions .menu-action-item--primary:hover { background: #f8fafc; }
.project-menu-actions .menu-action-item--primary .anticon { color: #4f46e5; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>





<style scoped>
/* 用户 2026-10-09：**左栏底部的语言切换图标不允许被缩小**。
   实测（窄栏 236px）：`.rail-foot .language-switcher` 的计算 flex 是 `0 1 auto`（可收缩），
   于是地球 SVG 被压到 **15.3px**（正常 18px），语言简称也被挤。
   这里把它与内部元素设为不可收缩，并锁死图标 18×18。 */
.rail-foot .language-switcher,
.rail-foot .language-switcher.is-icon {
  flex: 0 0 auto;
  min-width: 28px;
}
.rail-foot .language-switcher svg {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
}
.rail-foot .language-switcher .language-switcher-code {
  flex: 0 0 auto;
  white-space: nowrap;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>

<style scoped>
/* 用户 2026-10-09（修正）：语言切换是**子组件**，父组件 scoped 样式要命中它必须用 :deep()，
   上一版直接写 `.rail-foot .language-switcher` 没生效（实测 svg 仍被压到 15.3px）。 */
.rail-foot :deep(.language-switcher),
.rail-foot :deep(.language-switcher.is-icon) {
  flex: 0 0 auto;
  min-width: 28px;
}
.rail-foot :deep(.language-switcher svg) {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
}
.rail-foot :deep(.language-switcher .language-switcher-code) {
  flex: 0 0 auto;
  white-space: nowrap;
}
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>


<style scoped>
/* 2026-10-19：**一个项目都没有的新用户**打开左上角项目下拉时，不再出现"空搜索框 +
   没有匹配的项目"这种像坏掉的空壳。改为一屏欢迎卡：柔和靛蓝标记 + 一句话 + 新建/导入两个
   主动作 + 管理入口。口径：极简、有设计感；禁止左侧竖条，强调只用底色/圆角/图标/层级。 */
.project-menu.is-welcome {
  width: 300px;
  max-height: none;
  padding: 16px;
  border-radius: 14px;
  border-color: #e8eaf5;
  box-shadow: 0 22px 48px rgba(30, 41, 59, .16);
}
.project-welcome {
  display: grid;
  justify-items: center;
  gap: 10px;
  padding: 2px 2px 0;
  text-align: center;
}
.project-welcome-mark {
  position: relative;
  width: 56px;
  height: 56px;
  margin: 4px 0 2px;
  display: grid;
  place-items: center;
  border-radius: 18px;
  color: #4f46e5;
  font-size: 24px;
  background: linear-gradient(145deg, #f5f3ff 0%, #eef2ff 58%, #e0e7ff 100%);
  box-shadow: inset 0 0 0 1px rgba(99, 102, 241, .14), 0 10px 24px rgba(79, 70, 229, .14);
}
.project-welcome-mark::after {
  content: '';
  position: absolute;
  inset: -7px;
  border-radius: 24px;
  border: 1px solid rgba(99, 102, 241, .08);
}
.project-welcome-title {
  color: #1e293b;
  font-size: 15px;
  font-weight: 680;
  letter-spacing: .01em;
}
.project-welcome-copy {
  max-width: 240px;
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.7;
}
.project-welcome-actions {
  display: grid;
  gap: 8px;
  width: 100%;
  margin-top: 2px;
}
.project-welcome-primary,
.project-welcome-secondary {
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  padding: 0 14px;
  border-radius: 10px;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color .16s ease, border-color .16s ease, color .16s ease, transform .16s ease, box-shadow .16s ease;
}
.project-welcome-primary {
  border: 1px solid #4f46e5;
  background: #4f46e5;
  color: #fff;
  box-shadow: 0 8px 18px rgba(79, 70, 229, .22);
}
.project-welcome-primary:hover {
  border-color: #4338ca;
  background: #4338ca;
  transform: translateY(-1px);
}
.project-welcome-secondary {
  border: 1px solid #e2e8f0;
  background: #fff;
  color: #475569;
}
.project-welcome-secondary:hover {
  border-color: #c7d2fe;
  background: #f8f9ff;
  color: #4338ca;
}
.project-welcome-manage {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 1px;
  padding: 4px 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.2;
  cursor: pointer;
  transition: background-color .16s ease, color .16s ease;
}
.project-welcome-manage:hover {
  background: #f5f7ff;
  color: #4f46e5;
}

/* 有项目但搜索无结果：从一行灰字改成"图标 + 标题 + 清除搜索"的轻量空态。 */
.project-menu-empty {
  display: grid;
  justify-items: center;
  gap: 6px;
  padding: 22px 8px 18px;
}
.project-menu-empty-icon {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: #f5f7fb;
  color: #94a3b8;
  font-size: 15px;
}
.project-menu-empty strong {
  color: #64748b;
  font-size: 12.5px;
  font-weight: 600;
}
.project-menu-empty-clear {
  padding: 2px 7px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #4f46e5;
  font-size: 11.5px;
  cursor: pointer;
}
.project-menu-empty-clear:hover { background: #eef2ff; }
.embedded-chat {
  position: absolute;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  background: #fff;
}
.embedded-chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--color-border, #e5e7eb);
}
.embedded-chat-head button {
  border: 1px solid var(--color-border, #e5e7eb);
  background: #fff;
  border-radius: 8px;
  padding: 4px 10px;
  cursor: pointer;
}
.embedded-chat-frame { flex: 1; border: 0; width: 100%; }
</style>
