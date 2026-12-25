<script setup>
import { canOpenSourceTableEditor } from './sourceTableCapabilities.js'
import { createUuid } from '@/utils/uuid.js'
import { browserStorage as localStorage } from '@/utils/browserStorage.js'
import { computed, h, inject, nextTick, onMounted, onUnmounted, reactive, ref, shallowReactive, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal, notification } from 'ant-design-vue'
import { DeleteOutlined, LeftOutlined, PlusOutlined, RightOutlined, UndoOutlined } from '@ant-design/icons-vue'
import WorkbenchOntologyGraph from './WorkbenchOntologyGraph.vue'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { useDataAccessStore } from '@/stores/data-access'
import { useQualityRunStore } from '@/stores/qualityRun.js'
import { isExactQualityRunReport } from '@/stores/qualityRunModel.js'
import { DATA_QUALITY_ASSESSMENT_ENABLED, DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE } from '@/utils/dataQualityAssessment.js'
import { useOntologyStore } from '@/stores/ontology'
import { useProjectStore } from '@/stores/project'
import { useAuthzStore } from '@/stores/authz'
import { useUserStore } from '@/stores/user'
// 右栏窗口/面板宿主（用户 2026-10-10 十三次反馈）：画布「去看关系图谱」要把右栏切到「本体模型」面板，
// 「放到最大」直接用平台已有的「占满页面」，不再自建一套藏面板的逻辑。
import { useWorkbenchLayoutStore } from '@/stores/workbench-layout'
import { createWorkbenchRefreshOrchestrator } from '@/utils/businessRefresh.js'
// 用户 2026-10-19：项目数据刷新中枢 —— 业务刷新事件按域换算成「只刷哪几棵树/列表」，
// 跨面板（如资料库上传）用显式脏域通知，不再整包重载、也不在切会话时刷新。
import {
  PROJECT_DATA_DOMAIN,
  resolveProjectDataBusinessDomains,
  subscribeProjectDataRefresh,
} from '@/utils/projectDataRefresh.js'
import {
  buildDatasourceDeletionImpactLines,
  buildOntologyDeletionImpactLines,
  confirmDatasourceDelete,
  confirmOntologyDelete,
  formatImpactBytes,
} from '@/utils/ontologyDeleteConfirm.js'
import { createLatestRequestCoordinator, createTrailingRefreshCoordinator } from '@/utils/trailingRefreshCoordinator.js'
import { selectLatestOntologyModel } from '@/utils/ontologyModelSelection.js'
import {
  markFirstPublishPromptHandled,
} from './firstPublishPrompt.js'
import { decodeCsvBytes } from '@/utils/csvTextDecoder.js'
import api from '@/api'
import {
  normalizeEntryContextId,
  resolveOntologyClassLocator,
  resolveOntologyEntryWorkbenchView,
} from '@/utils/ssoOntologyModeling.js'
import { useOntologyOperations } from '@/views/ontology-modeling/composables/useOntologyOperations'
import { useVersionManagement } from '@/views/ontology-modeling/composables/useVersionManagement'
import WorkbenchGovernanceModal from './WorkbenchGovernanceModal.vue'
import WorkbenchVersionDiffCanvas from './WorkbenchVersionDiffCanvas.vue'
import IdentityMigrationReview from './IdentityMigrationReview.vue'
import { releaseCheckPhase, mustFixFindings, phaseLabels } from './releaseCheckState.js'
import WorkbenchReleaseWaiverModal from './WorkbenchReleaseWaiverModal.vue'
// `WorkbenchCoverageModal` / `WorkbenchMappingCoverageModal` 已于 2026-10-14 按用户要求删除（入口改跳发布检查）
import WorkbenchQualityCenterModal from './WorkbenchQualityCenterModal.vue'
import WorkbenchFileOnboardingModal from './WorkbenchFileOnboardingModal.vue'
import WorkbenchSourceTableEditModal from './WorkbenchSourceTableEditModal.vue'
import WorkbenchRowScopeModal from './WorkbenchRowScopeModal.vue'
import {
  consumeOnboardingTask,
  pendingOnboardingTask,
} from './pipelineTaskState'
import WorkbenchOntologyIssuesModal from './WorkbenchOntologyIssuesModal.vue'
import WorkbenchGovernanceTodoCenter from './WorkbenchGovernanceTodoCenter.vue'
import WorkbenchFirstPublishModal from './WorkbenchFirstPublishModal.vue'
import WorkbenchChangeTodoCenter from './WorkbenchChangeTodoCenter.vue'
import WorkbenchQualityReportHistoryModal from './WorkbenchQualityReportHistoryModal.vue'
import WorkbenchOntologyDataPreviewDrawer from './WorkbenchOntologyDataPreviewDrawer.vue'
import WorkbenchSourceDataPreviewDrawer from './WorkbenchSourceDataPreviewDrawer.vue'
import WorkbenchSourceChangeDetailDrawer from './WorkbenchSourceChangeDetailDrawer.vue'
import WorkbenchSourceChangePolicyDrawer from './WorkbenchSourceChangePolicyDrawer.vue'
import WorkbenchDatasourceModal from './WorkbenchDatasourceModal.vue'
import WorkbenchSqlDatasetModal from './WorkbenchSqlDatasetModal.vue'
import WorkbenchApiSyncPolicyModal from './WorkbenchApiSyncPolicyModal.vue'
import WorkbenchEditDrawer from './WorkbenchEditDrawer.vue'
import WorkbenchAttributeEditModal from './WorkbenchAttributeEditModal.vue'
import WorkbenchModelingScopeDrawer from './WorkbenchModelingScopeDrawer.vue'
import WorkbenchModelingScopeQuickEdit from './WorkbenchModelingScopeQuickEdit.vue'
import {
  buildAttributeContractPayload,
  buildWorkbenchAttributePayload,
  canonicalAttributeDataType,
  clearIncompatibleConstraints,
  hydrateAttributeContractForm,
  validateAttributeContractForm,
} from './attributeContractForm.js'
import {
  extractHarnessToolResult,
  extractHarnessToolResultForMessage,
  normalizeAttributeContractSuggestionResult,
  waitForHarnessToolResult,
  workbenchSectionItemCount,
} from './workbenchHarnessResults.js'
import WorkbenchFileDatasourceUploadModal from './WorkbenchFileDatasourceUploadModal.vue'
import FileIntakePlanModal from './FileIntakePlanModal.vue'
import { onFileIntakePlanRequest } from '@/utils/fileIntakePlanBus.js'
import WorkbenchApiOnboardingModal from './WorkbenchApiOnboardingModal.vue'
import WorkbenchStructureRecognitionModal from './WorkbenchStructureRecognitionModal.vue'
import WorkbenchModelLibraryImportModal from './WorkbenchModelLibraryImportModal.vue'
import WorkbenchManualModelingWorkbench from './WorkbenchManualModelingWorkbench.vue'
import ManualModelingCanvasPrototypeV3 from './canvas-prototype/ManualModelingCanvasPrototypeV3.vue'
import WorkbenchQuickTableMappingModal from './WorkbenchQuickTableMappingModal.vue'
import WorkbenchResourceSidebar from './WorkbenchResourceSidebar.vue'
// 用户 2026-09-30：数据来源模块的 TAB 用平台共享分段组件（布局规范第 2 条）。
import WorkbenchSegmentedTabs from './components/WorkbenchSegmentedTabs.vue'
import WorkbenchResourceDetailPanel from './WorkbenchResourceDetailPanel.vue'
import ScheduledTaskEditorDrawer from '@/components/scheduled-tasks/ScheduledTaskEditorDrawer.vue'
import WorkbenchSkeleton from './WorkbenchSkeleton.vue'
import WorkbenchModuleToolbar from './components/WorkbenchModuleToolbar.vue'
import KnowledgeExtractionEntryModal from './WorkbenchKnowledgeExtractionEntryModal.vue'
import SemanticGraph2D from '@/components/SemanticGraph2D.vue'
import { handleKnowledgeExtractionWorkbenchStart } from '@/utils/knowledgeExtractionWorkbench'
import { deleteKnowledgeAssets } from './knowledgeAssetBatchDelete'
import {
  defaultLeftPanelState,
  governanceModalTabs as baseGovernanceModalTabs,
  analyticsSemanticTypeOptions,
  knowledgeGroupInspectorTabs,
  inspectorTabs,
  knowledgeInspectorTabs,
  ontologyObjectInspectorTabs,
  objectAttributeColumns,
  resolveLeftPanelTrackWidth,
  resourceNavigationGroups,
  resourceNavigationItems,
  resourceTabs,
  resolveResourceNavigationItem,
  transitionLeftPanelState,
} from './workbenchConfig'
import { buildMappingCoverageReport, buildOntologyAttributeNodes, buildOntologyObjectTree } from './workbenchTreeBuilders'
import {
  buildRelationGroupKey,
  buildRelationKey,
  buildSourceFieldKey,
  resolveOntologyDomainColor,
  uniqueNonEmptyStrings,
} from './workbenchUtils'
import { summarizeWorkbenchChanges } from './workbenchChangeState'
import { changeTypeLabel } from './workbenchChangeLabels'
import { normalizeChangeStatus } from './changePresentation'
import { projectSourceTreeChanges } from './sourceTreeChanges.js'
import {
  ontologyClassMatches,
  ontologyMappingTargetMatches,
  resolveOntologyAttributeKey,
} from './workbenchMappingUtils'
import { createWorkbenchDrawerSectionBuilder } from './workbenchDrawerSectionBuilder'
import { createWorkbenchDatasourceActions } from './workbenchDatasourceActions'
import { buildWorkbenchModelingReportPanelData } from './workbenchModelingReportBuilder'
import { buildProjectWideAiExecutionContext } from './workbenchMappingActions'
import { saveManualFieldMappingDraft } from './manualFieldMappingDraft.js'
import { createWorkbenchResourceBuilders } from './workbenchResourceBuilders'
import { createWorkbenchGraphInteractions } from './workbenchGraphInteractions'
import { createWorkbenchOntologyTreeActions } from './workbenchOntologyTreeActions'
import { useWorkbenchOntologyLocks } from './useWorkbenchOntologyLocks.js'
import { resolveOntologyLockTarget, buildOntologyLockRows } from './workbenchOntologyLocks.js'
import WorkbenchOntologyLockModal from './WorkbenchOntologyLockModal.vue'
import WorkbenchModelingReportModal from './WorkbenchModelingReportModal.vue'
import { createWorkbenchTreeDisplay } from './workbenchTreeDisplay'
import { createWorkbenchTreeNavigation } from './workbenchTreeNavigation'
import { applyModelingScopeUpdate, mergeModelingScope } from './modelingScopeState.js'
import { locateScopeConflictResource } from './modelingScopeConflictActions.js'
import { attributeEditorWritePolicy } from './systemIdentityEditor.js'
import { hasLocatableValidationFindingTarget } from './releaseValidationPresentation.js'
import { relationshipDiagnosticOutcome, relationshipSampleMatchedCount, relationshipValidationKeys } from './workbenchRelationshipDiagnostics.js'
import { pollRelationshipValidation } from '@/views/ontology-modeling/relationshipValidation.js'
import { changeTodoOpenRequest, consumeChangeTodosOnOpen, consumeManualCheckOnOpen, governanceTodoSummary, loadGovernanceTodos as loadGovernanceTodosShared, manualCheckOpenRequest, publishCheckActivity, qualityFindingCountsByDatasource, refreshQualityFindingBadge } from './governanceTodoState.js'
import { railOntologyVersions, rememberOntologyVersion, rememberOntologyRollback } from './railCountsState.js'
import { describeOntologyRollback } from './ontologyRollbackState.js'
import { governanceTodoFindingTargets } from './governanceTodoIdentity.js'
import { applyGovernanceTodoDisposition } from './governanceTodoDisposition.js'
// 身份就绪（主键候选）的会话缓存：批量「全部采纳」要读它拿到"全量扫描证明唯一且非空"的那批表，
// 并在采用成功后同步标成"已声明"（否则树徽标还会把它们算成"候选待采用"）。
import { getIdentityScanResult, markIdentityTableDeclared, setIdentityScanResult } from './workbenchIdentityReadinessState.js'
// A 案第 2 步：属性弹框里的「对象身份」与对象弹框共用同一份纯逻辑 + 面板组件。
import {
  buildClassUpdatePayloadOf,
  cloneIdentityValue,
} from '@/views/ontology-modeling/components/objectIdentityShared.js'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const ontologyStore = useOntologyStore()
const aiRuntimeStore = useAiRuntimeStore()
const workbenchLayoutStore = useWorkbenchLayoutStore()
const dataAccessStore = useDataAccessStore()
const qualityRunStore = useQualityRunStore()
const authzStore = useAuthzStore()
const userStore = useUserStore()

const projectId = computed(() => Number(route.params.projectId || projectStore.currentProjectId || 0))
const projectPublishCheckBusy = computed(() => publishCheckActivity.value.projectId === projectId.value
  && publishCheckActivity.value.active === true)
const isModelingCanvasPage = computed(() => route.name === 'project-modeling-canvas')
const datasourceActionContext = computed(() => ({
  canManage: Boolean(
    authzStore.currentUser?.is_superuser
    || authzStore.isProjectMember(projectId.value)
  ),
  sourceChangePolicy: dataAccessStore.sourceChangePolicy || {},
}))
const currentRouteName = computed(() => String(route.name || ''))
const currentRoutePath = computed(() => route.fullPath)
const { updateAttribute, createAttribute, deleteAttribute } = useOntologyOperations(projectId, computed(() => currentOntologyId.value), ontologyStore)
const {
  versionHistory: workbenchVersionHistory,
  restoreHistory: workbenchRestoreHistory,
  latestRollback: workbenchLatestRollback,
  releaseCandidates: workbenchReleaseCandidates,
  lifecycleSummary: workbenchLifecycleSummary,
  lifecycleError: workbenchLifecycleError,
  loadingVersionHistory: workbenchGovernanceLoading,
  fetchVersionHistory: fetchWorkbenchVersionHistory,
  refreshCandidates: refreshWorkbenchCandidates,
  createReleaseCandidate: createWorkbenchReleaseCandidate,
  compareVersions: compareWorkbenchVersions,
  rollbackVersion: rollbackWorkbenchVersion,
  validationSnapshots: workbenchValidationSnapshots,
  activeValidationSnapshot: workbenchActiveValidationSnapshot,
  validationFindings: workbenchValidationFindings,
  validationFindingsByCandidate: workbenchValidationFindingsByCandidate,
  validationLoadingByCandidate: workbenchValidationLoadingByCandidate,
  validationErrorsByCandidate: workbenchValidationErrorsByCandidate,
  validationLoading: workbenchValidationLoading,
  validationError: workbenchValidationError,
  loadValidationReport: loadWorkbenchValidationReport,
  loadCandidateValidationFindings: loadWorkbenchCandidateFindings,
  refreshCandidateValidation: refreshWorkbenchCandidateValidation,
  createReleaseWaiver: createWorkbenchReleaseWaiver,
} = useVersionManagement(projectId, computed(() => currentOntologyId.value), ontologyStore)

// 治理弹框切 TAB 时 openGovernanceModal 与 governanceTab watcher 都会触发版本历史加载，
// 且每次都并发请求 versions / release-candidates / lifecycle-summary 三个接口。
// 这里按“项目:本体”缓存并合并并发请求：同一弹框会话内只加载一次，切 TAB 即时展示；
// 弹框关闭后缓存失效，下次打开重新拉取；retry 与数据变更后的刷新仍走强制加载。
let workbenchVersionHistoryCacheKey = ''
let workbenchVersionHistoryInflight = null
function fetchWorkbenchVersionHistoryCached(options = {}) {
  const pid = Number(projectId.value || 0)
  const ontologyId = Number(currentOntologyId.value || 0)
  const cacheKey = `${pid}:${ontologyId}`
  if (!options.force && pid && ontologyId && workbenchVersionHistoryCacheKey === cacheKey) {
    return Promise.resolve()
  }
  if (workbenchVersionHistoryInflight?.key === cacheKey) {
    return workbenchVersionHistoryInflight.promise
  }
  const promise = (async () => {
    try {
      await fetchWorkbenchVersionHistory()
      workbenchVersionHistoryCacheKey = cacheKey
    } finally {
      workbenchVersionHistoryInflight = null
    }
  })()
  workbenchVersionHistoryInflight = { key: cacheKey, promise }
  return promise
}

// 变更记录同样在“草稿”TAB 上被反复请求，按项目做弹框会话级缓存
let workbenchChangesCacheKey = ''
let workbenchChangesInflight = null
function loadWorkbenchChangesCached(options = {}) {
  const pid = Number(projectId.value || 0)
  if (!options.force && pid && workbenchChangesCacheKey === String(pid)) return Promise.resolve()
  if (workbenchChangesInflight?.key === String(pid)) return workbenchChangesInflight.promise
  const promise = (async () => {
    try {
      await loadWorkbenchChanges(pid)
      workbenchChangesCacheKey = String(pid)
    } finally {
      workbenchChangesInflight = null
    }
  })()
  workbenchChangesInflight = { key: String(pid), promise }
  return promise
}

// 用户 2026-09-25：默认宽度 320 → 260，左树不需要那么宽，把空间让给画布
// （仍是可拖拽的，最小值见 SHELL_LEFT_MIN=200；右栏窄时画布会自动占满剩余宽度）。
// 用户 2026-10-09：260 → 236（树内容约需 230px；原 260 让树右侧空出一大块，用户反馈「与右侧间距太宽」）。
const leftWidth = ref(236)
const aiWidth = ref(500)
const aiPanelPosition = ref(
  (typeof localStorage !== 'undefined' && localStorage.getItem('ai_panel_position') === 'left') ? 'left' : 'right'
)
watch(aiPanelPosition, (val) => {
  try { localStorage.setItem('ai_panel_position', val) } catch { /* noop */ }
})
const leftPanelState = reactive({ ...defaultLeftPanelState })
// 模块导航条（activity-bar）已删除 → 不再需要 leftNavigationCompact。
const leftResourcePaneVisible = computed(() => leftPanelState.resourcePaneVisible)

const leftPanelTrackWidth = computed(() => (
  // 数据来源/知识资产模块且一条都没有（用户 2026-09-25）：不显示左树，画布直接占满整幅，
  // 空态改由画布里的能力卡承担（见 WorkbenchEmptyGuide）。
  workbenchModuleEmptyPage.value
    ? 0
    : resolveLeftPanelTrackWidth(leftPanelState, leftWidth.value)
))
// 用户 2026-10-10：**「本体发布」合并为一个宿主弹框 + 两个顶级 TAB**
// （check＝发布检查 / version＝版本与发布）。原先这是两个独立弹框，且「版本与发布」没有任何主入口，
// 结果本弹框里的"请在「版本与变更」中确认后发布"点了没反应。现在宿主的开关就是下面这个
// governanceTodoCenterOpen，顶级 TAB 由 governanceTopTab 决定；版本内容以 embedded 方式挂在 #version-panel 插槽里。
const governanceTodoCenterOpen = ref(false)
const governanceTopTab = ref('check')
// 弹框关闭后失效会话级缓存，下次打开重新拉取最新状态
watch(governanceTodoCenterOpen, open => {
  if (!open) {
    workbenchVersionHistoryCacheKey = ''
    workbenchVersionHistoryInflight = null
    workbenchChangesCacheKey = ''
    workbenchChangesInflight = null
  }
})
const versionDiffCanvasOpen = ref(false)
const versionDiffCanvasLoading = ref(false)
const versionDiffCanvasData = ref({ diff: null, draftGraph: {}, targetGraph: {}, targetLabel: '' })
const identityReviewCandidate = ref(0)
const identityReviewOpen = ref(false)
const waiverModalOpen = ref(false)
const selectedValidationCandidate = ref(null)
const validationWaiverSubmitting = ref(false)
const ontologyIssuesModalOpen = ref(false)
// `coverageModalOpen` / `mappingCoverageModalOpen` 随两个明细弹框一起删除（2026-10-14）
// 手动建模工作台弹框：**两条专用入口**（2026-10-13 用户拍板 A 案）
//   · mode='prefill' →「按数据来源铺本体」（表→对象、列→属性、外键→关系，复核后一次写入）
//   · mode='mapping' →「批量字段映射」（字段→属性的批量精修，从属性弹框/画布「补映射」深链进入）
// 对象/属性/关系/业务域的手动编辑统一归**手动建模画布**（`manualModelingCanvasOpen`）。
const directMappingModalOpen = ref(false)
const directMappingTarget = ref(null)
const manualWorkbenchMode = ref('prefill')
// 打开时直接跳到指定步骤（2=字段映射），并预选目标属性
const manualModelingInitialStep = ref(0)
const manualModelingInitialFieldMappingTarget = ref(null)
// ── 资源树「表 → 本体对象」一键映射（用户 2026-09-29）─────────────────────
// 表行右键 / 批量条进入：多选用 Ctrl(⌘)/Shift 点击表名累积，支持跨数据来源。
// 只存最小事实（key + 数据来源 + 表名），节点在刷新后可能重建，展示前按 key 回查当前树。
const sourceTableSelection = ref([])
const quickTableMappingOpen = ref(false)
const quickTableMappingSelections = ref([])
const sourceTableSelectionKeys = computed(() => sourceTableSelection.value.map(item => item.key))
// 手动建模画布（用户 2026-09-29）：散点框选 + 拖进对象桶；落库复用 1:1 直映链路
const manualModelingCanvasOpen = ref(false)
// 逐批建模（walkthrough）：从正式画布切到批次工作台；当前复用 v3 原型组件
const modelingWalkthroughOpen = ref(false)
// 待办中心「发布本体版本」动作（复用画布工具栏的同一发布流程）
// A cached workbench report describes the last check. The server validates the exact revision on publish.
const todoCanPublish = computed(() => Boolean(currentOntologyId.value && governancePermissions.value?.canPublish
  && governancePermissions.value?.canConfirm && governancePermissions.value?.canEdit))
const publishDisabledReason = computed(() => todoCanPublish.value ? '' : t('请先选择本体并确认当前账号有发布权限'))

// ── 治理待办问题索引：按 对象/属性/关系 聚合未处理待办，供详情浮框与图谱标记复用 ──
const governanceIssueIndex = computed(() => {
  const byObject = {}
  const byAttribute = {}
  const byRelation = {}
  const append = (bucket, key, entry) => {
    if (!key) return
    if (!bucket[key]) bucket[key] = []
    bucket[key].push(entry)
  }
  for (const item of governanceTodoSummary.value.items || []) {
    if (item.ignored) continue
    const locator = item.locator || {}
    const objectKey = String(locator.ontology_object_key || '').trim()
    const attributeKey = String(locator.attribute_key || '').trim()
    const entry = {
      todoKey: item.todo_key || '',
      title: item.title || '',
      detail: item.detail || '',
      suggestion: item.suggestion || '',
      blocking: Boolean(item.blocking),
      group: item.group || '',
      objectKey,
      attributeKey,
      relationKey: String(locator.relationship_key || '').trim(),
    }
    // 关系聚合条目（如「N 条来源关系尚未通过数据验证」）的关系标识在
    // target_details 里逐条携带：全部索引，保证每条关系在详情浮框与图谱都有标记。
    const relationKeys = new Set()
    if (entry.relationKey) relationKeys.add(entry.relationKey)
    for (const rel of item.target_details || []) {
      const key = String(rel?.relationship_key || '').trim()
      if (key) relationKeys.add(key)
    }
    if (relationKeys.size) {
      for (const key of relationKeys) append(byRelation, key, entry)
      continue
    }
    if (attributeKey && objectKey) append(byAttribute, `${objectKey}.${attributeKey}`, entry)
    else if (objectKey) append(byObject, objectKey, entry)
  }
  return { byObject, byAttribute, byRelation }
})

// 图谱标记：对象（含其属性问题）/ 关系 → { count, blocking, title }
const governanceGraphFlags = computed(() => {
  const index = governanceIssueIndex.value
  const buildFlags = bucket => Object.fromEntries(
    Object.entries(bucket || {}).map(([key, entries]) => [key, {
      count: entries.length,
      blocking: entries.some(entry => entry.blocking),
      title: (entries[0] || {}).title || '',
    }]),
  )
  const objects = buildFlags(index.byObject)
  for (const entries of Object.values(index.byAttribute || {})) {
    for (const entry of entries) {
      const objectKey = String(entry.objectKey || '').trim()
      if (!objectKey) continue
      if (!objects[objectKey]) objects[objectKey] = { count: 0, blocking: false, title: '' }
      objects[objectKey].count += 1
      objects[objectKey].blocking = objects[objectKey].blocking || Boolean(entry.blocking)
      objects[objectKey].title = objects[objectKey].title || entry.title || ''
    }
  }
  return { objects, relations: buildFlags(index.byRelation) }
})

function handleGovernanceTodoPublish() {
  if (!todoCanPublish.value) {
    message.info(t('当前本体状态暂不支持发布版本，请先处理阻断项或查看生命周期状态'))
    return
  }
  // 先同步打开发布弹框，再关闭发布检查弹框。openOntologyPublishModal 在首个 await
  // 之前就会把 firstPublishModalOpen 设为 true，因此不会出现两个弹框同时显示的竞态。
  void openOntologyPublishModal()
  governanceTodoCenterOpen.value = false
}

// 所有发布入口（待办中心 / 画布工具栏 / 首次发布主动提示）共用同一个弹框：
// 版本名只读、版本说明必填，确认后一次走完「创建待提交版本 → 确认 → 发布」。
// 若已存在「通过检查 / 已记录豁免」的待提交版本，则直接发布它（版本名与说明沿用候选），
// 不再新建、也不要求用户回「版本与变更」里再点一次。
async function openOntologyPublishModal() {
  if (!currentOntologyId.value) {
    message.warning(t('请先完成本体建模，再发布本体版本'))
    return
  }
  if (!todoCanPublish.value) {
    message.info(t('当前账号缺少直接发布工作稿所需的权限'))
    return
  }
  if (firstPublishPreparing.value) return
  const requestId = ++firstPublishPrepareRequest
  const openingProjectId = projectId.value
  const openingOntologyId = currentOntologyId.value
  firstPublishBlockedHint.value = ''
  firstPublishPublishedVersion.value = ''
  publishedDelivery.value = null
  firstPublishVersion.value = ''
  firstPublishPrepareError.value = ''
  firstPublishPreparing.value = true
  firstPublishModalOpen.value = true
  try {
    const response = await api.ontology.getNextReleaseVersion(openingProjectId, openingOntologyId)
    if (requestId !== firstPublishPrepareRequest || !firstPublishModalOpen.value
      || openingProjectId !== projectId.value || openingOntologyId !== currentOntologyId.value) return
    firstPublishVersion.value = String((response?.data || response)?.version || '')
    firstPublishRequest.value = null
  } catch (error) {
    if (requestId === firstPublishPrepareRequest && firstPublishModalOpen.value) {
      firstPublishPrepareError.value = error?.response?.data?.detail || error?.message || t('版本信息加载失败，请重试')
    }
  } finally {
    if (requestId === firstPublishPrepareRequest) firstPublishPreparing.value = false
  }
}
const qualityRunModalOpen = ref(false)
const qualityRunDatasourceName = ref('')
const qualityRunReport = ref({})
const qualityRunLoading = ref(false)
const qualityRunError = ref('')
const qualityRunWarnings = ref([])
// 深链定位：待办中心/质量中心打开评估弹框时携带的目标问题，弹框聚焦后由自身清空
const qualityRunInitialFindingId = ref('')
// 尚未评估的数据来源标识：弹框停在“待开始”状态时，供「开始评估」动作使用
const qualityRunIdleDatasourceId = ref(0)
const qualityHistoryOpen = ref(false)
const qualityHistoryItems = ref([])
const qualityHistoryLoading = ref(false)
const qualityHistoryDatasourceId = ref(null)
const qualityHistoryDatasourceName = ref('')
let qualityRunPollTimer = null
let qualityRunPollGeneration = 0
let observedHarnessQualityRunId = ''

/**
 * 质量运行结果探测（用户 2026-10-21："页面很卡"）。
 *
 * 原来对 `workbenchTurnSections` 做 `deep: true`：AI 流式输出时每个 token 都会让 Vue
 * 深度遍历整段会话（含全部工具 trace/附件），大项目里单次可达秒级。这里改成
 * **浅 watch + 600ms 去抖**，只在新投影到达后扫一次；扫描函数本身仍是线性遍历，但频率从
 * "每 token" 降到"最多每 0.6s"，且不再由 Vue 的 deep traverse 产生额外开销。
 */
let qualityResultScanTimer = 0
function scanHarnessQualityRunResult() {
  qualityResultScanTimer = 0
  const sections = aiRuntimeStore.workbenchTurnSections
  const result = extractHarnessToolResult(sections, 'start_quality_run')
  const runId = String(result?.run_id || '').trim()
  if (!runId || runId === observedHarnessQualityRunId) return
  observedHarnessQualityRunId = runId
  qualityRunStore.adoptRun(result)
  qualityRunDatasourceName.value = result.datasource_name || t('当前数据来源')
  qualityRunReport.value = {}
  qualityRunError.value = ''
  qualityRunWarnings.value = []
  // 合并后统一在数据质量中心内展示运行进度与结果
  qualityCenterInitialDatasourceId.value = String(qualityRunStore.activeRun?.datasourceId || '')
  qualityCenterOpen.value = true
  if (qualityRunStore.isRunning) {
    scheduleQualityRunPolling()
  } else if (['completed', 'partial', 'failed', 'cancelled'].includes(qualityRunStore.activeRun?.status)) {
    void loadQualityRunResults(runId)
  }
}

watch(
  () => aiRuntimeStore.workbenchTurnSections,
  () => {
    if (qualityResultScanTimer) window.clearTimeout(qualityResultScanTimer)
    qualityResultScanTimer = window.setTimeout(scanHarnessQualityRunResult, 600)
  },
  { flush: 'post' },
)
const ontologyDataPreviewOpen = ref(false)
const sourceDataPreviewOpen = ref(false)
const sourceDataPreviewRowIndex = ref(-1)
const sourceChangeDetailOpen = ref(false)
const selectedSourceChange = ref(null)
const sourceChangePolicyOpen = ref(false)
const sourceChangePolicyDatasource = ref(null)
// 用户 2026-09-30（拍板）：**造数据/造样例的 UI 口子全部去掉**（造样例抽屉与相关状态一并删除）。
// 造样例只保留一条路：在 AI 对话框里用自然语言说明业务场景，由 Agent 按本体语义造。
const aiCollapsed = ref(false)
const resourcePanelOpen = ref(false)
const editDrawerOpen = ref(false)
// 属性编辑改为居中弹框，与对象/关系编辑保持一致；侧边抽屉仅保留字段映射草稿等其它编辑场景
const attributeEditModalOpen = ref(false)
// 属性弹框打开时定位到哪一页：'basic' | 'contract'
// （约束相关的入口传 'contract'；字段映射已并入基本信息页，没有单独的映射页）
const attributeEditInitialTab = ref('basic')
const scheduledTaskEditorOpen = ref(false)
const scheduledTaskPrefill = ref({})
const openProjectTaskCenter = inject('openProjectTaskCenter', null)
/** 数据来源项目级动作（壳 provide）：顶栏的「变更策略 / 建模范围」用它，与左树同一套口径。 */
const dataSourceTreeActions = inject('dataSourceTreeActions', null)
const modelingScopeDrawerOpen = ref(false)
const modelingScopeTarget = ref(null)
const modelingScopeInitialImpact = ref(null)
// 从画布进来时带上的预选（画布多选了几张表 ⇒ 直接勾上它们）
const modelingScopeInitialKeys = ref([])
const modelingScopeQuickOpen = ref(false)
const modelingScopeQuickTarget = ref(null)
const modelingScopeQuickAnchor = ref({ x: 0, y: 0 })
const modelingScopePayload = ref({ revision: 0, scope_hash: '', items: [], stale_rules: [], suppressed_mappings: [], conflicts: [], can_edit: false, loaded: false, error: '' })
// 「管理建模范围」是否可编辑：左栏「数据来源」菜单行的 ⋯ 菜单按同一口径决定是否显示，
// 所以经三栏壳桥（capabilities）发布出去，避免左栏自己再判一套权限。
const modelingScopeCanEdit = computed(() => (
  modelingScopePayload.value.loaded === true && modelingScopePayload.value.can_edit === true
))
const modelingScopePreviewing = ref(false)
const modelingScopeSaving = ref(false)
const resizeState = ref(null)

function openOntologyDataPreview() {
  if (!currentOntologyId.value) {
    message.warning(t('请先完成本体建模'))
    return
  }
  ontologyDataPreviewOpen.value = true
}

// 用户 2026-09-30（拍板）：原 `openSyntheticData / handleSyntheticRevisionSelected /
// handleSyntheticWritebackCompleted / openSyntheticWritebackDatasource` 四个函数已随"造样例抽屉"删除。

const activeRailTab = ref('knowledge')

/**
 * 项目三栏壳的左栏"本体"组菜单用 `?tab=` 深链工作台模块（方案 §10.3）：
 * 这里把 query 映射到左 rail 的激活项。历史路由里的 `tab=datasource` 也一并归一。
 */
const RAIL_TAB_ALIASES = {
  data: 'data',
  datasource: 'data',
  knowledge: 'knowledge',
  objects: 'objects',
  // 「问答验证」模块已退场（用户 2026-09-25 归属调整）：
  // 业务问题本身归到「知识资产」，验证归到「本体模型」。
  // 历史深链 ?tab=questions 一律重定向到本体模型（验证入口所在），避免白页。
  questions: 'objects',
  analyticsSemantics: 'analyticsSemantics',
  analytics: 'analyticsSemantics',
}

let railTabRouteWatchInitialized = false
watch(
  () => route.query.tab,
  (tab) => {
    const key = RAIL_TAB_ALIASES[String(tab || '').trim()]
    if (key && key !== activeRailTab.value) {
      activeRailTab.value = key
    }
    /**
     * 首屏（immediate 首次回调）不再强制重载：挂载流程里的
     * `loadWorkbenchFirstPaintResources` 本来就会加载 activeRailTab，
     * 这里再 force 一次会让首个 TAB 的树/列表被拉两遍（2026-10-19 真机实测：
     * 深链进入知识资产时 6 个列表接口各请求 2 次）。首屏交给挂载流程，之后切 TAB 才补刷。
     */
    if (!railTabRouteWatchInitialized) {
      railTabRouteWatchInitialized = true
      return
    }
    /**
     * 切顶部 TAB 回来后，模块树必须重新拉一次（用户 2026-09-25 报的必现 BUG）：
     * 切回数据来源时左树停在「还没有数据来源」空态，而刷新页面就正常——说明这次重载被"已加载"守卫
     * 跳过、或上一次的加载结果被丢弃（isCurrent 判定），界面就一直空着。
     * 这里在 tab 变化后**强制**重载当前模块的树（loading 中会自然跳过，不会重复发请求）。
     */
    if (key) {
      nextTick(() => { void ensureWorkbenchRailTabLoaded(key, { force: true }) })
    }
  },
  { immediate: true },
)
const activeWorkbenchModule = computed(() => normalizeWorkbenchModule(route.query.view))
const activeWorkbenchGraphView = ref('knowledge')
const governanceTab = ref('working')
const rightPanelMode = ref('ai')
const inspectorTab = ref('detail')
const selectedTreeKey = ref('')
const selectedTreeNode = ref(null)
const selectedWorkbenchResource = ref(null)
const structureFocus = ref(null)
const pendingStructureFocus = ref(null)
const structureFocusRevision = ref(0)
const lastKnownWorkbenchGraphView = ref(activeWorkbenchGraphView.value)
const selectedOntologyRelationKey = ref('')
const selectedOntologyRelationGroupKey = ref('')
const relationDomainFilter = ref(undefined)
const selectedKnowledgeReferenceClassNames = ref([])
const sourceFieldDropPayload = ref(null)
const attributeSourceFocus = ref(null)
const showDatasourceModal = ref(false)
const showApiOnboardingModal = ref(false)
const showApiSyncPolicyModal = ref(false)
// 只读 SQL 数据集（逻辑数据集）弹框：入口在「新增数据来源」里，见 openSqlDatasetFromDatasourceModal
const showSqlDatasetModal = ref(false)
const apiSyncPolicyDatasource = ref(null)
const showStructureRecognitionModal = ref(false)
const structureRecognitionTarget = ref(null)

function openStructureRecognitionProgress(target = {}) {
  if (!target?.datasourceId) return
  structureRecognitionTarget.value = {
    datasourceId: Number(target.datasourceId),
    datasourceName: target.datasourceName || target.name || '',
  }
  showStructureRecognitionModal.value = true
}

function handleStructureRecognitionDone() {
  // 解析完成/失败后统一刷新左侧数据来源树，让新增数据来源的表结构立刻可见。
  void loadWorkbenchResources().catch(() => {})
}

function openApiSyncPolicyModal(datasource = null) {
  apiSyncPolicyDatasource.value = datasource
  showApiSyncPolicyModal.value = true
}

function openApiSyncPolicyFromSourceChangeDrawer() {
  openApiSyncPolicyModal(sourceChangePolicyDatasource.value?.rawSource || null)
}

function openApiOnboardingModal() {
  showDatasourceModal.value = false
  showApiOnboardingModal.value = true
}

async function handleApiOnboardingStarted(payload = {}) {
  const draftId = String(payload.draft?.draft_id || '').trim()
  if (!draftId) return
  // API 接入走纯 AI 对话（Harness）路径，不另开进度弹框：探测、凭据、资源选择、
  // 确认都在 AI 工作台时间线里闭环，避免「进度弹框 + AI 对话框」两者同时显示的割裂感。
  openAiConversationPanel()

  // 把弹框里收集到的接口文档内容 / 文件名 / 网址写入可见的 AI 消息里，
  // 用户能看到「系统已经收到了哪些材料」，更有确定性。
  const introParts = [t('我要接入一个 API 数据来源，请帮我自动配置（AI 自动配置 API 数据来源）。')]
  if (payload.datasourceName) introParts.push(t('数据来源名称：{0}', [payload.datasourceName]))
  const docParts = []
  if (payload.documentContent) {
    const content = typeof payload.documentContent === 'string' ? payload.documentContent.trim() : ''
    if (content) {
      const preview = content.length > 2000 ? content.slice(0, 2000) + t('\n…（内容较长，已完整保存到草稿）') : content
      docParts.push(t('=== 粘贴的接口文档（OpenAPI / Swagger / Markdown 等） ===\n') + preview)
    }
  }
  if (payload.documentFile) {
    const contractInfo = payload.contract?.operation_count != null
      ? t('（已解析出 {0} 个候选操作）', [payload.contract.operation_count])
      : ''
    docParts.push(t('已上传接口文档：{0}{1}', [payload.documentFile, contractInfo]))
  }
  if (payload.documentUrl) {
    docParts.push(t('文档网址：{0}', [payload.documentUrl]))
  }
  if (payload.sourceName) {
    docParts.push(t('接口文档名称：{0}', [payload.sourceName]))
  }
  const docBlock = docParts.length ? '\n\n' + docParts.join('\n') : ''
  const instruction = introParts.join('\n') + docBlock
    + t('\n\n请读取接口文档、生成配置候选，受控探测只读接口；发现多个资源时让我选择要接入的资源，确认后再创建数据来源。')

  try {
    await aiRuntimeStore.triggerExecution({
      projectId: Number(projectId.value),
      module: 'data_access',
      action: 'onboard_api_source',
      actionLabel: t('AI 配置 API 数据来源'),
      instruction,
      displayFiles: payload.documentFileObject?.file_id ? [payload.documentFileObject] : [],
      params: {
        project_id: Number(projectId.value),
        onboarding_draft_id: draftId,
        draft_id: draftId,
        datasource_name: payload.datasourceName || payload.draft?.label || '',
      },
      executionContext: {
        source: 'project_workbench.api_source_onboarding',
        module: 'data_access',
        action: 'onboard_api_source',
        requested_capability: 'onboard_api_source',
        project_id: Number(projectId.value),
        onboarding_draft_id: draftId,
        draft_id: draftId,
        datasource_name: payload.datasourceName || payload.draft?.label || '',
      },
    })
  } catch (error) {
    console.error('Failed to start API onboarding:', error)
    message.error(error?.response?.data?.detail || error?.message || t('API 接入启动失败'))
  }
}
function handleApiOnboardingDirectChat(payload = {}) {
  // 旁路入口：不填表单，直接打开 AI 对话并预填一段带缺省值的话术。
  // 用户可在 AI 输入框里上传接口文档 / 粘贴文档网址 / 描述凭据。
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(
    t('我要接入一个 API 数据来源，请帮我自动配置（AI 自动配置 API 数据来源）。\n\n')
    + t('接口信息（请补充或替换）：\n')
    + t('- 接口根地址：https://（请填写）\n')
    + t('- 接口文档：可上传 PDF/Word/Markdown，或粘贴文档内容，或给一个文档网址\n')
    + t('- 认证方式：无 / Bearer Token / API Key / 用户名密码 / 签名 / OAuth2（请选择）\n')
    + t('- 认证凭据：（请填写，或按提示在安全凭据卡中填写）\n\n')
    + t('请读取接口文档、生成配置候选，受控探测只读接口；发现多个资源时让我选择要接入的资源，确认后再创建数据来源。'),
    {
      source: 'project_workbench.api_source_onboarding_direct',
      module: 'data_access',
      action: 'onboard_api_source',
      requested_capability: 'onboard_api_source',
      project_id: Number(projectId.value),
    },
  )
}

const showFileDatasourceUploadModal = ref(false)
const showFileIntakePlanModal = ref(false)
const fileIntakePlanTarget = ref({ fileId: '', fileName: '', entry: 'generic', initialPlan: null })
let unsubscribeFileIntakePlan = null

const INTAKE_CATEGORY_LABELS = {
  structured_xml: '机器结构化 XML',
  structured_json: '结构化 JSON',
  tabular: '表格数据集',
  document: '叙述文档',
  archive: '压缩包',
  image: '图片',
  audio: '音视频',
  unknown: '未知类型',
}
const INTAKE_POLICY_LABELS = {
  full: '全量索引',
  selective: '选择性索引',
  structured_only: '仅结构化',
  none: '不索引',
}

async function showAiIntakeNotice(detail = {}) {
  let plan = detail.initialPlan || null
  if (!plan && detail.fileId && (detail.projectId || projectId.value)) {
    try {
      const response = await api.files.getIntakePlan(detail.fileId, detail.projectId || projectId.value)
      plan = response?.plan || null
    } catch {
      plan = null
    }
  }
  if (!plan) return
  const category = INTAKE_CATEGORY_LABELS[plan.classification?.category] || plan.classification?.category || '文件'
  const policy = INTAKE_POLICY_LABELS[plan.index_policy] || plan.index_policy || '默认策略'
  notification.info({
    key: `file-intake-${detail.fileId}`,
    message: `已识别：${detail.fileName || plan.file_name || '附件'}（${category}）`,
    description: `AI 正在按当前意图处理；索引策略：${policy}。如需调整，处理结束后在资料库/来源设置里修改。`,
    duration: 6,
  })
}

function handleFileIntakePlanRequest(detail = {}) {
  if (!detail?.fileId) return
  // AI 对话附件由会话 Agent 自己处理归档/提取，弹框会在模型执行期间抢占操作，
  // 且“保存计划”与后台执行重复；这里只给非阻塞提示，不自动弹框。
  if (detail.entry === 'ai_conversation') {
    void showAiIntakeNotice(detail)
    return
  }
  fileIntakePlanTarget.value = {
    fileId: String(detail.fileId),
    fileName: String(detail.fileName || ''),
    entry: String(detail.entry || 'generic'),
    initialPlan: detail.initialPlan || null,
  }
  showFileIntakePlanModal.value = true
}

function handleFileIntakePlanSaved() {
  showFileIntakePlanModal.value = false
}

onMounted(() => {
  unsubscribeFileIntakePlan = onFileIntakePlanRequest(handleFileIntakePlanRequest)
})

onUnmounted(() => {
  if (typeof unsubscribeFileIntakePlan === 'function') unsubscribeFileIntakePlan()
  unsubscribeFileIntakePlan = null
})

const datasourcePreferredType = ref('')
const showImportToLibraryModal = ref(false)
const showKnowledgeExtractionModal = ref(false)
const knowledgeExtractionInitialSourceKind = ref('datasource')
const showKnowledgeAssetModal = ref(false)
const savingKnowledgeAsset = ref(false)
const knowledgeAssetModalMode = ref('create')
const editingKnowledgeAssetType = ref('object')
const editingKnowledgeAsset = ref(null)
const knowledgeAssetModalProjectId = ref(0)
const flowOpenRequest = ref(null)
const showAnalyticsSemanticModal = ref(false)
const savingAnalyticsSemantic = ref(false)
const analyticsSemanticModalMode = ref('create')
const editingAnalyticsSemanticAsset = ref(null)
const showQuestionEditModal = ref(false)
const showQuestionImportModal = ref(false)
const showQuestionGenerateModal = ref(false)
const savingQuestion = ref(false)
const importingQuestions = ref(false)
const generatingQuestions = ref(false)
const editingQuestionId = ref(null)
const questionImportFileList = ref([])
const questionImportPreview = ref([])
const questionEditForm = reactive({
  question_text: '',
  priority: 'medium',
  notes: '',
})
const questionGenerateForm = reactive({
  user_requirement: '',
  complexity_levels: ['simple', 'professional', 'complex'],
  limit: 20,
  question_set_name: t('候选业务问题集'),
})
const questionPriorityOptions = [
  { value: 'core', label: t('核心') },
  { value: 'high', label: t('高') },
  { value: 'medium', label: t('中') },
  { value: 'low', label: t('低') },
]
const questionComplexityOptions = [
  { value: 'simple', label: t('简单') },
  { value: 'professional', label: t('专业') },
  { value: 'complex', label: t('复杂') },
]
const questionImportColumns = [
  { title: t('业务问题'), dataIndex: 'question_text', key: 'question_text' },
  { title: t('类型'), dataIndex: 'question_type', key: 'question_type', width: 100 },
  { title: t('优先级'), dataIndex: 'priority', key: 'priority', width: 90 },
  { title: t('备注'), dataIndex: 'notes', key: 'notes', width: 140 },
]
const knowledgeAssetForm = reactive({
  name: '',
  domain: '',
  definition: '',
  subject_object_id: undefined,
  predicate: '',
  object_object_id: undefined,
  relation_type: '',
  flow_type: 'business_process',
  participants: '',
  description: '',
  attributes: [],
})
const knowledgeAttributeTypeOptions = [
  { value: 'string', label: 'string' },
  { value: 'integer', label: 'integer' },
  { value: 'decimal', label: 'decimal' },
  { value: 'boolean', label: 'boolean' },
  { value: 'date', label: 'date' },
  { value: 'datetime', label: 'datetime' },
  { value: 'text', label: 'text' },
  { value: 'json', label: 'json' },
]
const analyticsSemanticForm = reactive({
  asset_type: 'term',
  name: '',
  description: '',
  aliases: '',
  term_example: '',
  knowledge_tags: '',
  expression: '',
  aggregation: 'count',
  dimensions: '',
  filters: '',
  refresh_mode: 'runtime',
  cron_expression: '',
})
const questionEditModalTitle = computed(() => (
  editingQuestionId.value ? t('编辑业务问题') : t('新增业务问题')
))
const creatingDatasource = ref(false)
// 上传文件弹框的进度（分段上传按分片回传）：{ fileName, index, total, loaded, totalBytes, percent, status }
const fileUploadProgress = ref(null)
const templateCheckLoading = ref(false)
const templateCheckResults = ref([])
const datasourceModalMode = ref('create')
const editingDatasource = ref(null)

// 关闭上传弹框时清空模板预检结果，避免下次打开残留上一次的检测状态
watch(showFileDatasourceUploadModal, (open) => {
  if (!open) {
    templateCheckResults.value = []
    templateCheckLoading.value = false
  }
})
const editingWorkbenchTarget = ref(null)
const showTransientKnowledgeGraphTab = ref(false)

/**
 * 画布视图必须跟着模块（rail tab）走。
 *
 * 真机 BUG（用户 2026-09-25）：`?tab=` 的 watcher 只设置了 activeRailTab，
 * 而 activeWorkbenchGraphView 初值是 'knowledge'，于是从深链或左栏菜单进入
 * "数据来源 / 知识资产 / 问数语义 / 本体模型"时，画布**始终停在知识模块的"流程画布"**，
 * 与左侧资源树显示的模块对不上（树换了、画布没换）。
 * switchRailTab() 里有正确逻辑，但深链路径绕过了它；这里统一兜住两条路径。
 */
watch(activeRailTab, (key) => {
  // 用户 2026-09-30（拍板"全删"）：历史 `?tab=questions`（含「问题验证」列表）已整体下线。
  // 旧深链一律归到**新家**：左侧「知识资产」+ 画布「业务问题」TAB。
  const legacyQuestionsTab = String(route.query.tab || '').trim() === 'questions'
  if (legacyQuestionsTab && key !== 'knowledge') {
    switchRailTab('knowledge')
    return
  }
  const nextGraphView = legacyQuestionsTab
    ? 'knowledge'
    : (typeof resolveGraphViewForRailTab === 'function' ? resolveGraphViewForRailTab(key) : '')
  if (!nextGraphView || activeWorkbenchGraphView.value === nextGraphView) return
  activeWorkbenchGraphView.value = nextGraphView
  lastKnownWorkbenchGraphView.value = nextGraphView
}, { immediate: true })
const editAttributeForm = reactive({
  name: '',
  alias: '',
  type: 'string',
  is_pk: false,
  is_nullable: true,
  description: '',
  enabled: true,
  source_table: '',
  source_field: '',
  identity_rule: null,
})
const editAttributeContractForm = reactive(hydrateAttributeContractForm())
/**
 * 属性弹框里的「对象身份与来源」视图（用户 2026-10-13 A 案第 2 步）。
 * 与对象弹框的 `formData` 同形，直接喂给共享面板 `ObjectIdentityPanel`（面板就地改 `identity_rule`）。
 * 装载时从**类**深拷贝一份：用户在弹框里改身份又取消，不会污染本体模型。
 */
const attributeIdentityForm = reactive({
  class_name: '',
  source_table: '',
  source_fields: [],
  source_refs: [],
  identity_rule: null,
  identity_validation: null,
})
/** 装载时记的身份快照：保存时用它判断"身份真的改过没有"，没改就不白写一次对象。 */
const attributeIdentityBaseline = ref('')

function attributeIdentitySnapshot() {
  return JSON.stringify({
    identity_rule: attributeIdentityForm.identity_rule || null,
    source_table: attributeIdentityForm.source_table || '',
    source_refs: attributeIdentityForm.source_refs || [],
  })
}

/**
 * 把某个对象的身份规则灌进属性弹框的身份视图。
 * 优先用类上的 `identity_rule`（对象级唯一事实源），类上没有才退回这条属性带的副本。
 */
function loadAttributeIdentityForm(objectName = '', attributeFallbackRule = null) {
  const className = String(objectName || '').trim()
  const cls = (ontologyClasses.value || []).find(item => ontologyClassMatches(item, className)) || {}
  attributeIdentityForm.class_name = className
  attributeIdentityForm.source_table = String(cls.source_table || '').trim()
  attributeIdentityForm.source_fields = cloneIdentityValue(cls.source_fields, []) || []
  attributeIdentityForm.source_refs = cloneIdentityValue(cls.source_refs, []) || []
  attributeIdentityForm.identity_rule = cloneIdentityValue(
    cls.identity_rule || cls.primary_key_rule || cls.id_rule || attributeFallbackRule,
    null,
  )
  attributeIdentityForm.identity_validation = null
  attributeIdentityBaseline.value = attributeIdentitySnapshot()
}


const attributeAiSuggestion = ref(null)
const attributeAiLoading = ref(false)
const attributeAiError = ref('')

function setEditAttributeContractForm(attribute = {}) {
  Object.assign(editAttributeContractForm, hydrateAttributeContractForm(attribute))
  attributeAiSuggestion.value = null
  attributeAiError.value = ''
}

function updateEditAttributeContractForm(value = {}) {
  Object.assign(editAttributeContractForm, value)
}
const resourceLoading = ref(false)
const graphCanvasRef = ref(null)
const knowledgeAssets = ref({ objects: [], terms: [], rules: [], relations: [], flows: [], questions: [] })
const knowledgeUploadedFiles = ref([])
const showIndustryKnowledgePackModal = ref(false)
const industryKnowledgePacks = ref([])
const projectIndustryContext = ref({ packs: [], assets: [], typeCounts: {} })
const industryKnowledgeUsageSummary = ref({ summary: {}, packs: [] })
const industryKnowledgeComparisons = ref({})
const industryKnowledgeLoading = ref(false)
const industryKnowledgePackDetailCache = ref({})
const industryKnowledgePackDetailLoadingMap = ref({})
const industryKnowledgePackDetailErrorMap = ref({})
const industryKnowledgeBusyKey = ref('')
const selectedIndustryKnowledgePackId = ref(null)
const analyticsSemanticAssets = ref([])
const fieldMappingDefinitions = ref([])
// 被明确忽略的源字段键集合（字段级处置）：忽略记录没有目标属性，会被
// normalizeMappingDefinitions 过滤掉，所以单独从原始 mapping-definitions 抽出，
// 供左侧树圆点 / 来源结构图画布 / 字段详情把「已忽略」和「未映射」区分开（2026-09-17 用户要求）。
const fieldMappingIgnoredIndex = ref(new Set())
// mapping-definitions 的**原始**响应（过滤前）：忽略记录只在这里可见，字段判定必须读它。
const fieldMappingRawDefinitions = ref([])
const fieldModelingAdviceByKey = reactive({})
const fieldAdvicePollTimers = new Map()
const FIELD_ADVICE_MAX_POLLS = 6
const FIELD_ADVICE_POLL_INTERVAL = 1400
let fieldAdviceRequestSequence = 0
const workbenchChanges = ref([])
const sourceTreeChangeProjection = computed(() => projectSourceTreeChanges(treeGroups.data || [], workbenchChanges.value))
const sourceTreeChangeFocus = ref(null)
const workbenchChangesLoading = ref(false)
const workbenchChangesError = ref('')
function normalizeKnowledgeObjectId(value) {
  if (value == null || value === '') return undefined
  const numeric = Number(value)
  return Number.isFinite(numeric) ? numeric : value
}

const knowledgeObjectOptions = computed(() => (knowledgeAssets.value.objects || [])
  .map(item => ({
    value: normalizeKnowledgeObjectId(item.id),
    label: item.displayName || item.display_name || item.canonicalName || item.canonical_name || item.name || t('对象 {0}', [item.id]),
  }))
  .filter(item => item.value != null))
const workbenchQualitySummary = ref({})
const workbenchQualityLoading = ref(false)
watch(governanceTodoSummary, summary => {
  if (Number(summary.projectId) !== Number(projectId.value)
    || Number(summary.ontologyId) !== Number(currentOntologyId.value)) return
  if (summary.quality) workbenchQualitySummary.value = summary.quality
  // 检查接口可以返回过期快照；只有本次检查仍有效时，才采用其中的生命周期。
  if (summary.checkState?.status === 'current' && summary.lifecycle) workbenchLifecycleSummary.value = summary.lifecycle
  workbenchQualityLoading.value = Boolean(summary.loading)
})
const workbenchCoverageSummary = ref({})
const workbenchCoverageLoading = ref(false)
let workbenchCoverageRequestId = 0
let workbenchQualityRequestId = 0
let workbenchQuestionRequestId = 0
let workbenchRailGeneration = 0
const workbenchQuestionSummary = ref({})
const workbenchQuestionLoading = ref(false)
const modelingDecisionTrace = ref(null)
const modelingDecisionTraceLoading = ref(false)
const modelingDecisionTraceError = ref('')
const workbenchInitialLoading = ref(false)
let unsubscribeWorkbenchRefresh = null
// 用户 2026-10-19：项目数据刷新中枢的跨面板脏域订阅（与上面的 AI 业务刷新编排器分开）。
let unsubscribeProjectDataRefresh = null
const workbenchLoadCoordinator = createLatestRequestCoordinator()
let backgroundHydrationState = { key: '', promise: null }

function isWorkbenchProjectCurrent(pid, lifecycle = null) {
  return Number(projectId.value) === pid && (!lifecycle || lifecycle.isCurrent())
}

function isWorkbenchContextCurrent(pid, ontologyId = 0, lifecycle = null) {
  return isWorkbenchProjectCurrent(pid, lifecycle)
    && (!ontologyId || Number(currentOntologyId.value) === Number(ontologyId))
}

function normalizeWorkbenchModule(view) {
  const normalized = String(Array.isArray(view) ? view[0] : view || 'ontology').toLowerCase()
  if (['report', 'overview', 'rules'].includes(normalized)) return 'ontology'
  return normalized === 'ontology' ? normalized : 'ontology'
}

const isWorkbenchCanvasModule = computed(() => activeWorkbenchModule.value === 'ontology')

function openDataSyncPluginPage() {
  if (!projectId.value) return
  router.push({
    name: 'project-remote-plugin',
    params: { projectId: projectId.value, pluginKey: 'project-data-sync' },
  })
}
// 同步页本身是为宽幅排布的（表格 + 详情抽屉），进页面时默认占满右栏一次；
// 用户仍可用右上角按钮还原，之后不再自动切换。
{
  watch(
    () => [route.name, route.params.pluginKey],
    ([name, pluginKey]) => {
      if (name === 'project-remote-plugin' && pluginKey === 'project-data-sync' && !workbenchLayoutStore.rightMaximized) {
        workbenchLayoutStore.toggleRightMaximized(true)
      }
    },
  )
}
const shouldShowWorkbenchSkeleton = computed(() => (
  workbenchInitialLoading.value || projectStore.projectSwitchPending
))
const workbenchRootClasses = computed(() => ({
  'left-resource-hidden': !leftResourcePaneVisible.value,
  'ai-collapsed': aiCollapsed.value,
  'ai-panel-left': aiPanelPosition.value === 'left',
  'workbench-loading-shell': shouldShowWorkbenchSkeleton.value,
}))
const workbenchCanvasGuideKey = computed(() => 'workbench-ontology')
const inspectorTabKeys = inspectorTabs.map(tab => tab.key)
// 数据来源/表/字段的问题统一走集中质量中心，详情浮框不再单独开设问题 TAB
const issueInspectorNodeTypes = new Set()
const inspectorHistoryHiddenNodeTypes = new Set([
  'datasource',
  'table',
  'field',
  'ontology-domain',
  'ontology-object',
  'ontology-attribute',
])
const allInspectorTabKeys = Array.from(new Set([
  ...inspectorTabs.map(tab => tab.key),
  ...ontologyObjectInspectorTabs.map(tab => tab.key),
  ...knowledgeInspectorTabs.map(tab => tab.key),
  ...knowledgeGroupInspectorTabs.map(tab => tab.key),
]))

// 资源树节点量大（数千字段/属性），使用 shallowReactive：
// 树数据只在 replaceTreeGroup 整体替换时触发更新，避免 Vue 为每个
// 字段/属性节点及其 raw 明细分配深层 Proxy（浏览器内存与变更追踪大头）。
const treeGroups = shallowReactive({
  data: [],
  knowledge: [],
  analyticsSemantics: [],
  questions: [],
  objects: [],
})
const loadedWorkbenchTreeTabs = reactive({
  data: false,
  knowledge: false,
  analyticsSemantics: false,
  questions: false,
})
const loadingWorkbenchTreeTabs = reactive({
  data: false,
  knowledge: false,
  analyticsSemantics: false,
  questions: false,
})

// Switching ontology or business version invalidates every in-flight resource
// read. Late A responses must not populate B's tree, validation state or
// version-derived summary, even when the UI returns to A quickly.
watch(currentOntologyId, () => {
  workbenchRailGeneration += 1
  workbenchCoverageRequestId += 1
  workbenchQuestionRequestId += 1
  workbenchQualityRequestId += 1
  for (const key of Object.keys(loadedWorkbenchTreeTabs)) loadedWorkbenchTreeTabs[key] = false
  for (const key of Object.keys(loadingWorkbenchTreeTabs)) loadingWorkbenchTreeTabs[key] = false
  backgroundHydrationState = { key: '', promise: null }
  if (['knowledge', 'questions', 'analyticsSemantics'].includes(activeRailTab.value)) {
    void ensureWorkbenchRailTabLoaded(activeRailTab.value, { force: true })
  }
})

const expandedKeysByTab = ref({
  data: [],
  knowledge: [],
  analyticsSemantics: [],
  questions: [],
  objects: [],
})
let datasourceExpansionInitialized = false
let knowledgeExpansionInitialized = false
// 用户 2026-09-30：本体树也要"只初始化一次默认展开"（原先走的是兜底分支 `nodes.map(key)` = **展开所有域**，
// 对象/属性一多就整棵树全渲染，明显卡顿）。现在默认只展开**第一个域**的对象列表，其余域收起、属性全部收起。
let ontologyExpansionInitialized = false

const activeTreeData = computed(() => treeGroups[activeRailTab.value] || [])
const activeExpandedKeys = computed(() => expandedKeysByTab.value[activeRailTab.value] || [])
const selectedKeysForTree = computed(() => findNodeInTree(activeTreeData.value, selectedTreeKey.value) ? [selectedTreeKey.value] : [])

const treeIndex = computed(() => {
  const index = new Map()
  Object.values(treeGroups).forEach(group => flattenTree(group, index))
  return index
})

const selectedTreeResourceNode = computed(() => {
  return treeIndex.value.get(selectedTreeKey.value) || selectedTreeNode.value || null
})

const selectedNode = computed(() => {
  if (selectedWorkbenchResource.value) return selectedWorkbenchResource.value
  return selectedTreeResourceNode.value || activeTreeData.value[0] || {}
})
const selectedNodeSummary = computed(() => (selectedNode.value || {}).summary || t('暂无摘要'))
const selectedTableNode = computed(() => {
  const node = selectedTreeResourceNode.value
  return (node?.nodeType || resolveNodeType(node)) === 'table' ? node : null
})
const selectedSourceTableName = computed(() => {
  const selected = selectedWorkbenchResource.value || selectedTreeResourceNode.value || {}
  const nodeType = selected.nodeType || resolveNodeType(selected)
  if (nodeType === 'table') return selected.tableName || selected.title || ''
  if (nodeType === 'field') return selected.tableName || selected.payload?.tableName || selected.payload?.table_name || ''
  return ''
})
const governanceModalTabs = baseGovernanceModalTabs

const workbenchStyle = computed(() => {
  if (!isWorkbenchCanvasModule.value) {
    return {
      gridTemplateColumns: 'minmax(0, 1fr)',
      gridTemplateRows: 'minmax(0, 1fr)',
    }
  }
  const leftTrack = `${leftPanelTrackWidth.value}px`
  return {
    gridTemplateColumns: `${leftTrack} 0px minmax(0, 1fr)`,
    // 用户 2026-09-25：第 1 行给画布列顶部的模块功能顶栏，第 2 行是画布；左树列跨两行通到顶部。
    // 注意这里是 inline 样式，会覆盖样式表里的同名规则，所以行模板必须**在这里**改。
    // 用户 2026-09-29 修复：第 1 行原来是 `auto` —— 而左树列**跨两行**，于是左栏自身的内容高度
    // 反过来把 `auto` 顶起来（本体树能渲染出 23 行后尤其明显：真机测出 rows=271px 581px，
    // 左栏只剩 271px、树被压成 160px、底部两排按钮看起来"跑到上面去了"）。
    // 现在按工具栏是否真的有动作给**确定值**：有动作 40px（.module-toolbar 就是 40px），
    // 没动作 0px（自动塌成 0，不留空条），彻底断开"跨行元素 → auto 轨道"的自引用。
    gridTemplateRows: workbenchModuleToolbarActions.value.length
      ? '40px minmax(0, 1fr)'
      : '0px minmax(0, 1fr)',
    '--ai-panel-width': '0px',
  }
})

const conversationOptions = computed(() => {
  return (aiRuntimeStore.workbenchConversationList || []).map(item => ({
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
  }))
})


const activeConversationId = computed(() => aiRuntimeStore.workbenchConversationId || undefined)
const ontologyModelJson = computed(() => ontologyStore.currentModel?.graph || {})
const currentOntologyId = computed(() => Number(ontologyStore.currentModel?.id || ontologyStore.currentModel?.ontology_id || 0))
const ontologyClasses = computed(() => ontologyModelJson.value.classes || [])
const ontologyRelationships = computed(() => ontologyModelJson.value.relationships || [])
const ontologyAttributes = computed(() => ontologyClasses.value.flatMap(cls => cls.attributes || []))
const ontologyDomains = computed(() => ontologyModelJson.value.domains || [])
const latestPublishedVersion = computed(() => {
  const summary = workbenchLifecycleSummary.value
  if (summary && Number(summary.ontology_id) === currentOntologyId.value && Object.hasOwn(summary, 'latest_published_version')) {
    return summary.latest_published_version?.version || ''
  }
  const versions = Array.isArray(workbenchVersionHistory.value) ? workbenchVersionHistory.value : []
  const latest = versions[0] || {}
  return latest.version || latest.model_version || ''
})
const ontologyVersionLabel = computed(() => latestPublishedVersion.value || t('未发布'))
// 用户 2026-09-29：把「最新已发布版本」发布到壳桥，供左栏本体模型行的版本徽章显示（零额外请求）。
// 用 flush:'post' 而非 immediate —— 壳桥（projectShellBridge）在下方才声明，setup 期立即读会踩 TDZ。
function publishOntologyVersion() {
  // 用户 2026-09-29：把版本号写进按项目的缓存，并发布"缓存值"——切换菜单重挂载时徽章
  // 不会先闪回「未发布」再刷新（缓存已有版本号时，"未发布"不覆盖它）。
  rememberOntologyVersion(projectId.value, latestPublishedVersion.value)
  const cached = railOntologyVersions[Number(projectId.value || 0)] || ''
  projectShellBridge?.setCapabilities?.({ ontologyVersionLabel: cached })
}
watch([latestPublishedVersion, projectId], publishOntologyVersion, { flush: 'post' })
nextTick(publishOntologyVersion)
// 监听摘要本身：重挂载时「还没拿到」和拿到「latest_rollback: null」不能视为同一状态。
const lifecycleOntologyId = computed(() => Number(ontologyStore.currentModel?.project_id || ontologyStore.currentModel?.projectId) === projectId.value
  ? currentOntologyId.value : 0)
watch(workbenchLifecycleSummary, summary => {
  rememberOntologyRollback(projectId.value, lifecycleOntologyId.value, summary)
}, { flush: 'post' })
// 防止首次进入、切项目或回退后编辑时，左栏一直停在上一次发布检查的结果。
// 只取生命周期摘要，不拉版本快照，也不运行发布检查。
const lifecycleRefresh = createTrailingRefreshCoordinator(async ({ pid, oid }, request) => {
  if (!pid || !oid) return
  const response = await api.ontology.getLifecycleSummary(pid, oid)
  if (!request.isCurrent() || pid !== projectId.value || oid !== lifecycleOntologyId.value) return
  const summary = response?.data || response
  if (Number(summary?.ontology_id) === oid) workbenchLifecycleSummary.value = summary
})
function refreshCurrentLifecycle() {
  if (!lifecycleOntologyId.value) return
  void lifecycleRefresh.schedule({ pid: projectId.value, oid: lifecycleOntologyId.value })
    .catch(error => console.warn('Failed to refresh ontology lifecycle:', error))
}
watch([projectId, lifecycleOntologyId], () => {
  lifecycleRefresh.invalidate()
  refreshCurrentLifecycle()
}, { immediate: true })
const ontologyVersionHint = computed(() => {
  const rollback = describeOntologyRollback(workbenchLatestRollback.value)
  const published = latestPublishedVersion.value
  if (rollback) return published
    ? t('{0} 最近正式发布的版本是 {1}。', [rollback.hint, published])
    : rollback.hint
  return published
    ? t('当前画布是可编辑草稿；{0} 是最近一份已固化版本。', [published])
    : t('当前画布是尚未提交的草稿。提交发布后会形成可回溯的已固化版本，后续修改仍从草稿开始。')
})
// 与后端 verify_project_access 及本文件 datasourceActionContext 口径一致：
// 超级管理员不受项目级角色绑定限制（本地 admin 可能没有显式的项目授权）。
// 双源旁路：authz 快照的 current_user.is_superuser + /auth/me 的 is_superuser，
// 任一来源缺失/损坏都不会把超管误判为普通用户。
const governancePermissions = computed(() => {
  const isSuperuser = Boolean(
    authzStore.currentUser?.is_superuser
    || userStore.isSuperuser,
  )
  const has = (code) => isSuperuser || authzStore.hasProjectPermission(projectId.value, code)
  return {
    canEdit: has('ontology.model.edit'),
    canConfirm: has('ontology.version.confirm'),
    canPublish: has('ontology.publish'),
  }
})
const ontologyLifecycleState = computed(() => String(workbenchLifecycleSummary.value?.primary_state || 'working_copy'))
const ontologyDraftStateLabel = computed(() => ({
  pending_confirmation: t('待确认 {0}', [workbenchLifecycleSummary.value?.primary_version || '']).trim(),
  pending_review: t('已确认 {0}', [workbenchLifecycleSummary.value?.primary_version || '']).trim(),
  approved: t('可提交 {0}', [workbenchLifecycleSummary.value?.primary_version || '']).trim(),
  working_copy: workbenchLifecycleSummary.value?.working_copy?.changed_since_published
    ? t('草稿有未提交修改')
    : (latestPublishedVersion.value ? t('草稿与 {0} 一致', [latestPublishedVersion.value]) : t('尚未提交的草稿')),
}[ontologyLifecycleState.value] || t('草稿')))
const ontologyLifecycleTone = computed(() => ({
  pending_confirmation: 'warn',
  pending_review: 'ready',
  approved: 'ready',
  working_copy: workbenchLifecycleSummary.value?.working_copy?.changed_since_published ? 'changed' : 'published',
}[ontologyLifecycleState.value] || 'changed'))
const currentModelingReport = computed(() => {
  const metadata = ontologyModelJson.value.metadata || {}
  return metadata.modeling_report || metadata.modelingReport || null
})
const effectiveMappingDefinitions = computed(() => (
  fieldMappingDefinitions.value
))
// `mappingCoverageReport` 曾只服务「映射率明细」弹框；该弹框 2026-10-14 删除后不再需要
// （按对象的映射情况现在由画布/浮框直接用 `buildMappingCoverageReport` 现算，见 WorkbenchManualModelingCanvas）。
// 属性弹框「字段映射」页要用的已有映射（与页面其它位置同一套 target 匹配口径，
// 目标属性用稳定键 attr_key 匹配 —— 见 workbenchMappingUtils.resolveOntologyAttributeKey）
const attributeEditMappingDefinitions = computed(() => {
  const className = String(
    editingWorkbenchTarget.value?.objectName
    || editingWorkbenchTarget.value?.className
    || ''
  ).trim()
  const attributeName = String(editAttributeForm.name || '').trim()
  if (!className || !attributeName) return []
  return (effectiveMappingDefinitions.value || []).filter(definition => {
    const target = definition.target && typeof definition.target === 'object' ? definition.target : {}
    const targetClass = definition.targetClass
      || definition.className
      || target.entity_key
      || target.classKey
      || target.class_name
      || ''
    const targetAttribute = definition.targetAttribute
      || definition.attributeName
      || target.attribute_name
      || target.attributeName
      || ''
    return ontologyMappingTargetMatches(targetClass, targetAttribute, className, attributeName)
  })
})
const sourceSchemaTables = computed(() => {
  const rows = []
  for (const datasourceNode of treeGroups.data || []) {
    const datasourceName = datasourceNode.datasourceName || datasourceNode.title || ''
    for (const tableNode of datasourceNode.children || []) {
      if ((tableNode.nodeType || resolveNodeType(tableNode)) !== 'table') continue
      rows.push({
        key: tableNode.key,
        datasourceId: datasourceNode.datasourceId,
        datasourceName,
        datasourceType: datasourceNode.rawSource?.type || datasourceNode.datasourceType || '',
        tableName: tableNode.tableName || tableNode.title || '',
        tableRef: tableNode.tableRef || '',
        schemaName: tableNode.schemaName || '',
        tableAlias: tableNode.tableAlias || tableNode.subtitle || '',
        // 来源对象种类：视图 / SQL 数据集 / 文档数据集与物理表口径不同，必须一路带到下拉与弹框
        sourceObjectKind: tableNode.sourceObjectKind
          || tableNode.raw?.source_object_kind
          || tableNode.raw?.semantic_metadata?.source_object_kind
          || '',
        modelingStatus: tableNode.modelingStatus || tableNode.detail?.basic?.find(item => item.label === '建模状态')?.value || '',
        // 就绪摘要（用户三十七次反馈：画布上的表要看到与「数据来源」侧栏**同源**的信息 —— 类型待复核 / 身份就绪 / 映射覆盖）。
        // ⚠️ 这些计数挂在**槽节点**上（侧栏是先 `resolveTreeSlotNode(node)`＝`node.dataRef || node` 再读），
        // 所以这里两种层都读一遍，保证与侧栏同一份事实（不要在画布里另算一套启发式）。
        pendingReviewCount: Number(tableNode.dataRef?.pendingReviewCount ?? tableNode.pendingReviewCount ?? 0),
        identityUnscannedCount: Number(tableNode.dataRef?.identityUnscannedCount ?? tableNode.identityUnscannedCount ?? 0),
        identityNoIdentityCount: Number(tableNode.dataRef?.identityNoIdentityCount ?? tableNode.identityNoIdentityCount ?? 0),
        identityCandidateCount: Number(tableNode.dataRef?.identityCandidateCount ?? tableNode.identityCandidateCount ?? 0),
        mappedFieldCount: Number(tableNode.dataRef?.mappedFieldCount ?? tableNode.mappedFieldCount ?? 0),
        // 侧栏表名右边那串「9/10」是**预格式化的 mappingMeta**（画布要显示同一串，不能另算一套）
        mappingMeta: String(tableNode.dataRef?.mappingMeta || tableNode.mappingMeta || ''),
        // 建模范围：画布节点要显示"是否参与建模"徽标（与左树同一份 modelingScope）
        modelingScope: tableNode.dataRef?.modelingScope || tableNode.modelingScope || null,
        qualityBadgeText: String(tableNode.dataRef?.qualityBadge || tableNode.qualityBadge || ''),
        changeBadgeCount: Number(tableNode.dataRef?.changeCount ?? tableNode.changeCount ?? 0),
        unmappedFieldCount: Number(tableNode.dataRef?.unmappedFieldCount ?? tableNode.unmappedFieldCount ?? 0),
        qualitySummary: tableNode.qualitySummary || tableNode.detail?.qualitySummary || {},
        qualityBadge: tableNode.qualityBadge || '',
        relations: tableNode.raw?.relations || tableNode.raw?.foreign_keys || tableNode.raw?.foreignKeys || tableNode.raw?.references || [],
        raw: tableNode.raw,
        fields: (tableNode.detail?.fields || []).map(field => ({
          fieldName: field.name,
          fieldAlias: field.alias || '',
          fieldType: field.type || '',
          sampleValue: field.sampleValue ?? field.sample_value ?? field.raw?.sample_value ?? field.raw?.sampleValue ?? '',
          sampleValues: field.sampleValues || field.sample_values || field.raw?.sample_values || field.raw?.sampleValues || field.raw?.profile?.sample_values || [],
          distinctValues: field.distinctValues || field.distinct_values || field.raw?.distinct_values || field.raw?.distinctValues || field.raw?.profile?.distinct_values || [],
          enumValues: field.enumValues || field.enum_values || field.raw?.enum_values || field.raw?.enumValues || field.raw?.profile?.enum_values || field.raw?.profile?.top_values || [],
          nullable: field.nullable,
          isPrimaryKey: Boolean(field.raw?.primary_key || field.raw?.is_primary_key || field.isPrimaryKey),
          ontology: field.ontology || '',
          mappingTargets: field.mappingTargets || '',
          // ⚠️ 字段槽节点的值在 ield.dataRef 上（与表节点同源问题）：两种层都读，否则画布拿到的映射覆盖恒为 0
          mappingCount: Number(field.dataRef?.mappingCount ?? field.mappingCount ?? 0),
          mappingSummary: field.mappingSummary || '',
          mappingRules: field.mappingRules || '',
          mappings: field.mappings || [],
          // 画布字段行/状态筛选读的是这两个键：不带上就会把已忽略显示成未映射
          disposition: field.dataRef?.disposition || field.disposition || '',
          ignored: field.ignored === true,
          role: field.role || '',
          status: field.status || '',
          qualitySummary: field.qualitySummary || {},
          qualityIssues: field.qualityIssues || [],
          raw: field.raw,
        })),
      })
    }
  }
  return rows
})
/**
 * 源侧还没定唯一标识的**表数**（用户 2026-10-14：发布检查左栏要有一条建议项）。
 * 事实源就是数据来源树徽标上的三个计数之和（同一份 `treeGroups.data`，不另算一套）：
 * 「主键候选 / 身份未定 / 身份未扫描」——它们都不阻断本体发布，但同步会因缺身份规则失败。
 */
const sourceIdentityPendingCount = computed(() => (treeGroups.data || []).reduce((sum, node) => {
  const data = node?.dataRef || node || {}
  return sum
    + Number(data.identityCandidateCount || 0)
    + Number(data.identityNoIdentityCount || 0)
    + Number(data.identityUnscannedCount || 0)
}, 0))

const workbenchDatasourceCount = computed(() => {
  const treeCount = collectDataSources(treeGroups.data || []).length
  if (loadedWorkbenchTreeTabs.data || treeCount) return treeCount
  if (Number(projectStore.currentProject?.id || 0) !== projectId.value) return 0
  const projectCount = Number(projectStore.currentProject?.datasource_count || 0)
  return Number.isFinite(projectCount) ? Math.max(projectCount, 0) : 0
})
/**
 * 模块级「整幅内容页」（用户 2026-09-25）：
 * 数据来源 / 本体模型 在**已加载且一条都没有**时，右栏不再显示"左树 + 右画布"两栏，
 * 直接整幅展示平台能力并支持点击快捷添加（能力卡在 WorkbenchEmptyGuide 里）。
 * 知识资产 / 问数语义：已改成整幅清单视图（三分 TAB / 列表 + 筛选），左侧那棵树不再需要 → **始终**整幅。
 */
const workbenchModuleEmptyPage = computed(() => (
  (activeRailTab.value === 'data'
    && loadedWorkbenchTreeTabs.data === true
    && workbenchDatasourceCount.value === 0
    && sourceTreeChangeProjection.value.nodes.length === 0)
  || (activeRailTab.value === 'objects'
    // 本体树没有独立的 loadedWorkbenchTreeTabs 键（它跟着本体数据一起加载），
    // 所以这里用"首屏加载已结束"作门槛，避免加载中先闪一下能力页。
    && !workbenchInitialLoading.value
    && workbenchObjectCount.value === 0
    && workbenchRelationCount.value === 0)
  // 知识资产：三分 TAB（业务流程 / 知识素材 / 业务问题）已覆盖原左树的内容与动作。
  || activeRailTab.value === 'knowledge'
  // 问数语义：列表自带类型/状态筛选，左树与之重复且占宽度。
  || activeRailTab.value === 'analyticsSemantics'
))
/**
 * 模块功能顶栏动作清单。
 *
 * 用户 2026-10-09：**已清空** —— 原来只有数据来源模块用它，装的是项目级低频动作
 * （变更策略 / 建模范围 / 质量评估）。用户要求把这三颗挪到**数据来源树的底部**
 * （`WorkbenchResourceSidebar` 的 `.tree-config-bar`，就在「新建数据来源 / 上传文件」上方），
 * 理由是：它们是"对整棵树/整个项目"的配置，放在树底部比放在画布顶部更符合操作路径。
 * 顶栏因此不再渲染，工作台网格第 1 行自动塌成 0px（下面 gridTemplateRows 已按空清单处理）。
 * 组件与这条清单都**保留**：将来有别的模块需要在画布上方放功能入口时，直接往这里 push。
 */
const workbenchModuleToolbarActions = computed(() => [])

function handleWorkbenchModuleToolbarAction(key) {
  if (key === 'quality-assessment') { openQualityCenter(); return }
  if (key === 'modeling-scope') { dataSourceTreeActions?.openModelingScope?.(); return }
  if (key === 'configure-project-change-policy') { dataSourceTreeActions?.configureChangePolicy?.(); return }
  if (key === 'source-change-records') { openChangeTodoCenter([], 'records'); return }
  // 本体模型：底部「发布」按钮经 module-action 上来，走与画布发布按钮同一条链路
  // 用户 2026-09-25：底部「发布」点击后**先走发布检查**（治理待办中心），不再直接弹发布确认。
  // 用户 2026-10-10：「发布检查」与「版本与发布」已合并成一个宿主弹框的两个顶级 TAB，
  // 所以树底部那颗「版本」（module-action: 'version-history'）已按要求去掉，这里的分支随之删除。
  if (key === 'publish-version') {
    openGovernanceTodoCenter()
    return
  }
  if (key === 'create-datasource') { handleWorkbenchPrimaryAction({ key, eventName: 'tree-action', eventValue: 'create' }); return }
  handleWorkbenchPrimaryAction({ key, eventName: 'upload-file-datasource' })
}
const workbenchKnowledgeCount = computed(() => (
  (knowledgeAssets.value.objects || []).length
  + (knowledgeAssets.value.terms || []).length
  + (knowledgeAssets.value.rules || []).length
  + (knowledgeAssets.value.relations || []).length
  // 业务问题也是知识资产（用户 2026-09-25 归属调整）：否则"只有问题、没有别的知识资产"的
  // 项目会被误判成空模块、整棵树（含问题分组）被收掉。
  + (knowledgeAssets.value.questions || []).length
  + (knowledgeAssets.value.flows || []).length
))
const workbenchAnalyticsSemanticCount = computed(() => analyticsSemanticAssets.value.length)
const workbenchQuestionCount = computed(() => (knowledgeAssets.value.questions || []).length)
const workbenchObjectCount = computed(() => ontologyClasses.value.length)
const workbenchRelationCount = computed(() => ontologyRelationships.value.length)
const ontologyObjectTreeNodes = computed(() => (treeGroups.objects || []).flatMap(domain => domain.children || []))
const workbenchRuleCount = computed(() => ontologyObjectTreeNodes.value.reduce((sum, node) => (
  sum + Number(node.ruleStats?.total || (Array.isArray(node.children) ? node.children.length : 0))
), 0))
const workbenchRuleAttentionCount = computed(() => ontologyObjectTreeNodes.value.reduce((sum, node) => (
  sum + Number(node.ruleStats?.incomplete || 0) + Number(node.ruleStats?.unconfigured || 0)
), 0))
const modelingPlanContext = computed(() => {
  const datasourceQuality = workbenchQualitySummary.value?.datasource_quality || workbenchQualitySummary.value?.datasourceQuality || {}
  const qualityIssues = Array.isArray(workbenchQualitySummary.value?.quality_issues)
    ? workbenchQualitySummary.value.quality_issues
    : []
  const datasourceReports = Array.isArray(datasourceQuality.reports) ? datasourceQuality.reports : []
  const industryPacks = Array.isArray(projectIndustryContext.value?.packs) ? projectIndustryContext.value.packs : []
  const industryAssets = Array.isArray(projectIndustryContext.value?.assets) ? projectIndustryContext.value.assets : []
  const industryUsageSummary = industryKnowledgeUsageSummary.value?.summary || {}
  const industryUsagePacks = Array.isArray(industryKnowledgeUsageSummary.value?.packs)
    ? industryKnowledgeUsageSummary.value.packs
    : []
  const industryComparisonSummary = Object.values(industryKnowledgeComparisons.value || {}).reduce((acc, comparison) => {
    const summary = comparison?.summary || {}
    acc.matchedCount += Number(summary.matched_count || summary.matchedCount || 0)
    acc.candidateCount += Number(summary.candidate_count || summary.candidateCount || 0)
    acc.adoptedCount += Number(summary.adopted_count || summary.adoptedCount || 0)
    acc.conflictCount += Number(summary.conflict_count || summary.conflictCount || 0)
    return acc
  }, { matchedCount: 0, candidateCount: 0, adoptedCount: 0, conflictCount: 0 })
  return {
    contextLoading: resourceLoading.value || workbenchInitialLoading.value,
    resourceLoading: resourceLoading.value,
    initialLoading: workbenchInitialLoading.value,
    datasourceCount: workbenchDatasourceCount.value,
    tableCount: sourceSchemaTables.value.length,
    fieldCount: sourceSchemaTables.value.reduce((sum, table) => sum + (Array.isArray(table.fields) ? table.fields.length : 0), 0),
    knowledgeCount: workbenchKnowledgeCount.value,
    questionCount: workbenchQuestionCount.value,
    objectCount: workbenchObjectCount.value,
    relationCount: workbenchRelationCount.value,
    ruleCount: workbenchRuleCount.value,
    ruleAttentionCount: workbenchRuleAttentionCount.value,
    qualityIssueCount: qualityIssues.length,
    qualityReportCount: datasourceReports.length,
    industryKnowledgePackCount: industryPacks.length,
    industryKnowledgeAssetCount: industryAssets.length,
    industryKnowledgeTypeCounts: projectIndustryContext.value?.typeCounts || {},
    industryKnowledgeComparisonSummary: industryComparisonSummary,
    industryKnowledgeUsageSummary: industryUsageSummary,
    industryKnowledgeUsagePacks: industryUsagePacks.slice(0, 8),
    industryKnowledgePacks: industryPacks,
    industryKnowledgeAssets: industryAssets.slice(0, 12),
    qualitySummary: workbenchQualitySummary.value,
    coverageSummary: workbenchCoverageSummary.value,
    questionSummary: workbenchQuestionSummary.value,
    knowledgePreview: [
      ...(knowledgeAssets.value.objects || []),
      ...(knowledgeAssets.value.terms || []),
      ...(knowledgeAssets.value.relations || []),
      ...(knowledgeAssets.value.rules || []),
      ...(knowledgeAssets.value.flows || []),
    ].slice(0, 8),
    questionPreview: (knowledgeAssets.value.questions || []).slice(0, 8),
    objectPreview: ontologyClasses.value.slice(0, 8).map(item => ({
      key: item.key || item.name || item.class_name,
      title: item.label || item.display_name || item.name || item.class_name,
      meta: item.domain || item.domain_name || t('本体对象'),
      description: item.description || item.comment || '',
    })),
    relationPreview: ontologyRelationships.value.slice(0, 8).map(item => ({
      key: item.key || item.id || `${item.source || item.source_class}-${item.target || item.target_class}`,
      title: item.label || item.name || item.predicate || item.relation_name || t('本体关系'),
      meta: [item.source || item.source_class || item.sourceClass, item.target || item.target_class || item.targetClass].filter(Boolean).join(' -> '),
      description: item.description || item.comment || '',
    })),
    rulePreview: ontologyObjectTreeNodes.value
      .slice(0, 8)
      .map(node => ({
        key: node.key,
        title: node.title || node.name || node.label,
        meta: node.ruleStats ? t('{0} 已配置 / {1} 总数', [Number(node.ruleStats.configured || 0), Number(node.ruleStats.total || 0)]) : t('映射规则'),
        description: node.subtitle || node.description || '',
      })),
  }
})

const affectedOntologyClasses = computed(() => uniqueNonEmptyStrings(
  workbenchChanges.value.flatMap(item => item.affectedClasses || [])
))

const graphAffectedClassNames = computed(() => uniqueNonEmptyStrings([
  ...affectedOntologyClasses.value,
  ...selectedKnowledgeReferenceClassNames.value,
]))
const focusedKnowledgeGraphAssetType = computed(() => {
  if (activeRailTab.value !== 'knowledge') return ''
  const node = selectedTreeNode.value
  const nodeType = node?.nodeType || resolveNodeType(node)
  const isKnowledgeGroup = nodeType === 'knowledge-group' || nodeType === 'knowledge-asset'
  if (!isKnowledgeGroup) return ''
  // 树节点的素材类型字段在 knowledgeAssetType（payload.assetType 为兜底）
  return String(node?.knowledgeAssetType || node?.payload?.assetType || node?.assetType || '')
})
const focusedKnowledgeGraphAssetKey = computed(() => {
  if (activeRailTab.value !== 'knowledge') return ''
  const node = selectedTreeNode.value
  const nodeType = node?.nodeType || resolveNodeType(node)
  if (nodeType !== 'knowledge-asset') return ''
  const assetType = String(node?.knowledgeAssetType || node?.payload?.assetType || node?.assetType || '')
  const assetId = node?.payload?.id || node?.title || node?.payload?.displayName || node?.payload?.display_name || node?.payload?.name || ''
  if (!assetType || !assetId) return ''
  return `knowledge:${assetType}:${assetId}`
})
const focusedAnalyticsSemanticAssetKey = computed(() => {
  if (activeRailTab.value !== 'analyticsSemantics') return ''
  const node = selectedTreeNode.value
  const nodeType = node?.nodeType || resolveNodeType(node)
  if (nodeType !== 'analytics-semantic-asset') return ''
  return String(node.key || '')
})

const changeWorkbenchStats = computed(() => {
  return {
    ...summarizeWorkbenchChanges(workbenchChanges.value),
    affectedClasses: affectedOntologyClasses.value.length,
  }
})

const questionWorkbenchSummary = computed(() => ({
  ...(workbenchQuestionSummary.value || {}),
}))
const questionSupportStats = computed(() => resolveWorkbenchQuestionSupportStats(questionWorkbenchSummary.value))

const selectedNodeType = computed(() => (
  selectedWorkbenchResource.value?.nodeType
  || selectedWorkbenchResource.value?.type
  || (selectedNode.value || {}).nodeType
  || resolveNodeType(selectedNode.value)
))
const shouldShowResourceDetailPanel = computed(() => (
  isWorkbenchCanvasModule.value
  && resourcePanelOpen.value
))

function workbenchTabLabel(tabs, key, fallback = '') {
  return tabs.find(tab => tab.key === key)?.label || fallback || key || ''
}

function resolveWorkbenchPageContextEntityId(node = {}, nodeType = '') {
  const payload = node.payload || {}
  const candidate = nodeType === 'datasource'
    ? node.datasourceId || node.rawSource?.id || node.payload?.id
    : node.entityId || node.entity_id || node.attributeId || node.attribute_id
      || payload.entity_id || payload.attribute_id || payload.id
  const numericId = Number(candidate)
  return Number.isInteger(numericId) && numericId > 0 ? numericId : null
}

/** 「问题清单」子视图是否内联展示（方案 §10.6/§10.9 ⑥）：内联时画布让位给清单。 */
const showIssuesPanel = ref(false)

/**
 * 画布顶部的子视图条已移除（用户 2026-09-25：右侧顶部不再出现
 * 结构图谱 / 问答验证 / 问题清单）。
 * - 结构图谱＝本体模型面板的默认画布，本来就不需要入口；
 * - 问答验证仍在左侧资源树的「业务问题」分组里进（switchRailTab('questions')）；
 * - 问题清单改由左栏菜单项经 shell bridge 调 openOntologyIssuesView() 打开。
 */
function openOntologyIssuesView() {
  showIssuesPanel.value = true
  switchRailTab('objects')
}

/**
 * 传给面板左栏的模块列表：`questions` 已并入本体模型成为子视图（§10.3/§10.6），
 * 不再作为独立模块项（它的入口是上面的子视图标签）。配置本身不动，便于回退。
 */
const sidebarNavigationGroups = computed(() => resourceNavigationGroups
  .map(group => ({
    ...group,
    items: (group.items || []).filter(item => item.key !== 'questions'),
  }))
  .filter(group => group.items.length))

const activeWorkbenchPageContext = computed(() => {
  const activeNavigationItem = resolveResourceNavigationItem(activeRailTab.value)
  const railLabel = activeNavigationItem?.label || workbenchTabLabel(resourceTabs, activeRailTab.value, t('数据来源'))
  const availableRailTabs = resourceNavigationItems.map(item => ({
    key: item.defaultTab,
    label: item.label,
    active: item.tabKeys.includes(activeRailTab.value),
  }))
  const governanceLabel = workbenchTabLabel(governanceModalTabs, governanceTab.value, governanceTab.value)
  const selectedNode = selectedTreeNode.value || selectedWorkbenchResource.value || {}
  const entityType = selectedNodeType.value || null
  const selectedTitle = getTreeNodeTitle(selectedNode) || selectedNode.title || selectedNode.label || ''
  const activeView = activeWorkbenchGraphView.value || 'source'
  const summaryParts = [
    t('当前位于「本体工作台」左侧「{0}」TAB', [railLabel]),
    t('可用左侧入口：{0}', [availableRailTabs.map(tab => tab.label).join('、')]),
    activeView ? t('当前画布：{0}', [activeView]) : '',
    selectedTitle ? t('当前选中：{0}', [selectedTitle]) : '',
  ].filter(Boolean)
  return {
    module: 'project_workbench',
    routeName: currentRouteName.value,
    routePath: currentRoutePath.value,
    projectId: projectId.value || null,
    entityType,
    entityId: resolveWorkbenchPageContextEntityId(selectedNode, entityType),
    selection: {
      active_rail_tab: activeRailTab.value,
      active_rail_tab_label: railLabel,
      active_graph_view: activeWorkbenchGraphView.value,
      active_view: activeView,
      governance_tab: governanceTab.value,
      governance_tab_label: governanceLabel,
      selected_tree_key: selectedTreeKey.value,
      selected_node_type: selectedNodeType.value || '',
      selected_node_title: selectedTitle,
    },
    runtimeSummary: {
      ontology_id: currentOntologyId.value || null,
      active_rail_tab: activeRailTab.value,
      active_rail_tab_label: railLabel,
      active_graph_view: activeWorkbenchGraphView.value,
    },
    navigation: {
      available_rail_tabs: availableRailTabs,
    },
    filters: {
      relation_domain: relationDomainFilter.value || null,
    },
    summary: summaryParts.join('；'),
  }
})

function normalizeWorkbenchSourceFieldKey(tableName = '', fieldName = '', datasourceId = '') {
  return buildSourceFieldKey(tableName, fieldName, datasourceId)
}

function resolveFieldAdviceLocator(node = {}) {
  const nodeType = node?.nodeType || resolveNodeType(node)
  if (!['field', 'source-field'].includes(nodeType)) return null
  const payload = node.payload || {}
  const datasourceId = Number(node.datasourceId || payload.datasourceId || payload.datasource_id || 0)
  const tableName = String(node.tableName || payload.tableName || payload.table_name || '').trim()
  const fieldName = String(node.fieldName || node.title || payload.fieldName || payload.field_name || '').trim()
  if (!projectId.value || !datasourceId || !tableName || !fieldName) return null
  return {
    project_id: projectId.value,
    datasource_id: datasourceId,
    schema_name: String(node.schemaName || payload.schemaName || payload.schema_name || '').trim() || undefined,
    table_name: tableName,
    field_name: fieldName,
  }
}

function buildFieldAdviceKey(locator = null) {
  if (!locator) return ''
  return [
    locator.project_id,
    locator.datasource_id,
    locator.schema_name || '',
    locator.table_name,
    locator.field_name,
  ].join('::')
}

function unwrapFieldAdviceResponse(response) {
  return response?.data || response || {}
}

function clearFieldAdvicePollTimer(key = '') {
  const timer = fieldAdvicePollTimers.get(key)
  if (timer) window.clearTimeout(timer)
  fieldAdvicePollTimers.delete(key)
}

function clearAllFieldAdvicePollTimers() {
  Array.from(fieldAdvicePollTimers.keys()).forEach(clearFieldAdvicePollTimer)
}

function updateFieldAdviceState(key, patch = {}) {
  fieldModelingAdviceByKey[key] = {
    ...(fieldModelingAdviceByKey[key] || {}),
    ...patch,
  }
}

function scheduleFieldAdvicePoll(key, locator, requestSequence, pollCount = 0) {
  clearFieldAdvicePollTimer(key)
  if (pollCount >= FIELD_ADVICE_MAX_POLLS || selectedFieldAdviceKey.value !== key) return
  const timer = window.setTimeout(() => {
    fieldAdvicePollTimers.delete(key)
    pollFieldModelingAdvice(key, locator, requestSequence, pollCount + 1)
  }, FIELD_ADVICE_POLL_INTERVAL)
  fieldAdvicePollTimers.set(key, timer)
}

async function pollFieldModelingAdvice(key, locator, requestSequence, pollCount) {
  if (selectedFieldAdviceKey.value !== key) return
  try {
    const response = await api.aiQuickTasks.getFieldModelingAdvice(locator)
    if (fieldModelingAdviceByKey[key]?.requestSequence !== requestSequence) return
    const data = unwrapFieldAdviceResponse(response)
    updateFieldAdviceState(key, { ...data, loading: data.status === 'generating', requestSequence })
    if (data.status === 'generating') {
      scheduleFieldAdvicePoll(key, locator, requestSequence, pollCount)
    }
  } catch (error) {
    if (fieldModelingAdviceByKey[key]?.requestSequence !== requestSequence) return
    updateFieldAdviceState(key, {
      loading: false,
      status: 'failed',
      error: error?.response?.data?.detail || error?.response?.data?.message || error.message || t('字段建议状态读取失败'),
    })
  }
}

async function ensureFieldModelingAdvice(node = selectedNode.value, { force = false } = {}) {
  const locator = resolveFieldAdviceLocator(node)
  const key = buildFieldAdviceKey(locator)
  if (!locator || !key) return
  const current = fieldModelingAdviceByKey[key] || {}
  if (!force && current.status === 'ready') return
  if (!force && current.status === 'generating' && current.requestSequence) {
    scheduleFieldAdvicePoll(key, locator, current.requestSequence, 0)
    return
  }
  clearFieldAdvicePollTimer(key)
  const requestSequence = ++fieldAdviceRequestSequence
  updateFieldAdviceState(key, {
    loading: true,
    status: 'loading',
    error: '',
    requestSequence,
  })
  try {
    const response = await api.aiQuickTasks.generateFieldModelingAdvice({
      ...locator,
      force: Boolean(force),
    })
    if (fieldModelingAdviceByKey[key]?.requestSequence !== requestSequence) return
    const data = unwrapFieldAdviceResponse(response)
    updateFieldAdviceState(key, {
      ...data,
      loading: data.status === 'generating',
      requestSequence,
    })
    if (data.status === 'generating') {
      scheduleFieldAdvicePoll(key, locator, requestSequence, 0)
    }
  } catch (error) {
    if (fieldModelingAdviceByKey[key]?.requestSequence !== requestSequence) return
    updateFieldAdviceState(key, {
      loading: false,
      status: 'failed',
      error: error?.response?.data?.detail || error?.response?.data?.message || error.message || t('字段建议生成失败'),
    })
  }
}

async function adoptFieldModelingAdvice(node = selectedNode.value) {
  const locator = resolveFieldAdviceLocator(node)
  const key = buildFieldAdviceKey(locator)
  const state = key ? (fieldModelingAdviceByKey[key] || {}) : {}
  const advice = state.advice || state.data?.advice || {}
  const currentTreatment = state.current_treatment || state.data?.current_treatment || {}
  const sampleSummary = state.sample_summary || state.data?.sample_summary || {}
  if (!locator || !key) {
    message.warning(t('请先选择一个源字段'))
    return
  }
  if (!advice.summary) {
    message.warning(t('当前字段还没有可采纳的 AI 处理建议'))
    return
  }
  if (state.adopting) return

  updateFieldAdviceState(key, { adopting: true })
  openAiConversationPanel()
  try {
    await aiRuntimeStore.triggerExecution({
      projectId: locator.project_id,
      module: 'project_workbench',
      action: 'adopt_field_modeling_advice',
      actionLabel: t('采纳字段 AI 处理建议'),
      instruction: [
        t('请采纳字段“{0}.{1}”的 AI 处理建议。', [locator.table_name, locator.field_name]),
        t('请先重新读取当前项目事实，再通过受治理工具更新必要的本体属性、字段映射和映射规则，并完成验证后说明变更。'),
        t('页面建议仅作为参考依据；如果依据不足、建议已过期或修改范围存在歧义，请先在会话中说明并询问，不要强行修改。'),
      ].join('\n'),
      params: {
        project_id: locator.project_id,
        datasource_id: locator.datasource_id,
        schema_name: locator.schema_name || null,
        table_name: locator.table_name,
        field_name: locator.field_name,
        field_advice: {
          current_treatment: currentTreatment,
          advice,
          sample_scope: sampleSummary.scope || {},
          evidence_fingerprint: state.evidence_fingerprint || state.data?.evidence_fingerprint || '',
          generated_at: state.generated_at || state.data?.generated_at || null,
        },
      },
      executionContext: {
        source: 'project_workbench.field_modeling_advice',
        module: 'project_workbench',
        action: 'adopt_field_modeling_advice',
        project_id: locator.project_id,
        datasource_id: locator.datasource_id,
        schema_name: locator.schema_name || null,
        table_name: locator.table_name,
        field_name: locator.field_name,
      },
    })
  } catch (error) {
    console.error('Failed to adopt field modeling advice:', error)
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('字段建议处理启动失败'))
  } finally {
    updateFieldAdviceState(key, { adopting: false })
  }
}

const selectedSourceFieldKey = computed(() => {
  const node = selectedTreeResourceNode.value
  return (node?.nodeType || resolveNodeType(node)) === 'field'
    ? normalizeWorkbenchSourceFieldKey(node.tableName, node.title, node.datasourceId)
    : ''
})
const selectedFieldAdviceLocator = computed(() => resolveFieldAdviceLocator(selectedNode.value))
const selectedFieldAdviceKey = computed(() => buildFieldAdviceKey(selectedFieldAdviceLocator.value))
const selectedFieldModelingAdviceState = computed(() => (
  fieldModelingAdviceByKey[selectedFieldAdviceKey.value] || { status: 'idle', loading: false }
))
const selectedSourceTableKey = computed(() => {
  const node = selectedTreeResourceNode.value
  const nodeType = node?.nodeType || resolveNodeType(node)
  if (nodeType === 'table') return [node.datasourceId || '', node.tableName || node.title || ''].join('::')
  if (nodeType === 'field') return [node.datasourceId || '', node.tableName || ''].join('::')
  return ''
})
const highlightedSourceTableKeys = computed(() => {
  const className = selectedOntologyObjectName.value
  if (!className) return []
  const sourceTableNames = collectOntologyObjectSourceTableNames(className)
  if (!sourceTableNames.length) return []
  const normalizedNames = new Set(sourceTableNames.map(normalizeSourceTableName).filter(Boolean))
  return sourceSchemaTables.value
    .filter(table => normalizedNames.has(normalizeSourceTableName(table.tableName)) || normalizedNames.has(normalizeSourceTableName(table.tableRef)))
    .map(table => [table.datasourceId || '', table.tableName || table.tableRef || ''].join('::'))
    .filter(Boolean)
})
const highlightedSourceFieldKeys = computed(() => (
  (attributeSourceFocus.value?.fields || [])
    .map(field => buildSourceFieldKey(field.tableName, field.fieldName, field.datasourceId || field.datasource_id))
    .filter(Boolean)
))
const selectedDrawerTypeLabel = computed(() => {
  const detailLabels = {
    datasource: t('数据来源详情'),
    table: '表详情',
    field: '字段详情',
    'source-table': t('表详情'),
    'source-field': t('字段详情'),
    'knowledge-asset': t('知识资产详情'),
    'knowledge-flow-node': t('流程节点详情'),
    'knowledge-flow-edge': t('流程流转详情'),
    'analytics-semantic-group': t('语义分类详情'),
    'analytics-semantic-asset': t('语义资产详情'),
    'business-question': t('业务问题详情'),
    'ontology-domain': t('业务域详情'),
    'ontology-object': t('本体对象详情'),
    'ontology-attribute': t('本体属性详情'),
    'ontology-relation': t('本体关系详情'),
    generic: t('资源详情'),
  }
  return detailLabels[selectedNodeType.value] || t('资源详情')
})
const selectedOntologyObjectName = computed(() => {
  const node = selectedTreeResourceNode.value
  if (activeRailTab.value === 'objects' && (node?.nodeType || resolveNodeType(node)) === 'ontology-object') {
    return node.className || node.payload?.class_name || ''
  }
  const selected = selectedWorkbenchResource.value || selectedNode.value || {}
  return (selected.nodeType || resolveNodeType(selected)) === 'ontology-object'
    ? (selected.className || selected.payload?.class_name || selected.key || '')
    : ''
})

function normalizeSourceTableName(value = '') {
  return String(value || '').trim().split('.').pop().toLowerCase()
}

function collectOntologyObjectSourceTableNames(className = '') {
  if (!String(className || '').trim()) return []
  const names = []
  const cls = ontologyClasses.value.find(item => ontologyClassMatches(item, className))
  if (cls) {
    names.push(...(Array.isArray(cls.source_tables) ? cls.source_tables : []))
    names.push(cls.source_table, cls.table_name)
    for (const attr of cls.attributes || []) {
      names.push(attr.source_table, attr.table_name)
      if (Array.isArray(attr.source_fields)) {
        names.push(...attr.source_fields.map(item => typeof item === 'string' ? attr.source_table : item.table_name || item.source_table || item.tableName))
      }
    }
  }
  for (const mapping of effectiveMappingDefinitions.value || []) {
    const target = mapping.target && typeof mapping.target === 'object' ? mapping.target : {}
    const targetClass = mapping.targetClass
      || mapping.className
      || target.entity_key
      || target.entityKey
      || target.class_name
      || target.className
      || ''
    if (!ontologyClassMatches(targetClass, className)) continue
    if (Array.isArray(mapping.sourceFields)) names.push(...mapping.sourceFields.map(item => item.tableName || item.table_name || item.table))
    if (Array.isArray(mapping.source_fields)) names.push(...mapping.source_fields.map(item => item.tableName || item.table_name || item.table))
    names.push(mapping.sourceTable, mapping.source_table, mapping.source?.table_name)
  }
  return uniqueNonEmptyStrings(names)
}

const effectiveInspectorTabs = computed(() => (
  ['ontology-relation', 'ontology-relation-group'].includes(selectedNodeType.value) ? [{ key: 'detail', label: t('详情') }]
      : selectedNodeType.value === 'business-question' ? [{ key: 'detail', label: t('概览') }]
      : ['analytics-semantic-group', 'analytics-semantic-asset'].includes(selectedNodeType.value) ? [{ key: 'detail', label: t('概览') }]
      : ['knowledge-flow-node', 'knowledge-flow-edge'].includes(selectedNodeType.value) ? [{ key: 'detail', label: t('详情') }]
      : selectedNodeType.value === 'knowledge-group' ? knowledgeGroupInspectorTabs
      : selectedNodeType.value === 'knowledge-asset' ? knowledgeInspectorTabs
        : selectedNodeType.value === 'ontology-object' ? ontologyObjectInspectorTabs
        : inspectorHistoryHiddenNodeTypes.has(selectedNodeType.value) ? inspectorTabs.filter(tab => tab.key !== 'history' && (tab.key !== 'issues' || issueInspectorNodeTypes.has(selectedNodeType.value)))
        : inspectorTabs.filter(tab => tab.key !== 'issues' || issueInspectorNodeTypes.has(selectedNodeType.value))
))
const hideInspectorTabs = computed(() => (
  ['ontology-relation', 'ontology-relation-group'].includes(selectedNodeType.value)
  || ['analytics-semantic-group', 'analytics-semantic-asset'].includes(selectedNodeType.value)
  || selectedNodeType.value === 'business-question'
  || selectedNodeType.value === 'knowledge-asset'
  || ['knowledge-flow-node', 'knowledge-flow-edge'].includes(selectedNodeType.value)
))
const effectiveInspectorTabKeys = computed(() => effectiveInspectorTabs.value.map(tab => tab.key))
const contextTab = computed(() => {
  if (hideInspectorTabs.value) return 'detail'
  if (effectiveInspectorTabKeys.value.includes(inspectorTab.value)) return inspectorTab.value
  return effectiveInspectorTabKeys.value[0] || 'detail'
})
const drawerSectionBuilder = computed(() => createWorkbenchDrawerSectionBuilder({
  resolveNodeType,
  resolveChangesForNode,
  normalizeSourceFields,
  effectiveMappingDefinitions,
  resolveConfiguredRuleStatus,
  ontologyClasses,
  ontologyRelationships,
  sourceSchemaTables,
  buildRelationGroupKey,
  hasFieldMappingEvidence,
  changeWorkbenchStats,
  affectedOntologyClasses,
  workbenchQualitySummary,
  workbenchCoverageSummary,
  workbenchQuestionSummary,
  workbenchVersionHistory,
  workbenchRestoreHistory,
  workbenchLatestRollback,
  workbenchReleaseCandidates,
  workbenchValidationSnapshots,
  workbenchActiveValidationSnapshot,
  workbenchValidationFindings,
  workbenchValidationFindingsByCandidate,
  workbenchValidationLoadingByCandidate,
  workbenchValidationErrorsByCandidate,
  workbenchLifecycleSummary,
  workbenchChanges,
  governancePermissions,
  governanceIssueIndex,
  ontologyLocks,
  projectId: projectId.value,
  ontologyId: currentOntologyId.value,
  knowledgeAssets,
  uniqueNonEmptyStrings,
  getModelingReport: () => currentModelingReport.value,
  refreshObjectReport: refreshWorkbenchOntology,
}))
const workbenchResourceBuilders = computed(() => createWorkbenchResourceBuilders({
  dataAccessStore,
  projectId,
  fieldMappingDefinitions,
  fieldMappingIgnoredIndex,
  fieldMappingRawDefinitions,
  knowledgeAssets,
  ontologyClasses,
  ontologyRelationships,
  ontologyModelJson,
  currentOntologyId,
  workbenchCoverageSummary,
  workbenchQuestionSummary,
  datasourceActionContext,
}))
const workbenchTreeNavigation = createWorkbenchTreeNavigation({
  activeRailTab,
  expandedKeysByTab,
  selectedTreeKey,
  selectedTreeNode,
  treeGroups,
  normalizeMappingDefinitions,
  fieldMappingDefinitions,
  nextTick,
  hydrateObjectAttributes: object => hydrateOntologyObjectAttributes(object),
})
const {
  flattenTree,
  findNodeInTree,
  findNodePathInTree,
  expandTreeNodePath,
  escapeTreeNodeKey,
  scrollTreeNodeIntoView,
  findOntologyAttributeTreeNode,
  findOntologyObjectTreeNode,
  collectAttributeSourceFieldCandidates,
  findSourceFieldTreePathForAttribute,
  findSourceTableTreeNode,
  findSourceFieldTreeNode,
  revealSourceTreeNodesForAttribute,
  revealSourceTreeNodeForAttribute,
  buildStructureFocusFromTreeNode,
} = workbenchTreeNavigation
const workbenchTreeDisplay = createWorkbenchTreeDisplay({
  buildSourceFieldDragPayload,
  ontologyModelJson,
  openRightContextPanel,
  resolveNodeType,
  resolveOntologyDomainColor,
  selectTreeNode: node => selectTreeNode(node),
})
const {
  compactTreeSubtitle,
  getTreeMappingChipTooltip,
  getTreeNodeAlias,
  getTreeNodeDomainColor,
  getTreeNodeIconKey,
  getTreeNodeMetaText,
  getTreeNodeSubtitle,
  getTreeNodeTitle,
  getTreeNodeType,
  getTreeTypeReviewBadgeLabel,
  getTreeTypeReviewBadgeTooltip,
  getTreeTypeReviewCount,
  getTreeIdentityBadges,
  getTreeReadinessBadges,
  getTreeReadinessOverflowBadges,
  handleTreeMappingChipClick,
  handleTreeNodeDragStart,
  handleTreeTitleClick,
  isTreeFieldMapped,
  isTreeFieldIgnored,
  renderRailIconKey,
  resolveTreeSlotNode,
} = workbenchTreeDisplay

function handleWorkbenchTreeTitleClick(node, event) {
  if (event?.target?.closest?.('[data-tree-row-action="true"]')) {
    return
  }
  // 表行：Ctrl(⌘) 点击多选、Shift 点击区间扩选（用户 2026-09-29）。
  // 多选只累积选择，不改变右侧详情焦点——用户还在挑表，不该被详情浮框打断。
  if (isSourceTableNode(node) && (event?.ctrlKey || event?.metaKey)) {
    event?.preventDefault?.()
    event?.stopPropagation?.()
    toggleSourceTableSelection(node)
    return
  }
  if (isSourceTableNode(node) && event?.shiftKey) {
    event?.preventDefault?.()
    event?.stopPropagation?.()
    extendSourceTableSelection(node)
    return
  }
  // 普通点击 = 只选这一项：清掉多选，避免「以为只选了一张、其实整批」的误操作
  if (sourceTableSelection.value.length) clearSourceTableSelection()
  handleTreeTitleClick(node, event)
}

function openObjectIdentityRuleEditorFromCanvas(resource = {}) {
  const payload = resource.payload || {}
  const objectName = String(resource.className || payload.className || payload.class_name || '').trim()
  const attributeName = String(resource.attributeName || payload.attributeName || payload.attribute_name || '').trim()
  if (!objectName) {
    message.warning(t('缺少本体对象，无法调整身份规则'))
    return
  }
  const cls = ontologyClasses.value.find(item => ontologyClassMatches(item, objectName)) || {}
  const attrs = Array.isArray(cls.attributes) ? cls.attributes : []
  const normalizedAttributeName = attributeName.toLowerCase()
  const attr = attrs.find(item => (
    String(item.attr_key || item.name || item.attributeName || '').toLowerCase() === normalizedAttributeName
  )) || attrs.find(item => item.is_primary_key || item.primary_key || item.is_pk) || {}
  const finalAttributeName = String(attr.attr_key || attr.name || attributeName || 'id').trim()
  const identityRule = payload.identity_rule || cls.identity_rule || cls.primary_key_rule || cls.id_rule || attr.identity_rule || null

  editAttributeForm.name = finalAttributeName
  editAttributeForm.alias = String(attr.alias || attr.name_zh || attr.display_name || attr.label || finalAttributeName || t('唯一标识')).trim()
  editAttributeForm.type = String(attr.type || attr.data_type || 'string').trim() || 'string'
  editAttributeForm.is_pk = true
  editAttributeForm.is_nullable = false
  editAttributeForm.description = String(attr.description || resource.description || t('对象实例唯一标识，由对象身份规则统一维护。')).trim()
  editAttributeForm.source_table = String(attr.source_table || attr.table_name || identityRule?.primary_source_table || '').trim()
  editAttributeForm.source_field = String(attr.source_field || identityRule?.source_fields?.[0] || '').trim()
  editAttributeForm.identity_rule = identityRule
  // 画布上的「身份规则」入口也走这个属性弹框：一并装载对象级身份视图
  loadAttributeIdentityForm(objectName, identityRule)
  setEditAttributeContractForm({
    ...attr,
    nullable: false,
    required: true,
    constraint_spec: {
      ...(attr.constraint_spec || {}),
      null_policy: { ...(attr.constraint_spec?.null_policy || {}), allowed: false },
    },
  })
  editingWorkbenchTarget.value = {
    type: 'ontology-attribute',
    objectName,
    attributeName: finalAttributeName,
    title: editAttributeForm.alias || finalAttributeName || t('身份规则'),
    summary: t('身份规则 · 对象级维护'),
    payload: {
      ...attr,
      identity_rule: identityRule,
    },
  }
  attributeEditModalOpen.value = true
}

const workbenchGraphInteractions = createWorkbenchGraphInteractions({
  activeRailTab,
  activeWorkbenchGraphView,
  buildRelationKey,
  buildStructureFocusFromTreeNode,
  editDrawerOpen,
  editingWorkbenchTarget,
  expandedKeysByTab,
  findOntologyAttributeTreeNode,
  findOntologyObjectTreeNode,
  findNodePathInTree,
  findSourceTableTreeNode,
  findSourceFieldTreeNode,
  expandTreeNodePath,
  scrollTreeNodeIntoView,
  graphCanvasRef,
  inspectorTab,
  inspectorTabKeys: allInspectorTabKeys,
  lastKnownWorkbenchGraphView,
  openRightContextPanel,
  pendingStructureFocus,
  resourcePanelOpen,
  relationDomainFilter,
  revealSourceTreeNodesForAttribute,
  // 定位/选中数据来源树节点时确保资源栏在场（用户可能刚把它收起过）
  revealResourcePane: () => updateLeftPanelState('reveal-resource-pane'),
  resolveNodeType,
  openObjectIdentityRuleEditor: openObjectIdentityRuleEditorFromCanvas,
  selectedKnowledgeReferenceClassNames,
  selectedOntologyRelationGroupKey,
  selectedOntologyRelationKey,
  selectedTreeKey,
  selectedTreeNode,
  selectedWorkbenchResource,
  nextTick,
  showTransientKnowledgeGraphTab,
  attributeSourceFocus,
  structureFocus,
  structureFocusRevision,
  treeIndex,
})
const {
  applyStructureFocus,
  clearAttributeSourceFocus,
  handleGraphAttributeDetail,
  handleGraphDetail,
  handleGraphEditor,
  handleGraphStructureFocus,
  handleTreeSelect,
  handleWorkbenchGraphViewChange,
  revealPendingStructureFocus,
  selectTreeNode,
  setWorkbenchResource,
  syncKnowledgeGraphFromTreeSelection,
  syncOntologyGraphFromTreeSelection,
  syncRelationGraphFromTreeSelection,
} = workbenchGraphInteractions
const workbenchOntologyTreeActions = createWorkbenchOntologyTreeActions({
  graphCanvasRef,
  getTreeNodeType,
  openRightContextPanel,
  openWorkbenchAttributeEditor,
  resolveTreeSlotNode,
  selectTreeNode,
})
const {
  handleCreateOntologyFromTree,
  handleDeleteOntologyFromTree,
  handleEditOntologyFromTree,
  // 树行动作仍由 workbenchOntologyTreeActions 承载；下面只把「锁定 / 解锁」两个动作
  // 在同一入口名（handleOntologyTreeRowAction）上先拦下来，既有调用点与命名都不变。
  handleOntologyTreeRowAction: runOntologyTreeRowAction,
  handleViewOntologyFromTree,
  isOntologyActionNode,
} = workbenchOntologyTreeActions

// ── 本体锁定（用户 2026-10-01）────────────────────────────────────
// 口径：docs/architecture/2026-10-01-本体锁定与写门禁口径.md。
// 前端只负责"提请求 + 显示状态"；写门禁在后端，AI 没有解锁入口。
const {
  ontologyLocks,
  ontologyLocksLoading,
  loadOntologyLocks,
  lockOntologyTargets,
  unlockOntologyTargets,
} = useWorkbenchOntologyLocks({
  resolveProjectId: () => projectId.value,
  resolveOntologyId: () => currentOntologyId.value,
})
const ontologyLockModal = ref({ open: false, mode: 'lock', targets: [] })
const ontologyLockRowsForModal = computed(() => buildOntologyLockRows(ontologyLocks.value, activeTreeData.value || []))

// 换项目/换本体即重新拉锁定清单：不依赖某一条加载链路是否被走到，
// 否则会出现"界面说没锁、后端照样拒写"的口径分裂。
watch(
  () => [projectId.value, currentOntologyId.value],
  ([pid, ontologyId]) => {
    if (!pid || !ontologyId) {
      ontologyLocks.value = []
      return
    }
    void loadOntologyLocks(pid, ontologyId)
  },
  { immediate: true },
)

function openOntologyLockModalForTargets(targets = []) {
  if (!governancePermissions.value?.canEdit) {
    message.warning(t('当前账号没有本体编辑权限，无法锁定'))
    return
  }
  const list = (targets || []).filter(item => item?.target_type && item?.target_key)
  if (!list.length) {
    message.warning(t('该内容不支持锁定'))
    return
  }
  ontologyLockModal.value = { open: true, mode: 'lock', targets: list }
}

function openOntologyLockManage() {
  void loadOntologyLocks()
  ontologyLockModal.value = { open: true, mode: 'list', targets: [] }
}

/** 树行的加/解锁；其余动作原样交给既有实现（runOntologyTreeRowAction），不在这里复制一套树动作。 */
function handleOntologyTreeRowAction(action, node, event) {
  if (action === 'lock' || action === 'unlock') {
    const data = typeof resolveTreeSlotNode === 'function' ? resolveTreeSlotNode(node) : (node?.dataRef || node)
    const target = resolveOntologyLockTarget(data)
    if (!target) {
      message.warning(t('该内容不支持锁定'))
      return
    }
    if (action === 'lock') openOntologyLockModalForTargets([target])
    else void unlockOntologyTargets([{ target_type: target.target_type, target_key: target.target_key }])
    return
  }
  runOntologyTreeRowAction(action, node, event)
}

function handleOntologyLockBatch(payload = {}) {
  const targets = payload.targets || []
  if (!targets.length) return
  if (payload.action === 'lock') {
    openOntologyLockModalForTargets(targets)
    return
  }
  void unlockOntologyTargets(targets.map(item => ({
    target_type: item.target_type,
    target_key: item.target_key,
  })))
}

async function submitOntologyLock({ targets, reason, cascade, allow_extend }) {
  const ok = await lockOntologyTargets(targets, { reason, cascade, allow_extend })
  if (ok) ontologyLockModal.value = { open: false, mode: 'lock', targets: [] }
}

async function submitOntologyUnlock(targets) {
  // 清单模式下不关弹框：解锁后刷新清单，被上级挡住没解开的项留在原地给用户看。
  await unlockOntologyTargets(targets)
}

/** 画布框选批量加/解锁：画布节点就是本体对象，选中多个即批量锁多个对象。 */
function handleOntologyLockSelection(payload = {}) {
  const targets = (payload.items || [])
    .map(raw => resolveOntologyLockTarget({
      nodeType: 'ontology-object',
      title: raw?.class_alias || raw?.alias || raw?.class_name || raw?.name || '',
      payload: raw || {},
    }))
    .filter(Boolean)
  if (!targets.length) {
    message.warning(t('选中的节点里没有可锁定的本体对象'))
    return
  }
  if (payload.action === 'lock') {
    openOntologyLockModalForTargets(targets)
    return
  }
  void unlockOntologyTargets(targets.map(item => ({
    target_type: item.target_type,
    target_key: item.target_key,
  })))
}
const workbenchDatasourceActions = createWorkbenchDatasourceActions({
  Modal,
  api,
  aiRuntimeStore,
  dataAccessStore,
  message,
  projectId,
  activeRailTab,
  aiCollapsed,
  creatingDatasource,
  templateCheckLoading,
  templateCheckResults,
  datasourceModalMode,
  editingDatasource,
  rightPanelMode,
  selectedTreeKey,
  selectedTreeNode,
  selectedWorkbenchResource,
  showDatasourceModal,
  showFileDatasourceUploadModal,
  treeGroups,
  createConversation,
  loadWorkbenchResources,
  openAiConversationPanel,
  openRightContextPanel,
  resolveTreeSlotNode,
  // 文件接入已收敛为「AI 接入（Harness 对话）」+「确定性接入（模板）」两条路径，
  // 不再注入 ai_assisted 启发式流水线；未注入 startFileOnboarding 时，
  // handleUploadFileDatasources 会回退到 startUploadedFilesHarnessAnalysis。
  startKnowledgeExtractionPipeline: startKnowledgeExtractionPipelineForUploads,
  openStructureRecognitionProgress,
  openTemplateIngestProgress,
  fileUploadProgress,
})
const {
  openAiWorkbenchForDatasourceTask,
  prefillAiWorkbenchForDatasourceTask,
  collectDataSources,
  findDatasourceNodeById,
  openCreateDatasourceModal,
  openFileDatasourceUploadModal,
  handleCreateDatasource,
  handleUploadFileDatasources,
  handleUploadTemplateExcel,
  handleCheckTemplateExcel,
  handleImportTemplateExcel,
  openEditDatasourceModal,
  handleUpdateDatasource,
  handleDatasourceRowAction,
  confirmDeleteDatasource,
} = workbenchDatasourceActions

// 文件上传弹框 ↔ 新增数据来源弹框 相互打通：
// 上传弹框的「关系型数据库 / API 接口」快捷按钮切到新增数据来源弹框并预选类型；
// 新增数据来源弹框的「上传文件型数据来源 / 文档」入口切回上传弹框。
watch(showDatasourceModal, (open) => {
  if (!open) datasourcePreferredType.value = ''
})

function openDatasourceFromFileModal(preferredType = '') {
  datasourcePreferredType.value = preferredType
  showFileDatasourceUploadModal.value = false
  openCreateDatasourceModal()
}

function openFileUploadFromDatasourceModal() {
  showDatasourceModal.value = false
  openFileDatasourceUploadModal()
}

// 逻辑数据集入口：从「新增数据来源」弹框切到只读 SQL 数据集弹框（目标 ⑤ 的用户可达入口）
function openSqlDatasetFromDatasourceModal() {
  showDatasourceModal.value = false
  showSqlDatasetModal.value = true
}

async function handleSqlDatasetSaved() {
  showSqlDatasetModal.value = false
  activeRailTab.value = 'data'
  try {
    await loadWorkbenchResources()
  } catch (error) {
    console.warn('Failed to refresh workbench resources after SQL dataset creation:', error)
  }
}

const contextSections = computed(() => drawerSectionBuilder.value.buildDrawerSections(selectedNode.value, contextTab.value, {
  fieldModelingAdvice: selectedFieldModelingAdviceState.value,
}))
const governanceSections = computed(() => {
  if (governanceTab.value === 'decision-trace') {
    return drawerSectionBuilder.value.buildModelingDecisionTraceSections(modelingDecisionTrace.value)
  }
  if (governanceTab.value === 'working') {
    // 草稿 TAB：草稿状态卡片 + 变更内容列表。
    // 「发布检查」不再在此重复展示——已收敛到本体治理待办中心（同一检查口径）。
    return drawerSectionBuilder.value.buildWorkingCopyDrawerSections()
  }
  if (governanceTab.value === 'published') {
    return drawerSectionBuilder.value.buildVersionDrawerSections(undefined, 'governancePublished')
  }
  return drawerSectionBuilder.value.buildVersionDrawerSections(undefined, 'governanceCandidates')
})
const modelingReportPanelData = computed(() => buildModelingReportPanelData())
const modelingReportModalOpen = ref(false)
// 2026-10-14：`modelingHealthScore` 计算属性随「删掉建模质量总分」一起移除
// （本体模型左下角状态条与发布检查左栏都不再显示总分；建模报告面板仍按需读同一份数据）。
const fieldCoverageRate = computed(() => {
  const total = Number(modelingReportPanelData.value.totalFieldCount || 0)
  if (total <= 0) return null
  const value = Number(modelingReportPanelData.value.fieldCoverage)
  return Number.isFinite(value) ? value : null
})

// 发布检查关心的是“源字段是否都处置过”（未处置会阻断发布），
// 不是“有多少源字段真的建成了属性”。统一显示源字段处置率，字段覆盖率只作为建模侧参考。
const sourceDispositionRate = computed(() => {
  const source = workbenchCoverageSummary.value?.source_coverage
  const total = Number(source?.total_field_count || 0)
  if (total <= 0) return null
  const value = Number(source?.handled_rate)
  if (Number.isFinite(value)) return Math.round(value * 10) / 10
  const handled = Number(source?.handled_field_count || 0)
  return Math.round((handled / total) * 1000) / 10
})

const sourceDispositionUnhandledCount = computed(() => {
  const source = workbenchCoverageSummary.value?.source_coverage
  return Math.max(0, Number(source?.unhandled_field_count || 0))
})

const attributeMappingRate = computed(() => {
  const summary = workbenchCoverageSummary.value
  if (!currentOntologyId.value || Number(summary.ontology_id) !== currentOntologyId.value) return null
  return summary.attribute_mapping?.mapping_rate ?? null
})

// 2026-11-06（用户拍板）：待提交版本必须是「当前草稿仍能发布」的版本。
// 候选创建后草稿又有新变更 ⇒ 该候选已过期，不能再当作可发布版本参与发布流程/角标。
function releaseCandidateMatchesWorkingCopy(candidate = {}) {
  const alignment = candidate?.working_copy_alignment
  if (!alignment || typeof alignment !== 'object') return true
  return alignment.matches_working_copy !== false
}

function isActionableReleaseCandidate(candidate = {}) {
  return ['validating', 'pending_confirmation', 'pending_review', 'approved'].includes(
    String(candidate?.status || '').toLowerCase(),
  ) && releaseCandidateMatchesWorkingCopy(candidate)
}

const pendingGovernanceCandidateCount = computed(() => (
  (workbenchReleaseCandidates.value || []).filter(isActionableReleaseCandidate).length
))

// 待办中心「发布进度引导」第⑤步：待确认/待审核的发布候选版本
const pendingCandidate = computed(() => (workbenchReleaseCandidates.value || []).find(isActionableReleaseCandidate) || null)
const pendingCandidateVersion = computed(() => String(pendingCandidate.value?.version || ''))
const pendingCandidatePhase = computed(() => pendingCandidate.value ? releaseCheckPhase(pendingCandidate.value) : '')

/**
 * 「本体有未发布的结构变更」提示（治理待办 ontology_pending_publish）。
 *
 * 口径（2026-09-16 用户拍板，2026-09-18 复核）：
 *   源结构变更（DDL drift）→ 变更待办提案 → AI/人工融合 → **本体变更** ← 也来自直接编辑本体
 *   → 发布候选（publish_release_candidate）→ 下游数据同步（trigger=on_ontology_change）。
 * 也就是说「本体变更」是两条路的汇合点，而**变更待办只承载数据来源侧队列**，本体侧编辑不会
 * 产生变更待办条目。所以这里把后端算好的那条提示透传进变更待办中心，避免用户在
 * 「变更待办 0 条」时误以为一切都处理完了。计数与文案都来自后端（build_structure_change_intents），
 * 前端不重算，避免两处口径漂移。
 */
const ontologyPendingPublishTodo = computed(() => {
  const item = (governanceTodoSummary.value.items || []).find(
    entry => !entry.ignored && entry.todo_key === 'ontology_pending_publish',
  )
  if (!item) return null
  return { title: String(item.title || '').trim() }
})

function handleChangeCenterGotoPublish() {
  changeTodoCenterOpen.value = false
  openGovernanceModal('candidates')
}

function normalizeSourceFields(definition = {}) {
  return workbenchResourceBuilders.value.normalizeSourceFields(definition)
}

function resolveConfiguredRuleStatus(...ruleCandidates) {
  return workbenchResourceBuilders.value.resolveConfiguredRuleStatus(...ruleCandidates)
}

function normalizeMappingDefinitions(definitions = []) {
  return workbenchResourceBuilders.value.normalizeMappingDefinitions(definitions)
}

function buildSourceFieldDragPayload(node = {}) {
  return workbenchResourceBuilders.value.buildSourceFieldDragPayload(node)
}

function buildPreviewTableKey(table = {}) {
  return workbenchResourceBuilders.value.buildPreviewTableKey(table)
}

function resolveDatasourceActionTooltip(action = {}) {
  return workbenchResourceBuilders.value.resolveDatasourceActionTooltip(action)
}

const buildDatasourceTree = (projectIdValue, options = {}) => workbenchResourceBuilders.value.buildDatasourceTree(projectIdValue, options)

async function loadFieldMappingDefinitions(projectIdValue, ontologyIdValue = currentOntologyId.value, options = {}) {
  return workbenchResourceBuilders.value.loadFieldMappingDefinitions(projectIdValue, ontologyIdValue, options)
}

const buildKnowledgeTree = (projectIdValue, ontologyIdValue = currentOntologyId.value, options = {}) => (
  workbenchResourceBuilders.value.buildKnowledgeTree(projectIdValue, ontologyIdValue, options)
)
const buildAnalyticsSemanticTree = (projectIdValue) => workbenchResourceBuilders.value.buildAnalyticsSemanticTree(projectIdValue)
const buildQuestionTree = () => workbenchResourceBuilders.value.buildQuestionTree()

async function loadWorkbenchQualitySummary(projectIdValue = projectId.value, ontologyIdValue = currentOntologyId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const ontologyId = Number(ontologyIdValue || 0)
  const requestId = ++workbenchQualityRequestId
  const isCurrent = () => requestId === workbenchQualityRequestId && isWorkbenchContextCurrent(pid, ontologyId, lifecycle)
  if (!pid || !ontologyId) {
    if (isCurrent()) workbenchQualitySummary.value = {}
    return
  }
  if (!isCurrent()) return
  workbenchQualityLoading.value = true
  try {
    await loadGovernanceTodosShared(pid, ontologyId, {
      details: governanceTodoCenterOpen.value || ontologyIssuesModalOpen.value,
    })
    if (isCurrent() && governanceTodoSummary.value.quality) {
      workbenchQualitySummary.value = governanceTodoSummary.value.quality
    }
  } catch (error) {
    console.error('Failed to load workbench quality summary:', error)
    if (isCurrent()) workbenchQualitySummary.value = {
      ontology_quality: { score: 0, level: 'unknown', status: t('质量检查加载失败') },
      mapping_quality: {},
      datasource_quality: { reports: [] },
      quality_issues: [{
        category: t('系统'),
        severity: 'warning',
        title: t('质量检查加载失败'),
        suggestion: error?.message || t('请稍后重试，或检查后端质量接口。'),
      }],
    }
  } finally {
    if (isCurrent()) workbenchQualityLoading.value = false
  }
  // 质量与待办来自同一个版本化检查结果，不再请求第二个重聚合接口。
}

async function loadWorkbenchCoverageSummary(projectIdValue = projectId.value, ontologyIdValue = currentOntologyId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const ontologyId = Number(ontologyIdValue || 0)
  if (!isWorkbenchContextCurrent(pid, ontologyId, lifecycle)) return
  const requestId = ++workbenchCoverageRequestId
  const isCurrent = () => requestId === workbenchCoverageRequestId && isWorkbenchContextCurrent(pid, ontologyId, lifecycle)
  if (!pid || !ontologyId) {
    workbenchCoverageSummary.value = {}
    workbenchCoverageLoading.value = false
    return
  }
  workbenchCoverageLoading.value = true
  try {
    const response = await api.ontology.getWorkbenchCoverageSummary(ontologyId, pid)
    if (isCurrent()) workbenchCoverageSummary.value = response?.data || response || {}
  } catch (error) {
    console.error('Failed to load workbench coverage summary:', error)
    if (isCurrent()) workbenchCoverageSummary.value = {
      source_coverage: {
        total_field_count: 0,
        mapped_field_count: 0,
        hidden_field_count: 0,
        modeled_field_count: 0,
        handled_field_count: 0,
        unmapped_field_count: 0,
        unhandled_field_count: 0,
        coverage_rate: 0,
        rule_missing_count: 0,
        status: 'error',
      },
      attribute_coverage: {
        total_attribute_count: 0,
        mapped_attribute_count: 0,
        unmapped_attribute_count: 0,
        unresolved_attribute_count: 0,
        coverage_rate: 0,
      },
      table_coverage: [],
      coverage_gaps: [{
        category: t('系统'),
        severity: 'warning',
        title: t('字段覆盖加载失败'),
        suggestion: error?.message || t('请稍后重试，或检查后端字段覆盖接口。'),
      }],
    }
  } finally {
    if (isCurrent()) workbenchCoverageLoading.value = false
  }
}

async function loadModelingScope(projectIdValue = projectId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const isCurrent = () => isWorkbenchProjectCurrent(pid, lifecycle)
  if (!pid || !isCurrent()) return modelingScopePayload.value
  try {
    const response = await api.dataAccess.getModelingScope(pid)
    const payload = response?.data || response || {}
    if (isCurrent()) {
      modelingScopePayload.value = {
        revision: Number(payload.revision || 0),
        scope_hash: String(payload.scope_hash || ''),
        items: Array.isArray(payload.items) ? payload.items : [],
        stale_rules: Array.isArray(payload.stale_rules) ? payload.stale_rules : [],
        suppressed_mappings: Array.isArray(payload.suppressed_mappings) ? payload.suppressed_mappings : [],
        conflicts: Array.isArray(payload.conflicts) ? payload.conflicts : [],
        conflict_summary: payload.conflict_summary || {},
        inline_preview: payload.inline_preview !== false,
        can_edit: payload.can_edit !== false,
        loaded: true,
        error: '',
      }
    }
  } catch (error) {
    if (isCurrent()) {
      modelingScopePayload.value = {
        ...modelingScopePayload.value,
        can_edit: false,
        loaded: false,
        error: error?.message || t('本体建模范围加载失败'),
      }
    }
    console.error('Failed to load ontology modeling scope:', error)
  }
  return modelingScopePayload.value
}

function openModelingScopeDrawer(payload = null) {
  const isImpactEnvelope = Boolean(
    payload
    && typeof payload === 'object'
    && Object.prototype.hasOwnProperty.call(payload, 'node'),
  )
  // 画布侧会传 `{ node, keys }`：keys 是画布上已选中的表/字段对应的**资源树节点 key**（可能多个）
  modelingScopeInitialKeys.value = Array.isArray(payload?.keys) ? [...payload.keys] : []
  modelingScopeTarget.value = isImpactEnvelope ? payload.node : payload
  modelingScopeInitialImpact.value = isImpactEnvelope ? (payload.impact || payload.initialImpact || null) : null
  modelingScopeQuickOpen.value = false
  modelingScopeDrawerOpen.value = true
}

watch(modelingScopeDrawerOpen, (open) => {
  if (!open) modelingScopeInitialImpact.value = null
})

function openModelingScope(node = null, event = null) {
  if (!node || !event) {
    openModelingScopeDrawer(node)
    return
  }
  modelingScopeQuickTarget.value = node
  modelingScopeQuickAnchor.value = {
    x: Number(event.clientX || 0),
    y: Number(event.clientY || 0),
  }
  modelingScopeQuickOpen.value = true
}

function modelingScopeErrorCode(error) {
  return String(
    error?.response?.data?.detail?.code
    || error?.response?.data?.error_code
    || error?.code
    || '',
  )
}

async function handleModelingScopePreview(payload, hooks = {}) {
  modelingScopePreviewing.value = true
  try {
    const response = await api.dataAccess.previewModelingScopeImpact(payload, projectId.value)
    hooks.onSuccess?.(response?.data || response || {})
  } catch (error) {
    hooks.onError?.(modelingScopeErrorCode(error))
  } finally {
    modelingScopePreviewing.value = false
  }
}

async function refreshModelingScopeDependents() {
  await loadModelingScope(projectId.value)
  await workbenchRefreshOrchestrator.handleBusinessRefresh({
    events: ['ontology_modeling_scope_updated'],
    project_id: projectId.value,
  })
}

async function handleModelingScopeSave(payload, hooks = {}) {
  modelingScopeSaving.value = true
  try {
    const response = await api.dataAccess.updateModelingScope(payload, projectId.value)
    const saved = response?.data || response || {}
    modelingScopePayload.value = applyModelingScopeUpdate(modelingScopePayload.value, saved)
    replaceTreeGroup('data', mergeModelingScope(treeGroups.data, modelingScopePayload.value))
    let verified = false
    try {
      await refreshModelingScopeDependents()
      verified = modelingScopePayload.value.loaded === true && Number(modelingScopePayload.value.revision) >= Number(saved.revision)
    } catch (refreshError) {
      console.error('Modeling scope saved but dependent refresh failed:', refreshError)
    }
    hooks.onSuccess?.(modelingScopePayload.value)
    if (!verified) message.warning(t('范围已提交，但未完成回读；请刷新后确认。'))
    else message.success(saved.outcome === 'already_applied' ? t('本次范围设置已生效，没有重复写入') : t('本体建模范围已更新'))
  } catch (error) {
    hooks.onError?.(modelingScopeErrorCode(error))
  } finally {
    modelingScopeSaving.value = false
  }
}

async function handleModelingScopeRefresh(hooks = {}) {
  try {
    await loadModelingScope(projectId.value)
    if (modelingScopePayload.value.loaded !== true) throw new Error(modelingScopePayload.value.error || t('范围加载失败'))
    loadedWorkbenchTreeTabs.data = false
    await ensureWorkbenchRailTabLoaded('data', { force: true, withCoverage: true })
    hooks.onSuccess?.(modelingScopePayload.value)
  } catch (error) {
    hooks.onError?.(modelingScopeErrorCode(error))
  }
}

async function handleModelingScopeConflictResolve(payload) {
  modelingScopeSaving.value = true
  try {
    await api.dataAccess.resolveModelingScopeConflicts(payload, projectId.value)
    await refreshModelingScopeDependents()
    message.success({
      keep_as_include_exception: t('参与例外已保存'),
      reactivate_mapping: t('映射已恢复'),
      suppress_mapping: t('映射已按范围软停用'),
    }[payload.action] || t('范围冲突已处理'))
  } finally {
    modelingScopeSaving.value = false
  }
}

async function handleModelingScopeStaleRuleResolve(payload) {
  modelingScopeSaving.value = true
  try {
    await api.dataAccess.resolveModelingScopeStaleRule(payload, projectId.value)
    await refreshModelingScopeDependents()
    message.success(payload.action === 'rebind' ? t('失效规则已重新绑定') : t('失效规则已删除'))
  } finally {
    modelingScopeSaving.value = false
  }
}

async function handleModelingScopeLocateMapping(conflict = {}) {
  const mappingId = String(conflict?.mapping_id || conflict?.mappingId || '').trim()
  const definition = (fieldMappingDefinitions.value || []).find(item => (
    mappingId && [item.id, item.mappingId, item.mappingKey, item.mapping_key]
      .map(value => String(value || '').trim())
      .includes(mappingId)
  ))
  let attributeNode = null
  if (definition) {
    const target = definition.target && typeof definition.target === 'object' ? definition.target : {}
    const className = String(
      definition.targetClass || definition.className || target.entity_key || target.entityKey || target.class_name || target.className || '',
    ).trim()
    const attributeName = String(
      definition.targetAttribute || definition.attributeName || target.attribute_name || target.attributeName || '',
    ).trim()
    if (className && attributeName) {
      attributeNode = findOntologyAttributeTreeNode(className, attributeName)
    }
  }
  if (attributeNode) {
    modelingScopeDrawerOpen.value = false
    // 映射规则画布已删除（用户 2026-11-25）：定位到本体树里的该属性并打开属性详情浮框。
    selectTreeNode(attributeNode)
    message.info(t('已定位本体属性：{0}', [attributeNode.title || attributeNode.attributeName || '']))
    return
  }
  const sourceNode = conflict?.table_name
    ? (conflict.field_name ? findSourceFieldTreeNode(conflict.table_name, conflict.field_name, conflict.datasource_id) : findSourceTableTreeNode(conflict.table_name, conflict.datasource_id))
    : null
  if (sourceNode) {
    modelingScopeDrawerOpen.value = false
    activeRailTab.value = 'data'
    // 定位到数据来源树：资源栏若被收起则自动展开，否则定位结果看不见
    updateLeftPanelState('reveal-resource-pane')
    selectedTreeKey.value = sourceNode.key
    selectedTreeNode.value = sourceNode
    nextTick(() => scrollTreeNodeIntoView(sourceNode.key))
    message.info(t('已定位来源字段：{0}.{1}', [conflict.table_name, conflict.field_name || '']))
    return
  }
  message.warning(t('未找到该映射的本体属性或来源字段，可能已被修改，请刷新范围后重试'))
}

async function loadWorkbenchQuestionSummary(projectIdValue = projectId.value, ontologyIdValue = currentOntologyId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const ontologyId = Number(ontologyIdValue || 0)
  const requestId = ++workbenchQuestionRequestId
  const isCurrent = () => requestId === workbenchQuestionRequestId && isWorkbenchContextCurrent(pid, ontologyId, lifecycle)
  if (!pid || !ontologyId) {
    if (isCurrent()) workbenchQuestionSummary.value = {}
    return
  }
  if (!isCurrent()) return
  workbenchQuestionLoading.value = true
  try {
    const response = await api.ontology.getWorkbenchQuestionSummary(ontologyId, pid)
    if (isCurrent()) workbenchQuestionSummary.value = response?.data || response || {}
  } catch (error) {
    console.error('Failed to load workbench question summary:', error)
    if (isCurrent()) workbenchQuestionSummary.value = {
      question_support: {
        total_question_count: 0,
        validated_question_count: 0,
        answerable_count: 0,
        partially_answerable_count: 0,
        not_answerable_count: 0,
        ambiguous_count: 0,
        not_validated_count: 0,
        answerable_rate: 0,
        average_coverage_score: 0,
      },
      question_rows: [],
      model_gaps: [{
        category: t('系统'),
        name: t('业务问题加载失败'),
        suggestion: error?.message || t('请稍后重试，或检查后端业务问题接口。'),
      }],
    }
  } finally {
    if (isCurrent()) {
      workbenchQuestionLoading.value = false
      replaceTreeGroup('questions', buildQuestionTree())
    }
  }
}

function normalizeWorkbenchChangeSeverity(value = '') {
  const normalized = String(value || '').toLowerCase()
  if (['high', 'critical', 'error'].includes(normalized)) return 'high'
  if (['medium', 'warning', 'warn'].includes(normalized)) return 'medium'
  if (['low', 'info'].includes(normalized)) return 'low'
  return 'medium'
}

function normalizeWorkbenchChangeCategory(change = {}) {
  const type = String(change.change_type || change.type || '').toLowerCase()
  if (
    ['row_insert', 'row_update', 'row_delete'].includes(type)
    || type.includes('data')
    || type.includes('cdc')
    || type.includes('enum')
    || type.includes('value')
  ) return t('数据变更')
  return t('结构变更')
}

function normalizeWorkbenchChangeStatus(change = {}) {
  return normalizeChangeStatus(change)
}

function normalizeWorkbenchChangeTypeLabel(change = {}) {
  // 变更类型的中文标签统一来自 workbenchChangeLabels，避免多处维护技术术语翻译
  return changeTypeLabel(change.change_type || change.type)
}

function normalizeWorkbenchChange(row = {}) {
  const tableName = row.table_name || row.tableName || row.table_ref || row.tableRef || ''
  const tableNames = Array.from(new Set([
    tableName,
    ...(Array.isArray(row.table_names) ? row.table_names : []),
    ...(Array.isArray(row.tableNames) ? row.tableNames : []),
  ].map(value => String(value || '').trim()).filter(Boolean)))
  const datasourceId = Number(
    row.data_source_id || row.datasource_id || row.datasourceId || 0,
  ) || null
  const fieldName = row.column_name || row.columnName || row.field_name || row.fieldName || ''
  const affectedClasses = Array.isArray(row.affected_classes)
    ? row.affected_classes
    : Array.isArray(row.affectedClasses)
      ? row.affectedClasses
      : []
  const change = normalizeWorkbenchChangeTypeLabel(row)
  const resourceLabel = [row.source_name || row.datasourceName || row.sourceName || t('数据来源'), row.table_label || tableName, row.column_label || fieldName].filter(Boolean).join(' / ')
  const mappingInvalidation = row.mapping_invalidation || {}
  const invalidated = Number(mappingInvalidation.invalidated_rule_versions || 0) > 0
  const syncTasksStale = Number(row.sync_tasks_marked_stale || 0) > 0
  const batchLike = String(row.change_type || row.type || '').toLowerCase() === 'data_batch'
    || String(row.kind || '').toLowerCase() === 'data_batch'
    || String(row.id || '').startsWith('batch:')
  const batchPayload = batchLike ? (row.impact_payload || row.summary || {}) : {}
  const batchRowCount = Number(batchPayload.row_count || 0)
  // 批次涉及表：优先取行级 table_names，再补充影响载荷中的 tables / table_row_counts
  const batchTableNames = Array.from(new Set([
    ...tableNames,
    ...(Array.isArray(batchPayload.tables)
      ? batchPayload.tables.map(item => (typeof item === 'string' ? item : (item?.table_name || item?.table || ''))).filter(Boolean)
      : []),
    ...(batchPayload.table_row_counts && typeof batchPayload.table_row_counts === 'object'
      ? Object.keys(batchPayload.table_row_counts)
      : []),
  ]))
  const batchTableText = batchTableNames.length
    ? batchTableNames.slice(0, 3).join('、') + (batchTableNames.length > 3 ? t(' 等 {0} 张表', [batchTableNames.length]) : '')
    : ''
  // 面向用户的标题与摘要：数据批次不使用后端的技术性描述原文
  const changeTitle = row.title || (batchLike
    ? t('{0} 产生新的数据变更批次', [resourceLabel || t('数据来源')])
    : t('{0} 发生「{1}」', [resourceLabel, change]))
  const changeSummary = batchLike
    ? (batchTableText
        ? t('涉及 {0} 的数据发生了变化{1}，当前状态：{2}。', [batchTableText, batchRowCount > 0 ? t('（约 {0} 行）', [batchRowCount]) : '', normalizeWorkbenchChangeStatus(row)])
        : t('该数据来源产生了新的数据变更批次，当前状态：{0}。', [normalizeWorkbenchChangeStatus(row)]))
    : (row.description || row.summary || t('{0} 发生{1}，需要确认是否影响本体模型、字段映射和发布同步。', [resourceLabel || t('数据来源'), change]))
  return {
    id: row.id || row.change_id || `${resourceLabel}-${change}`,
    raw: row,
    category: normalizeWorkbenchChangeCategory(row),
    severity: normalizeWorkbenchChangeSeverity(row.risk_level || row.riskLevel || row.severity),
    status: normalizeWorkbenchChangeStatus(row),
    statusKey: String(row.status || '').toLowerCase(),
    datasourceId,
    datasourceName: row.source_name || row.datasourceName || row.sourceName || '',
    tableName,
    tableNames,
    fieldName,
    batchTableText,
    batchRowCount,
    title: changeTitle,
    summary: changeSummary,
    change,
    impact: affectedClasses.length ? t('影响 {0}', [affectedClasses.join('、')]) : t('尚未匹配到明确本体对象'),
    suggestion: invalidated
      ? t('当前发布输入已被该变更影响，需先完成融合建模和规则验证。')
      : syncTasksStale
        ? t('受影响的同步任务已标记为失效，请重新生成发布输入后再同步。')
        : t('建议让 AI 分析影响，并生成本体、映射或同步调整建议。'),
    affectedClasses,
    syncImpact: invalidated ? t('当前发布输入已失效，需要重新生成发布输入。') : t('发布前建议完成规则检查和同步样例试跑。'),
    detectedAt: row.detected_at || row.detectedAt || row.created_at || row.createdAt || '',
  }
}

async function loadWorkbenchChanges(projectIdValue = projectId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const isCurrent = () => isWorkbenchProjectCurrent(pid, lifecycle)
  if (!pid) {
    if (isCurrent()) {
      workbenchChanges.value = []
      workbenchChangesError.value = ''
    }
    return
  }
  if (!isCurrent()) return
  workbenchChangesLoading.value = true
  workbenchChangesError.value = ''
  try {
    const response = await api.dataAccess.listChanges({ project_id: pid })
    const rows = response?.changes || response?.data?.changes || (Array.isArray(response) ? response : [])
    if (isCurrent()) workbenchChanges.value = rows.map(normalizeWorkbenchChange)
  } catch (error) {
    console.error('Failed to load workbench changes:', error)
    if (isCurrent()) {
      workbenchChanges.value = []
      workbenchChangesError.value = error?.response?.data?.detail || error?.message || t('变更记录加载失败')
    }
  } finally {
    if (isCurrent()) workbenchChangesLoading.value = false
  }
}

function collectTreeNodeKeys(nodes = [], keys = new Set()) {
  for (const node of nodes || []) {
    if (node?.key) keys.add(node.key)
    if (node?.children?.length) collectTreeNodeKeys(node.children, keys)
  }
  return keys
}

// 知识资产树默认只展开「业务流程」，其余分类（对象/关系/术语/规则）默认收起。
const knowledgeDefaultExpandedKeys = ['knowledge-flows']

function resolveReplacementExpandedKeys(key, nodes = []) {
  if (key === 'knowledge') {
    if (!nodes.length) {
      // 项目切换/重置时整树清空，不消费「已初始化」标记，等真实树加载后再应用默认展开
      knowledgeExpansionInitialized = false
      return []
    }
    if (!knowledgeExpansionInitialized) {
      knowledgeExpansionInitialized = true
      return knowledgeDefaultExpandedKeys.filter(nodeKey => nodes.some(node => node.key === nodeKey))
    }
    const validKeys = collectTreeNodeKeys(nodes)
    return (expandedKeysByTab.value.knowledge || []).filter(nodeKey => validKeys.has(nodeKey))
  }
  if (key === 'data') {
    if (!nodes.length) {
      datasourceExpansionInitialized = false
      return []
    }
    if (!datasourceExpansionInitialized) {
      datasourceExpansionInitialized = true
      // 数据来源模块默认**展开全部数据来源**（2026-11-25）：清单是主视图，切到画布时左栏也得
      // 直接看到表；原来只有 1 个数据来源才展开，多源项目一切画布就是几张收起的空卡片。
      return nodes.map(node => node.key)
    }
    const validKeys = collectTreeNodeKeys(nodes)
    return (expandedKeysByTab.value.data || []).filter(nodeKey => validKeys.has(nodeKey))
  }
  // 用户 2026-09-30（性能）：本体树**默认只展开第一个域**（对象列表可见），其余域收起、属性一律收起。
  // 原先是兜底 `return nodes.map(key)` = 展开所有域 ⇒ 每个域的对象与属性整树参与渲染，对象多时很卡。
  // 与 knowledge / data 保持同一套"只初始化一次 + 之后按有效 key 过滤"的语义。
  if (key === 'objects') {
    if (!nodes.length) {
      // 项目切换/重置时整树清空，不消费「已初始化」标记，等真实树加载后再应用默认展开
      ontologyExpansionInitialized = false
      return []
    }
    if (!ontologyExpansionInitialized) {
      ontologyExpansionInitialized = true
      return nodes[0]?.key ? [nodes[0].key] : []
    }
    const validKeys = collectTreeNodeKeys(nodes)
    return (expandedKeysByTab.value.objects || []).filter(nodeKey => validKeys.has(nodeKey))
  }
  return nodes.map(node => node.key)
}

function replaceTreeGroup(key, nodes) {
  // 整体替换顶层数组：配合 shallowReactive 触发一次更新，
  // 避免 splice 展开数千节点时逐项深层代理/逐项通知
  treeGroups[key] = nodes || []
  expandedKeysByTab.value = {
    ...expandedKeysByTab.value,
    [key]: resolveReplacementExpandedKeys(key, treeGroups[key]),
  }
}

function ensureSelectedTreeKey() {
  if (selectedWorkbenchResource.value) return
  if (findNodeInTree(activeTreeData.value, selectedTreeKey.value)) return
  const first = activeTreeData.value[0]
  selectedTreeKey.value = first?.key || ''
  selectedTreeNode.value = first || null
}

function resetWorkbenchProgressiveLoadState() {
  Object.keys(loadedWorkbenchTreeTabs).forEach(tab => {
    loadedWorkbenchTreeTabs[tab] = false
    loadingWorkbenchTreeTabs[tab] = false
  })
}

function resetWorkbenchProjectScopedState() {
  resetWorkbenchProgressiveLoadState()
  backgroundHydrationState = { key: '', promise: null }
  Object.keys(treeGroups).forEach(tab => replaceTreeGroup(tab, []))
  fieldMappingDefinitions.value = []
  knowledgeAssets.value = { objects: [], terms: [], rules: [], relations: [], flows: [], questions: [] }
  knowledgeUploadedFiles.value = []
  analyticsSemanticAssets.value = []
  workbenchQualitySummary.value = {}
  workbenchCoverageRequestId += 1
  workbenchCoverageSummary.value = {}
  workbenchCoverageLoading.value = false
  workbenchQuestionSummary.value = {}
  workbenchChanges.value = []
  sourceTreeChangeFocus.value = null
  modelingScopePayload.value = { revision: 0, scope_hash: '', items: [], stale_rules: [], suppressed_mappings: [], conflicts: [], can_edit: false, loaded: false, error: '' }
  selectedTreeKey.value = ''
  selectedTreeNode.value = null
  selectedWorkbenchResource.value = null
  resourceLoading.value = false
  structureRecognitionTarget.value = null
  showStructureRecognitionModal.value = false
}

// 用户 2026-09-29：属性总量超过该阈值时，对象树的属性改为**懒加载**（展开哪个对象才构建哪个对象的属性）。
const ONTOLOGY_TREE_LAZY_ATTRIBUTE_THRESHOLD = 300

function replaceOntologyDerivedTreeGroups() {
  const totalAttributeCount = (ontologyClasses.value || [])
    .reduce((sum, cls) => sum + ((cls.attributes || []).length), 0)
  replaceTreeGroup('objects', buildOntologyObjectTree(
    ontologyModelJson.value,
    ontologyClasses.value,
    effectiveMappingDefinitions.value,
    { lazyAttributes: totalAttributeCount > ONTOLOGY_TREE_LAZY_ATTRIBUTE_THRESHOLD },
  ))
}

/**
 * 用户 2026-09-29 懒加载回填：对象树里被标记 attributesLazy 的对象，展开时才构建它的属性节点，
 * 并同步把对象行的规则摘要补上（懒加载前这些摘要是建树时就算好的，不能因为懒加载而丢信息）。
 * 展开态存在 expandedKeysByTab 里，回填后重建渲染时该对象仍是展开的，属性行会直接出现。
 */
function hydrateOntologyObjectAttributes(object) {
  if (!object?.attributesLazy) return false
  const { nodes, objectSummary } = buildOntologyAttributeNodes(
    object.payload, effectiveMappingDefinitions.value,
    { domainKey: object.domainKey, domainColor: object.domainColor },
  )
  object.children = nodes
  object.attributesLazy = false
  object.attributeCount = nodes.length
  object.summary = objectSummary ? t('{0} 个属性 · {1}', [nodes.length, objectSummary]) : t('{0} 个属性', [nodes.length])
  // 树容器是 shallowReactive，按需加载后替换顶层引用才能让侧栏同步更新。
  treeGroups.objects = [...treeGroups.objects]
  return true
}

function hydrateLazyOntologyAttributes() {
  if (activeRailTab.value !== 'objects') return
  const groups = treeGroups.objects
  if (!Array.isArray(groups) || !groups.length) return
  const expanded = new Set((expandedKeysByTab.value.objects || []).map(String))

  const definitions = effectiveMappingDefinitions.value
  let touched = false
  const hydratedKeys = []
  for (const domain of groups) {
    for (const object of domain.children || []) {
      if (!object?.attributesLazy || !expanded.has(String(object.key))) continue
      const { nodes, objectSummary } = buildOntologyAttributeNodes(
        object.payload,
        definitions,
        { domainKey: object.domainKey, domainColor: object.domainColor },
      )
      object.children = nodes
      object.attributesLazy = false
      object.attributeCount = nodes.length
      object.summary = objectSummary ? t('{0} 个属性 · {1}', [nodes.length, objectSummary]) : t('{0} 个属性', [nodes.length])
      hydratedKeys.push(String(object.key))
      touched = true
    }
  }
  if (touched) {
    replaceTreeGroup('objects', [...groups])
    // 用户 2026-09-30 修复：回填前这些对象的 children 是空的，replaceTreeGroup 会按新树收敛展开键，
    // 把它们当叶子剔除 → 属性虽然建好了，对象却被折叠回去（真机表现就是"对象的属性在树上看不到了"）。
    // 这里把刚回填过的键重新并回展开态，保证回填后对象仍是展开的、属性立即可见。
    expandedKeysByTab.value = {
      ...expandedKeysByTab.value,
      objects: Array.from(new Set([...(expandedKeysByTab.value.objects || []).map(String), ...hydratedKeys])),
    }
  }
}

watch(activeExpandedKeys, () => { hydrateLazyOntologyAttributes() }, { flush: 'post' })
onMounted(() => { hydrateLazyOntologyAttributes() })

/**
 * 某个模块的树分组里是否真的有行（用于判断"已加载过"是否可信）：
 * 分组可能是 `children`，也可能把行放在 `payload.rows` 里，两种都算。
 */
function workbenchTreeGroupHasRows(tabKey) {
  const groups = treeGroups[tabKey]
  if (!Array.isArray(groups) || !groups.length) return false
  return groups.some(group => (
    (Array.isArray(group?.children) && group.children.length > 0)
    || (Array.isArray(group?.payload?.rows) && group.payload.rows.length > 0)
  ))
}

async function ensureWorkbenchRailTabLoaded(key = activeRailTab.value, options = {}) {
  const tabKey = String(key || 'data')
  if (!Object.prototype.hasOwnProperty.call(loadedWorkbenchTreeTabs, tabKey)) return
  const pid = Number(options.projectId ?? projectId.value ?? 0)
  const ontologyId = Number(options.ontologyId ?? currentOntologyId.value ?? 0)
  const lifecycle = options.lifecycle || null
  const generation = workbenchRailGeneration
  const isCurrent = () => generation === workbenchRailGeneration && isWorkbenchContextCurrent(pid, ontologyId, lifecycle)
  if (!pid || !localStorage.getItem('accessToken') || !isCurrent()) return
  /**
   * 跳过的条件必须是"已加载过**且树上真的有内容**"（用户 2026-09-25 报的必现 BUG）：
   * 切换顶部 TAB 再切回数据来源时，`loadedWorkbenchTreeTabs.data` 仍是 true，但树分组已被清空 /
   * 上一次加载结果没落到树上 → 直接 return 就再也不会重载，界面永远停在「还没有数据来源」空态，
   * 而刷新页面（重新挂载）就正常。这里让"已加载但为空"的情况**允许重试**。
   */
  if (!options.force && loadedWorkbenchTreeTabs[tabKey] && workbenchTreeGroupHasRows(tabKey)) return
  if (loadingWorkbenchTreeTabs[tabKey]) return
  loadingWorkbenchTreeTabs[tabKey] = true
  try {
    if (tabKey === 'data') {
      // 数据来源树节点的操作按钮（启动/停止增量监测）依赖项目级变更策略判断可用性，
      // 必须在 buildDatasourceTree 前确保策略已加载，否则首屏并行加载时策略未就绪，
      // 会把「未加载策略」误判成「未配置数据变更模式」而禁用按钮。
      await dataAccessStore.fetchSourceChangePolicy(pid).catch(error => {
        console.warn('Failed to load source-change policy before datasource tree:', error)
      })
      void loadWorkbenchChangesCached({ force: options.force }).catch(() => null)
      const coveragePromise = options.withCoverage !== false
        ? loadWorkbenchCoverageSummary(pid, ontologyId, lifecycle)
        : Promise.resolve()
      await loadModelingScope(pid, lifecycle)
      const applyDatasourceTree = (dataTree) => {
        if (!isCurrent()) return
        replaceTreeGroup('data', mergeModelingScope(dataTree, modelingScopePayload.value))
        if (activeRailTab.value === 'data') ensureSelectedTreeKey()
      }
      await buildDatasourceTree(pid, {
        deferDetails: true,
        readyPromise: coveragePromise,
        isCurrent,
        onInitial: applyDatasourceTree,
        onHydrated: (hydratedTree) => applyDatasourceTree(hydratedTree),
      })
    } else if (tabKey === 'knowledge') {
      const [knowledgeTree] = await Promise.all([
        buildKnowledgeTree(pid, ontologyId, { isCurrent }),
        loadKnowledgeUploadedFiles(pid, { isCurrent }),
      ])
      if (isCurrent()) {
        replaceTreeGroup('knowledge', knowledgeTree)
        replaceTreeGroup('questions', buildQuestionTree())
        loadedWorkbenchTreeTabs.questions = true
      }
    } else if (tabKey === 'analyticsSemantics') {
      const analyticsSemanticTree = await buildAnalyticsSemanticTree(pid)
      if (isCurrent()) {
        replaceTreeGroup('analyticsSemantics', analyticsSemanticTree)
        analyticsSemanticAssets.value = analyticsSemanticTree.flatMap(group => group.payload?.rows || [])
      }
    } else if (tabKey === 'questions') {
      await loadWorkbenchQuestionSummary(pid, ontologyId, lifecycle)
      if (isCurrent()) replaceTreeGroup('questions', buildQuestionTree())
    }
    if (isCurrent()) {
      loadedWorkbenchTreeTabs[tabKey] = true
      if (tabKey === activeRailTab.value) ensureSelectedTreeKey()
    }
  } catch (error) {
    if (!isCurrent()) return
    console.error(`Failed to load workbench ${tabKey} resources:`, error)
    throw error
  } finally {
    if (isCurrent()) loadingWorkbenchTreeTabs[tabKey] = false
  }
}

async function loadWorkbenchFirstPaintResources(projectIdValue = projectId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const isCurrent = () => isWorkbenchProjectCurrent(pid, lifecycle)
  if (!pid || !localStorage.getItem('accessToken') || !isCurrent()) return 0
  if (isCurrent()) resourceLoading.value = true
  try {
    const ontologyId = await resolveWorkbenchOntologyId(pid, lifecycle)
    if (!isCurrent()) return ontologyId
    // 本体锁定清单随首屏资源一起取（与本体树同源，用于树行锁标记与"锁定管理"弹框）
    void loadOntologyLocks(pid, ontologyId)
    const questionSummaryPromise = activeRailTab.value === 'questions'
      ? Promise.resolve()
      : loadWorkbenchQuestionSummary(pid, ontologyId, lifecycle)
    await Promise.all([
      refreshWorkbenchOntology(pid, ontologyId, lifecycle),
      questionSummaryPromise,
      ensureWorkbenchRailTabLoaded(activeRailTab.value, {
        force: true,
        projectId: pid,
        ontologyId,
        lifecycle,
      }),
    ])
    if (!isCurrent()) return ontologyId
    replaceOntologyDerivedTreeGroups()
    ensureSelectedTreeKey()
    return ontologyId
  } catch (error) {
    if (!isCurrent()) return 0
    console.error('Failed to load workbench first paint resources:', error)
    message.error(t('加载工作台首屏资源失败'))
    return 0
  } finally {
    if (isCurrent()) resourceLoading.value = false
  }
}

async function hydrateWorkbenchBackgroundResources(projectIdValue = projectId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const ontologyId = Number(currentOntologyId.value || 0)
  const isCurrent = () => isWorkbenchProjectCurrent(pid, lifecycle)
  if (!pid || !localStorage.getItem('accessToken') || !isCurrent()) return
  const hydrationKey = `project:${pid}:ontology:${ontologyId}`
  if (backgroundHydrationState.key === hydrationKey) return backgroundHydrationState.promise

  // 首屏只补检查读模型与覆盖摘要；版本历史、映射和其他资源树按对应入口加载。
  // 无论项目规模都遵守这一边界，避免阈值以下的项目仍并发触发整套重检查。
  const backgroundTasks = [
    loadGovernanceTodosShared(pid, ontologyId).catch(() => null),
  ]
  if (activeRailTab.value !== 'data') {
    backgroundTasks.push(loadWorkbenchCoverageSummary(pid, ontologyId, lifecycle))
  }
  const hydrationPromise = Promise.allSettled(backgroundTasks).then(() => {
    if (isCurrent()) replaceOntologyDerivedTreeGroups()
  })
  backgroundHydrationState = { key: hydrationKey, promise: hydrationPromise }
  return hydrationPromise
}

function handleSourceRelationshipsChanged() {
  // 画布内识别/确认/删除了关系事实：刷新数据来源结构数据（含表关系与合成字段标注）
  void loadWorkbenchResources().catch(error => {
    console.error('Failed to reload workbench resources after relationship change:', error)
  })
}

// ── 文件型数据来源表维护：编辑表信息 / 标记为不需要（移除）/ 恢复 ──────
const sourceTableEditOpen = ref(false)
const sourceTableEditTarget = ref(null)
const sourceTableEditTargets = ref([])
// 数据来源行过滤（行范围）：单表配置弹窗（2026-10-31）
const rowScopeOpen = ref(false)
const rowScopeTarget = ref(null)
const excludedTablesOpen = ref(false)
const excludedTablesDatasource = ref(null)
const excludedTablesList = ref([])
const excludedTablesLoading = ref(false)
const removingSourceTable = ref(false)

function buildTableEditTargetFromNode(node = {}) {
  const raw = node.raw || {}
  const columns = Array.isArray(raw.columns) ? raw.columns : []
  const datasourceType = node.datasourceType || node.rawSource?.type || ''
  const target = {
    datasourceId: node.datasourceId,
    datasourceName: node.datasourceName || node.rawSource?.name || '',
    datasourceType,
    tableName: node.tableName || node.title || '',
    tableRef: node.tableRef || '',
    tableComment: raw.table_comment || node.tableAlias || node.subtitle || '',
    primary_key: Array.isArray(raw.primary_key)
      ? raw.primary_key
      : Array.isArray(raw.primaryKey)
        ? raw.primaryKey
        : columns.filter(column => column?.primary_key || column?.is_primary_key).map(column => column.name || column.field_name || column.column_name).filter(Boolean),
    columns,
  }
  if (!target.datasourceId || !target.tableName) return null
  return target
}

function collectFileTableEditTargets() {
  const datasourceNodes = collectDataSources(treeGroups.data || [])
  const list = []
  for (const node of datasourceNodes) {
    const type = String(node.datasourceType || node.rawSource?.type || '').toLowerCase()
    // 文件源 + API 接口源：API 也需要编辑字段级取值契约（嵌套关联记录）。
    if (!canOpenSourceTableEditor(type)) continue
    for (const table of node.children || []) {
      if (table?.nodeType !== 'table') continue
      const target = buildTableEditTargetFromNode(table)
      if (target) list.push(target)
    }
  }
  return list
}

function openSourceTableEdit(target = {}) {
  if (!target?.datasourceId || !target?.tableName) {
    message.warning(t('缺少表信息，无法编辑注释'))
    return
  }
  sourceTableEditTarget.value = target
  sourceTableEditTargets.value = collectFileTableEditTargets()
  sourceTableEditOpen.value = true
}

function handleTableRowAction(action = '', node = {}) {
  const target = buildTableEditTargetFromNode(node)
  if (!target) return
  if (action === 'edit-table') {
    openSourceTableEdit(target)
  } else if (action === 'remove-table') {
    confirmRemoveSourceTable(target)
  } else if (action === 'row-scope') {
    openRowScope(target)
  }
}

// 数据来源行过滤：打开单表配置弹窗（右键「设置数据行过滤…」）
function openRowScope(target = {}) {
  if (!target?.datasourceId) {
    message.warning(t('缺少数据来源信息，无法设置行过滤'))
    return
  }
  rowScopeTarget.value = target
  rowScopeOpen.value = true
}

// 行过滤保存后刷新数据来源树（行数/预览统计随之更新）
async function handleRowScopeSaved() {
  try {
    await buildDatasourceTree(projectId.value)
  } catch (error) {
    // 刷新失败不影响已保存的配置
  }
}

// 树徽标「N 列类型待复核」点击：直接打开该表的「编辑表信息」弹框（2026-10-11）。
// 徽标数字与弹框里逐列的待复核标记同源，都取自 `type-readiness` 摘要；
// 数据来源级徽标落到该源第一张有待复核列的表，并展开数据来源让用户看清是哪几张表。
function handleTreeTypeReviewClick(node = {}, event = null) {
  event?.stopPropagation?.()
  const data = node?.dataRef || node || {}
  const type = data.nodeType || resolveNodeType(data)
  if (type !== 'datasource') {
    handleTableRowAction('edit-table', data)
    return
  }
  const children = Array.isArray(data.children) ? data.children : []
  const table = children.find(item => Number(item?.pendingReviewCount || 0) > 0)
  if (!table) return
  const keys = new Set(expandedKeysByTab.value?.[activeRailTab.value] || [])
  keys.add(String(data.key))
  handleTreeExpand(Array.from(keys))
  handleTableRowAction('edit-table', table)
}

// 树徽标「N 表身份未定 / 主键候选待采用 / 身份未扫描」点击（2026-10-11）：
// 落到「编辑表信息 → 身份就绪」；数据来源级徽标优先挑有结论的表（候选 → 未定 → 未扫描）。
function handleTreeIdentityClick(node = {}, event = null) {
  event?.stopPropagation?.()
  const data = node?.dataRef || node || {}
  const type = data.nodeType || resolveNodeType(data)
  if (type !== 'datasource') {
    handleTableRowAction('edit-table', data)
    return
  }
  const children = Array.isArray(data.children) ? data.children : []
  const table = children.find(item => ['candidate_single', 'candidate_composite'].includes(String(item?.identityConclusion || '')))
    || children.find(item => String(item?.identityConclusion || '') === 'no_stable_identity')
    || children.find(item => String(item?.identityConclusion || '') === 'unscanned')
    || children[0]
  if (!table) return
  const keys = new Set(expandedKeysByTab.value?.[activeRailTab.value] || [])
  keys.add(String(data.key))
  handleTreeExpand(Array.from(keys))
  handleTableRowAction('edit-table', table)
}

/**
 * 数据来源行「全部采纳（N）」：把该数据来源**全部"全量扫描证明唯一且非空"**的主键候选一次采用
 * （用户 2026-10-14：「应该是可以直接全部一键采纳，而不是只有一个个地点」）。
 *
 * 口径与逐表「采用推荐」**完全同一件事**（同一个接口 `applySourceIdentityCandidate`，逐表调用）：
 *   · 只覆盖 `candidate_single` / `candidate_composite`（全量扫描结论）；
 *   · 提示级 `sampled_source_hint`（样本内唯一）**不在这里**——样本唯一不等于全量唯一，不能自动拍板；
 *   · 成功就同步扫描缓存、失败就记名，最后**一条汇总提示**，不刷屏；
 *   · 写的是可回滚的主键声明（后端有审计），所以不额外弹二次确认。
 */
async function handleBulkAdoptIdentityCandidates(node = {}, event = null) {
  event?.stopPropagation?.()
  const data = node?.dataRef || node || {}
  const datasourceId = Number(data.datasourceId || data.id || 0)
  const currentProjectId = Number(projectId.value)
  if (!datasourceId || !currentProjectId) {
    message.warning(t('缺少数据来源信息，无法批量采用'))
    return
  }
  const scan = getIdentityScanResult(datasourceId)
  const targets = (scan?.tables || []).filter(item => (
    ['candidate_single', 'candidate_composite'].includes(String(item?.conclusion || ''))
  ))
  if (!targets.length) {
    message.warning(t('没有可一键采纳的候选：先在「编辑表信息 → 身份就绪」里点「扫描全量」'))
    return
  }
  let adopted = 0
  const failed = []
  for (const item of targets) {
    const tableName = String(item?.table_name || '').trim()
    if (!tableName) continue
    const columns = (Array.isArray(item?.candidates) ? item.candidates[0]?.columns : []) || []
    const picked = columns.map(String).filter(Boolean)
    try {
      await api.dataAccess.applySourceIdentityCandidate(
        datasourceId,
        picked.length ? { table_name: tableName, columns: picked } : { table_name: tableName },
        currentProjectId,
      )
      // 扫描缓存同步标成"已声明"，否则树徽标/弹框还会把它算成"候选待采用"
      markIdentityTableDeclared(datasourceId, tableName, picked)
      adopted += 1
    } catch (error) {
      failed.push(tableName)
    }
  }
  if (adopted) message.success(t('已采纳 {0} 张表的主键候选', [adopted]))
  if (failed.length) {
    message.warning(t('有 {0} 张表没采纳成功（{1}），可以逐张打开「编辑表信息」处理', [failed.length, failed.slice(0, 3).join('、')]))
  }
  await loadWorkbenchResources()
}

// ── 手动建模画布入口（用户 2026-09-29）──────────────────────────────────
// 打开即可用：左侧散点是项目里已识别的表结构，右侧桶由本体现状铺出；
// 画布自己读底稿与 AI 建议，这里只给上下文，不预置任何裁决。
function openModelingWalkthroughFromCanvas() {
  if (!projectId.value) {
    message.warning(t('缺少项目上下文，无法打开逐批建模'))
    return
  }
  // 不关闭正式画布：批次工作台以浮层叠加，用户关掉后原画布上下文还在
  modelingWalkthroughOpen.value = true
}

function openManualModelingCanvas() {
  if (!projectId.value) {
    message.warning(t('缺少项目上下文，无法打开手动建模画布'))
    return
  }
  if (isModelingCanvasPage.value) return
  // 页面级画布：不再打开弹框；旧弹框保留给尚未迁移的深链入口
  router.push({ name: 'project-modeling-canvas', params: { projectId: projectId.value } })
}

function handleModelingCanvasClose() {
  if (isModelingCanvasPage.value) closeModelingCanvasPage()
}

function closeModelingCanvasPage() {
  router.push({ name: 'project-workbench', params: { projectId: projectId.value } })
}

// ── 资源树「表 → 本体对象」一键映射的选择与入口（用户 2026-09-29）──────────// 交互：表行右键「映射为本体对象」；Ctrl(⌘) 点击表名多选（可跨数据来源），
// Shift 点击按同数据来源内顺序区间扩选；多选时树底部出现「已选 N 张表」操作条。
// 选择里只存 key/数据来源/表名（树刷新会整体换节点），展示前按 key 回查当前树。
const lastSourceTableSelectionKey = ref('')

function isSourceTableNode(node = {}) {
  return (node?.nodeType || resolveNodeType(node)) === 'table'
}

function buildSourceTableSelectionItem(node = {}) {
  const datasourceId = Number(node.datasourceId || node.rawSource?.id || 0)
  const tableName = String(node.tableName || node.title || '').trim()
  const key = String(node.key || '')
  if (!datasourceId || !tableName || !key) return null
  return {
    key,
    datasourceId,
    tableName,
    datasourceName: String(node.datasourceName || node.rawSource?.name || ''),
    datasourceType: String(node.datasourceType || node.rawSource?.type || ''),
  }
}

function resolveSourceTableSelectionNodes() {
  const index = treeIndex.value
  return sourceTableSelection.value.map(item => index.get(item.key) || item)
}

function sourceTableNodesOfDatasource(datasourceId) {
  const target = Number(datasourceId || 0)
  const source = (treeGroups.data || []).find(item => Number(item.datasourceId || item.rawSource?.id || 0) === target)
  return (source?.children || []).filter(child => isSourceTableNode(child))
}

function toggleSourceTableSelection(node = {}) {
  if (!isSourceTableNode(node)) return
  const item = buildSourceTableSelectionItem(node)
  if (!item) return
  lastSourceTableSelectionKey.value = item.key
  const exists = sourceTableSelection.value.some(entry => entry.key === item.key)
  sourceTableSelection.value = exists
    ? sourceTableSelection.value.filter(entry => entry.key !== item.key)
    : [...sourceTableSelection.value, item]
}

function extendSourceTableSelection(node = {}) {
  if (!isSourceTableNode(node)) return
  const item = buildSourceTableSelectionItem(node)
  if (!item) return
  const siblings = sourceTableNodesOfDatasource(item.datasourceId)
  const anchorIndex = siblings.findIndex(entry => String(entry.key) === lastSourceTableSelectionKey.value)
  const targetIndex = siblings.findIndex(entry => String(entry.key) === item.key)
  if (anchorIndex < 0 || targetIndex < 0) {
    toggleSourceTableSelection(node)
    return
  }
  const [from, to] = anchorIndex <= targetIndex ? [anchorIndex, targetIndex] : [targetIndex, anchorIndex]
  const merged = [...sourceTableSelection.value]
  const keys = new Set(merged.map(entry => entry.key))
  for (const sibling of siblings.slice(from, to + 1)) {
    const rangeItem = buildSourceTableSelectionItem(sibling)
    if (rangeItem && !keys.has(rangeItem.key)) {
      keys.add(rangeItem.key)
      merged.push(rangeItem)
    }
  }
  sourceTableSelection.value = merged
}

function clearSourceTableSelection() {
  if (!sourceTableSelection.value.length) return
  sourceTableSelection.value = []
  lastSourceTableSelectionKey.value = ''
}

/** 把选中的表按数据来源分组，交给确认弹窗（弹窗自己去后端取只读预览）。 */
function openQuickTableMapping(nodes = []) {
  if (!projectId.value) {
    message.warning(t('缺少项目上下文，无法映射为本体对象'))
    return
  }
  // 与既有「手动建模」同一项目成员边界：右键菜单已置灰，这里再兜一道
  if (!datasourceActionContext.value.canManage) {
    message.warning(t('当前账号没有管理数据来源的权限，无法映射为本体对象'))
    return
  }
  const items = (nodes || []).map(buildSourceTableSelectionItem).filter(Boolean)
  if (!items.length) {
    message.warning(t('请先选择要映射的数据表'))
    return
  }
  const grouped = new Map()
  for (const item of items) {
    if (!grouped.has(item.datasourceId)) {
      grouped.set(item.datasourceId, {
        datasource_id: item.datasourceId,
        datasource_name: item.datasourceName,
        table_names: [],
      })
    }
    const bucket = grouped.get(item.datasourceId)
    if (!bucket.table_names.includes(item.tableName)) bucket.table_names.push(item.tableName)
  }
  quickTableMappingSelections.value = Array.from(grouped.values())
  quickTableMappingOpen.value = true
}

/** 表行右键：命中已多选的表 → 对整批操作；否则只对这一张表操作。 */
function handleQuickMapSourceTables(node = {}) {
  const key = String(node?.key || '')
  const hitSelected = sourceTableSelection.value.some(item => item.key === key)
  openQuickTableMapping(hitSelected ? resolveSourceTableSelectionNodes() : [node])
}

function handleMapSelectedSourceTables() {
  openQuickTableMapping(resolveSourceTableSelectionNodes())
}

async function handleQuickTableMappingCommitted() {
  clearSourceTableSelection()
  await handleDirectMappingCommitted()
}

/** 弹窗里「先去语义识别」：补齐字段中文语义后再回来做直映（缺字段说明的表会被写入门禁拒写）。 */
function handleQuickTableMappingSemanticRecognition(datasourceIds = []) {
  const ids = (datasourceIds || []).map(Number).filter(Boolean)
  if (!ids.length) return
  quickTableMappingOpen.value = false
  startSemanticRecognitionForDatasource(ids[0])
  if (ids.length > 1) {
    message.info(t('已为第 1 个数据来源填入语义识别请求，其余 {0} 个数据来源请分别在其数据来源行菜单里发起', [ids.length - 1]))
  }
}

// 树刷新 / 切项目 / 表被移除后，把已经不存在的表从多选里剔掉，避免提交一份空选择
watch(treeIndex, index => {
  if (!sourceTableSelection.value.length) return
  const kept = sourceTableSelection.value.filter(item => index.has(item.key))
  if (kept.length !== sourceTableSelection.value.length) sourceTableSelection.value = kept
})

function handleSourceTableSaved() {
  sourceTableEditOpen.value = false
  sourceTableEditTarget.value = null
  void loadWorkbenchResources().catch(error => {
    console.error('Failed to reload workbench resources after table comment edit:', error)
  })
}

// 弹框内批量「按值域重新确认」后：只刷新树资源（徽标数字随之更新），不关闭弹框
function handleSourceTableRefreshRequested() {
  void loadWorkbenchResources().catch(error => {
    console.error('Failed to reload workbench resources after type repair:', error)
  })
}

function confirmRemoveSourceTable(target = {}) {
  if (!target?.datasourceId || !target?.tableName) {
    message.warning(t('缺少表信息，无法移除'))
    return
  }
  const displayName = target.tableComment || target.tableRef || target.tableName
  Modal.confirm({
    title: t('把「{0}」标记为不需要？', [displayName]),
    content:
      t('仅移除平台侧的表结构、数据行与关系事实，不会修改您上传的原始文件。该表/Sheet 会登记为“不需要”，后续重新识别不会再生成；可在数据来源树「已移除 N 表」中撤销并重新解析恢复。'),
    okText: t('标记为不需要'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      removingSourceTable.value = true
      try {
        const response = await api.dataAccess.removeFileTable(
          Number(target.datasourceId),
          target.tableName,
          Number(projectId.value),
          { reason: t('用户标记为不需要') },
        )
        const data = response?.data || response || {}
        message.success(
          t('已移除「{0}」{1}，原始文件不受影响', [displayName, data.removed_rows ? t('（清理 {0} 行）', [data.removed_rows]) : '']),
        )
        await loadWorkbenchResources().catch(error => {
          console.error('Failed to reload workbench resources after table removal:', error)
        })
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('移除失败'))
      } finally {
        removingSourceTable.value = false
      }
    },
  })
}

async function openExcludedTablesModal(datasource = {}) {
  excludedTablesDatasource.value = datasource
  excludedTablesList.value = []
  excludedTablesOpen.value = true
  const datasourceId = Number(datasource.datasourceId || datasource.id || 0)
  if (!datasourceId) return
  excludedTablesLoading.value = true
  try {
    const response = await api.dataAccess.listExcludedFileTables(datasourceId, Number(projectId.value))
    excludedTablesList.value = (response?.data || response)?.excluded_source_names || []
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('已移除列表加载失败'))
  } finally {
    excludedTablesLoading.value = false
  }
}

async function restoreExcludedSourceTable(name = '') {
  const datasourceId = Number(excludedTablesDatasource.value?.datasourceId || excludedTablesDatasource.value?.id || 0)
  if (!datasourceId || !name) return
  try {
    await api.dataAccess.restoreExcludedFileTable(datasourceId, name, Number(projectId.value))
    message.success(t('已撤销「{0}」的排除，重新解析文件后该表将重新生成', [name]))
    excludedTablesList.value = excludedTablesList.value.filter(item => item !== name)
    await loadWorkbenchResources().catch(error => {
      console.error('Failed to reload workbench resources after exclusion restore:', error)
    })
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('恢复失败'))
  }
}

async function loadWorkbenchResources(options = {}) {
  const pid = Number(options.projectId ?? projectId.value ?? 0)
  const lifecycle = options.lifecycle || null
  const isCurrent = () => isWorkbenchProjectCurrent(pid, lifecycle)
  if (!pid || !localStorage.getItem('accessToken') || !isCurrent()) return
  if (isCurrent()) resourceLoading.value = true
  try {
    const ontologyId = await resolveWorkbenchOntologyId(pid, lifecycle)
    if (options.refreshOntology !== false) {
      await refreshWorkbenchOntology(pid, ontologyId, lifecycle)
    }
    if (!isCurrent()) return
    try {
      await dataAccessStore.fetchSourceChangePolicy(pid)
    } catch (error) {
      console.warn('Failed to load project source-change policy:', error)
    }
    if (!isCurrent()) return
    const loadOptions = { projectId: pid, ontologyId, lifecycle, force: true }
    // 写后使隐藏页签失效，等用户打开时再取；避免一次刷新重载全部资源与版本快照。
    for (const key of Object.keys(loadedWorkbenchTreeTabs)) loadedWorkbenchTreeTabs[key] = false
    workbenchVersionHistoryCacheKey = ''
    workbenchChangesCacheKey = ''
    const railTab = activeRailTab.value
    await ensureWorkbenchRailTabLoaded(railTab, loadOptions)
    await Promise.all([
      railTab === 'data' ? Promise.resolve() : loadWorkbenchCoverageSummary(pid, ontologyId, lifecycle),
      loadWorkbenchQualitySummary(pid, ontologyId, lifecycle),
      loadWorkbenchQuestionSummary(pid, ontologyId, lifecycle),
      governanceTodoCenterOpen.value && governanceTopTab.value === 'version'
        ? fetchWorkbenchVersionHistoryCached().catch(() => null) : Promise.resolve(),
      governanceTodoCenterOpen.value && governanceTopTab.value === 'version' && governanceTab.value === 'working'
        ? loadWorkbenchChangesCached().catch(() => null) : Promise.resolve(),
    ])
    if (!isCurrent()) return
    replaceOntologyDerivedTreeGroups()
    ensureSelectedTreeKey()
  } catch (error) {
    if (!isCurrent()) return
    console.error('Failed to load workbench resources:', error)
    message.error(t('加载工作台资源失败'))
  } finally {
    if (isCurrent()) resourceLoading.value = false
  }
}

async function handleManualWorkbenchRefresh() {
  if (resourceLoading.value) return
  await loadWorkbenchResources()
}

async function loadKnowledgeUploadedFiles(pid = projectId.value, options = {}) {
  const isCurrent = () => typeof options.isCurrent !== 'function' || options.isCurrent()
  if (!pid) {
    if (isCurrent()) knowledgeUploadedFiles.value = []
    return []
  }
  try {
    const [jobResponse, projectFileResponse] = await Promise.all([
      api.knowledge.getExtractionJobs(pid, { limit: 100 }),
      api.files.list(pid),
    ])
    const unwrapListPayload = (response) => {
      const payload = response?.data ?? response ?? {}
      return payload?.data && typeof payload.data === 'object' ? payload.data : payload
    }
    const jobPayload = unwrapListPayload(jobResponse)
    const projectFilePayload = unwrapListPayload(projectFileResponse)
    const jobs = Array.isArray(jobPayload.items) ? jobPayload.items : []
    const projectFileItems = Array.isArray(projectFilePayload.files) ? projectFilePayload.files : []
    const seen = new Set()
    const files = []
    const addFile = (file = {}, extra = {}) => {
      const key = buildKnowledgeUploadedFileKey(file, extra)
      if (!key || seen.has(key)) return
      seen.add(key)
      files.push({
        ...file,
        ...extra,
        download_url: file.download_url || (file.file_id ? `/api/v1/files/${file.file_id}/download` : ''),
      })
    }
    for (const job of jobs) {
      for (const file of job.files || []) {
        addFile(file, {
          knowledge_material: true,
          job_id: job.id,
          job_status: job.status,
          source_name: job.source_name,
        })
      }
    }
    for (const file of projectFileItems) {
      if (!isKnowledgeMaterialFile(file)) continue
      addFile(file, {
        knowledge_material: true,
        source_name: t('知识资产上传'),
      })
    }
    if (isCurrent()) knowledgeUploadedFiles.value = files
    return files
  } catch (error) {
    console.warn('Failed to load knowledge uploaded files:', error)
    if (isCurrent()) knowledgeUploadedFiles.value = []
    return []
  }
}

function buildKnowledgeUploadedFileKey(file = {}, extra = {}) {
  const fileId = String(file.file_id || '').trim()
  if (fileId) return `file:${fileId}`
  const jobId = String(extra.job_id || file.job_id || '').trim()
  const sourceId = String(extra.source_id || file.source_id || '').trim()
  const fileName = String(file.file_name || file.name || '').trim()
  if (jobId && fileName) return `job:${jobId}:${fileName}`
  if (sourceId && fileName) return `source:${sourceId}:${fileName}`
  return fileName ? `name:${fileName}` : ''
}

function isKnowledgeMaterialFile(file = {}) {
  return Boolean(
    file.knowledge_material === true
    || file.extra_data?.knowledge_material === true
    || file.metadata?.knowledge_material === true
    || file.module === 'knowledge_extraction'
    || file.entity_type === 'knowledge_extraction_job'
  )
}

function unwrapIndustryKnowledgePayload(response) {
  const payload = response?.data ?? response ?? {}
  return payload?.data && typeof payload.data === 'object' ? payload.data : payload
}

const industryKnowledgeBoundPackIds = computed(() => {
  const ids = new Set()
  for (const binding of projectIndustryContext.value.packs || []) {
    const packId = Number(binding.pack_id || binding.pack?.id)
    if (Number.isFinite(packId)) ids.add(packId)
  }
  return ids
})

function isIndustryKnowledgePackBound(pack) {
  return industryKnowledgeBoundPackIds.value.has(Number(pack?.id))
}

function getIndustryKnowledgeAssetsByPack(pack) {
  const cachedPack = industryKnowledgePackDetailCache.value[String(pack?.id)]
  const assets = Array.isArray(pack?.assets) ? pack.assets : (Array.isArray(cachedPack?.assets) ? cachedPack.assets : [])
  return assets.filter(asset => asset?.status !== 'disabled')
}

function isIndustryKnowledgePackDetailLoaded(pack) {
  return Boolean(pack?.id && Array.isArray(industryKnowledgePackDetailCache.value[String(pack.id)]?.assets))
}

const selectedIndustryKnowledgePack = computed(() => {
  const selectedId = Number(selectedIndustryKnowledgePackId.value)
  let summary = null
  if (Number.isFinite(selectedId) && selectedId > 0) {
    const selected = industryKnowledgePacks.value.find(pack => Number(pack.id) === selectedId)
    if (selected) summary = selected
  }
  if (!summary) return null
  const detail = industryKnowledgePackDetailCache.value[String(summary.id)]
  return detail ? { ...summary, ...detail } : summary
})

const industryKnowledgeUsageStripText = computed(() => {
  const summary = industryKnowledgeUsageSummary.value?.summary || {}
  const bound = Number(summary.bound_pack_count || 0)
  const adopted = Number(summary.adopted_asset_count || 0)
  const used = Number(summary.used_asset_count || 0)
  if (!bound && !adopted && !used) return t('尚未启用行业素材包')
  return t('已启用 {0} 个行业包 · 已采纳 {1} 条 · 已进入项目知识 {2} 条', [bound, adopted, used])
})

function getIndustryKnowledgePackUsage(packOrId) {
  const packId = Number(typeof packOrId === 'object' ? packOrId?.id : packOrId)
  if (!Number.isFinite(packId)) return null
  return (industryKnowledgeUsageSummary.value?.packs || []).find(item => Number(item.pack_id) === packId) || null
}

const selectedIndustryKnowledgePackUsage = computed(() => getIndustryKnowledgePackUsage(selectedIndustryKnowledgePack.value))

function formatIndustryKnowledgePackUsageBrief(pack) {
  const usage = getIndustryKnowledgePackUsage(pack)
  if (!usage) return ''
  return t('已采纳 {0} · 已进入项目知识 {1}', [Number(usage.adopted_count || 0), Number(usage.used_count || 0)])
}

const industryKnowledgeThemeDefinitions = [
  { key: 'subject_service', label: t('客户与服务主体'), description: t('客户、用户、员工、服务人员、组织等参与业务的主体。') },
  { key: 'order_case', label: t('订单与业务单据'), description: t('订单、工单、合同、交易、案件等承载业务事实的单据。') },
  { key: 'resource_site', label: t('资源与地点'), description: t('商品、设备、库存、门店、地址、区域等资源对象。') },
  { key: 'process_lifecycle', label: t('流程闭环'), description: t('业务流程、状态流转、生命周期节点和协作链路。') },
  { key: 'quality_rule', label: t('质量与规则'), description: t('身份识别、字段校验、规则口径、码表和质量约束。') },
  { key: 'analytics_sync', label: t('指标、问答与同步'), description: t('指标口径、问答语义、同步发布和业务分析线索。') },
]

const industryKnowledgeGraphTypeLabelMap = {
  pack: t('知识素材包'),
  object: t('对象'),
  attribute: t('属性'),
  relation: t('关系'),
  term: t('业务术语'),
  rule: t('规则'),
  flow: t('业务流程'),
  metric: t('业务指标'),
  code_set: t('码表口径'),
  quality_constraint: t('质量约束'),
  scenario: t('适用场景'),
}

const selectedIndustryKnowledgePackAssets = computed(() => getIndustryKnowledgeAssetsByPack(selectedIndustryKnowledgePack.value))
const selectedIndustryKnowledgePackDetailLoading = computed(() => Boolean(
  selectedIndustryKnowledgePackId.value
  && industryKnowledgePackDetailLoadingMap.value[String(selectedIndustryKnowledgePackId.value)],
))
const selectedIndustryKnowledgePackDetailLoaded = computed(() => Boolean(
  selectedIndustryKnowledgePackId.value
  && Array.isArray(industryKnowledgePackDetailCache.value[String(selectedIndustryKnowledgePackId.value)]?.assets),
))
const selectedIndustryKnowledgePackDetailError = computed(() => (
  selectedIndustryKnowledgePackId.value
    ? industryKnowledgePackDetailErrorMap.value[String(selectedIndustryKnowledgePackId.value)] || ''
    : ''
))
const industryKnowledgeGraphTypeOrder = ['object', 'relation', 'rule', 'term', 'flow', 'metric', 'code_set', 'quality_constraint', 'scenario']
const industryKnowledgeGraphCategoryLimit = 10

const selectedIndustryKnowledgePackTypeGroups = computed(() => {
  const typeOrder = ['object', 'relation', 'attribute', 'term', 'rule', 'flow', 'metric', 'code_set', 'quality_constraint', 'scenario']
  return typeOrder
    .map(type => ({
      type,
      label: formatIndustryKnowledgeAssetType(type),
      assets: selectedIndustryKnowledgePackAssets.value.filter(asset => asset.asset_type === type),
    }))
    .filter(group => group.assets.length)
})

const industryKnowledgePackThemeGroups = computed(() => {
  const groups = industryKnowledgeThemeDefinitions.map(theme => ({
    ...theme,
    assets: [],
    objects: [],
    relations: [],
    attachments: [],
  }))
  const byKey = new Map(groups.map(group => [group.key, group]))
  for (const asset of selectedIndustryKnowledgePackAssets.value) {
    const group = byKey.get(getIndustryKnowledgeAssetThemeKey(asset)) || groups[0]
    group.assets.push(asset)
    if (asset.asset_type === 'object') group.objects.push(asset)
    else if (asset.asset_type === 'relation') group.relations.push(asset)
    else group.attachments.push(asset)
  }
  return groups.filter(group => group.assets.length)
})

const industryKnowledgePackVirtualAttributeAssets = computed(() => {
  return selectedIndustryKnowledgePackAssets.value
    .filter(asset => asset.asset_type === 'object')
    .flatMap(objectAsset => getIndustryKnowledgeAssetDetailItems(objectAsset).map((name, index) => ({
      id: `workbench-industry-virtual-attribute-${objectAsset.id || objectAsset.asset_key || 'object'}-${index}`,
      asset_key: `workbench_industry_virtual_attribute_${objectAsset.id || objectAsset.asset_key || 'object'}_${index}`,
      asset_type: 'attribute',
      title: name,
      canonical_name: name,
      summary: t('来自「{0}」的对象属性。', [objectAsset.title || objectAsset.canonical_name || t('对象')]),
      payload: {
        name,
        display_name: name,
        object_title: objectAsset.title,
        object_key: objectAsset.asset_key,
      },
      virtual: true,
      parentObject: objectAsset,
    })))
})

const industryKnowledgePackGraphTypeGroups = computed(() => {
  return industryKnowledgeGraphTypeOrder
    .map(type => {
      const baseAssets = selectedIndustryKnowledgePackAssets.value.filter(asset => asset.asset_type === type)
      return {
        type,
      label: formatIndustryKnowledgeAssetType(type),
      assets: baseAssets,
      displayCount: baseAssets.length,
      }
    })
    .filter(group => group.assets.length || group.displayCount)
})

const industryKnowledgePackGraphNodes = computed(() => {
  const pack = selectedIndustryKnowledgePack.value
  if (!pack) return []
  const totalGroups = Math.max(industryKnowledgePackGraphTypeGroups.value.length, 1)
  const categoryAngleByType = new Map()
  const visibleAssets = getIndustryKnowledgePackGraphVisibleAssets()
  const visibleAssetCounts = visibleAssets.reduce((counts, asset) => {
    const type = asset.virtual && asset.parentObject ? 'attribute' : asset.asset_type
    counts.set(type, (counts.get(type) || 0) + 1)
    return counts
  }, new Map())
  const visibleAssetIndexes = new Map()
  const nodes = [{
    id: 'industry-pack-center',
    title: pack.name || t('行业知识素材包'),
    label: pack.name || t('行业知识素材包'),
    summary: pack.description || t('行业候选语义素材'),
    type: 'pack',
    level: 'center',
    layerRadius: 0,
    childCount: industryKnowledgePackGraphTypeGroups.value.length,
  }]
  industryKnowledgePackGraphTypeGroups.value.forEach((group, index) => {
    const angle = getIndustryKnowledgeGraphCategoryAngle(index, totalGroups)
    categoryAngleByType.set(group.type, angle)
    const position = getIndustryKnowledgeGraphPolarPosition(angle, 145)
    nodes.push({
      id: getIndustryKnowledgeGraphCategoryNodeId(group.type),
      title: group.label,
      label: group.label,
      summary: t('{0} 条{1}', [group.displayCount || group.assets.length, group.label]),
      type: group.type,
      typeLabel: t('素材类别'),
      level: 'category',
      layerRadius: 145,
      angle,
      targetX: position.x,
      targetY: position.y,
      groupIndex: index,
      childCount: group.displayCount || group.assets.length,
    })
  })
  visibleAssets.forEach((asset, assetIndex) => {
    const assetType = asset.virtual && asset.parentObject ? 'attribute' : asset.asset_type
    const localIndex = visibleAssetIndexes.get(assetType) || 0
    visibleAssetIndexes.set(assetType, localIndex + 1)
    const parentCategoryId = asset.virtual && asset.parentObject ? null : getIndustryKnowledgeGraphCategoryNodeId(asset.asset_type)
    const angle = getIndustryKnowledgeGraphAssetAngle(asset, {
      index: localIndex,
      count: visibleAssetCounts.get(assetType) || 1,
      categoryAngleByType,
    })
    const position = getIndustryKnowledgeGraphPolarPosition(angle, getIndustryKnowledgeGraphAssetLayerRadius(asset))
    nodes.push({
      id: getIndustryKnowledgeGraphAssetNodeId(asset, assetIndex),
      title: asset.title || asset.canonical_name || t('未命名素材'),
      label: asset.title || asset.canonical_name || t('未命名素材'),
      summary: asset.summary || t('暂无说明'),
      type: asset.asset_type,
      typeLabel: formatIndustryKnowledgeAssetType(asset.asset_type),
      level: 'leaf',
      layerRadius: getIndustryKnowledgeGraphAssetLayerRadius(asset),
      angle,
      targetX: position.x,
      targetY: position.y,
      asset,
      parentCategoryId,
      childCount: getIndustryKnowledgeAssetChildCount(asset),
    })
  })
  return nodes
})

const industryKnowledgePackGraphEdges = computed(() => {
  const links = []
  const nodes = industryKnowledgePackGraphNodes.value
  const objectNodes = nodes.filter(node => node.asset?.asset_type === 'object')
  const nodeByAssetId = new Map(nodes.filter(node => node.asset).map(node => [String(node.asset.id || node.asset.asset_key), node]))

  industryKnowledgePackGraphTypeGroups.value.forEach(group => {
    links.push({
      id: `industry-pack-category-${group.type}`,
      source: 'industry-pack-center',
      target: getIndustryKnowledgeGraphCategoryNodeId(group.type),
      kind: 'contains',
    })
  })

  nodes
    .filter(node => node.level === 'leaf' && node.parentCategoryId)
    .forEach(node => {
      links.push({
        id: `industry-pack-category-asset-${node.parentCategoryId}-${node.id}`,
        source: node.parentCategoryId,
        target: node.id,
        kind: 'contains',
      })
    })

  nodes
    .filter(node => node.asset?.asset_type === 'attribute' && node.asset.parentObject)
    .forEach(node => {
      const parent = nodeByAssetId.get(String(node.asset.parentObject.id || node.asset.parentObject.asset_key))
      if (!parent) return
      links.push({
        id: `industry-pack-object-attribute-${parent.id}-${node.id}`,
        source: parent.id,
        target: node.id,
        kind: 'material_context',
      })
    })

  selectedIndustryKnowledgePackAssets.value
    .filter(asset => asset.asset_type === 'relation')
    .forEach((relation, relationIndex) => {
      const endpoints = getIndustryKnowledgeRelationEndpoints(relation)
      const sourceNode = findIndustryKnowledgeObjectNodeByName(objectNodes, endpoints.source)
      const targetNode = findIndustryKnowledgeObjectNodeByName(objectNodes, endpoints.target)
      if (!sourceNode || !targetNode || sourceNode.id === targetNode.id) return
      links.push({
        id: `industry-pack-relation-${relation.id || relation.asset_key || relationIndex}`,
        source: sourceNode.id,
        target: targetNode.id,
        kind: 'semantic_relation',
        label: relationIndustryKnowledgePredicateLabel(relation),
      })
    })
  return links
})

function getIndustryKnowledgeComparison(pack) {
  return industryKnowledgeComparisons.value?.[Number(pack?.id)] || null
}

function getIndustryKnowledgeCandidateAssets(pack) {
  const comparison = getIndustryKnowledgeComparison(pack)
  const assets = Array.isArray(comparison?.candidate_assets) ? comparison.candidate_assets : []
  if (assets.length) return assets.filter(asset => asset?.id)
  return getIndustryKnowledgeAssetsByPack(pack).filter(asset => asset?.adoption_status !== 'adopted')
}

function getIndustryKnowledgeAssetCount(pack, assetType = '') {
  const assets = getIndustryKnowledgeAssetsByPack(pack)
  if (!assets.length && !industryKnowledgePackDetailCache.value[String(pack?.id)]?.assets) {
    if (!assetType) return Number(pack?.asset_count || 0)
    return '...'
  }
  if (!assetType) return assets.length
  return assets.filter(asset => asset.asset_type === assetType).length
}

function getIndustryKnowledgeComparisonCount(pack, key) {
  const summary = getIndustryKnowledgeComparison(pack)?.summary || {}
  const value = Number(summary[key] || 0)
  return Number.isFinite(value) ? value : 0
}

function formatIndustryKnowledgeAssetType(assetType) {
  const labels = {
    object: '对象',
    attribute: '候选属性',
    relation: '关系',
    term: t('业务术语'),
    rule: t('规则'),
    flow: t('业务流程'),
    metric: t('业务指标'),
    code_set: t('码表口径'),
    quality_constraint: t('质量约束'),
    scenario: t('适用场景'),
  }
  return labels[assetType] || t('素材')
}

function getIndustryKnowledgeAssetThemeKey(asset) {
  const payload = asset?.payload && typeof asset.payload === 'object' ? asset.payload : {}
  const text = [
    asset?.title,
    asset?.summary,
    asset?.asset_key,
    payload.name,
    payload.canonical_name,
    payload.object_name,
    payload.subject,
    payload.object,
    payload.source,
    payload.target,
    Array.isArray(payload.aliases) ? payload.aliases.join(' ') : '',
  ].filter(Boolean).join(' ').toLowerCase()
  if (asset?.asset_type === 'rule' || asset?.asset_type === 'code_set' || asset?.asset_type === 'quality_constraint' || /规则|校验|质量|码表|口径|约束|一致性|完整性/.test(text)) return 'quality_rule'
  if (asset?.asset_type === 'metric' || asset?.asset_type === 'scenario' || /指标|分析|问答|语义|同步|发布|报表|看板|应用/.test(text)) return 'analytics_sync'
  if (asset?.asset_type === 'flow' || /流程|生命周期|状态|流转|审批|履约|售后|处理|闭环/.test(text)) return 'process_lifecycle'
  if (/订单|工单|合同|交易|案件|票据|保单|账单|发票|支付|结算|赔付/.test(text)) return 'order_case'
  if (/商品|产品|设备|资产|库存|门店|地点|地址|区域|仓库|资源|物料/.test(text)) return 'resource_site'
  if (/客户|用户|会员|客服|员工|人员|主体|组织|企业|供应商|患者|医生|账户/.test(text)) return 'subject_service'
  if (asset?.asset_type === 'relation') return 'process_lifecycle'
  return 'subject_service'
}

function getIndustryKnowledgePayload(asset = {}) {
  return asset?.payload && typeof asset.payload === 'object' ? asset.payload : {}
}

function getIndustryKnowledgeAssetDetailItems(asset = {}) {
  const payload = getIndustryKnowledgePayload(asset)
  if (Array.isArray(payload.attributes) && payload.attributes.length) {
    return payload.attributes.map(item => {
      if (typeof item === 'string') return item
      return item.display_name || item.name || item.title || ''
    }).filter(Boolean)
  }
  if (Array.isArray(payload.suggested_outputs) && payload.suggested_outputs.length) return payload.suggested_outputs
  if (Array.isArray(payload.fields) && payload.fields.length) return payload.fields
  if (Array.isArray(payload.metrics) && payload.metrics.length) return payload.metrics
  if (Array.isArray(payload.steps) && payload.steps.length) return payload.steps
  if (Array.isArray(payload.values) && payload.values.length) return payload.values
  if (payload.normalized_values && typeof payload.normalized_values === 'object') {
    return Object.entries(payload.normalized_values).flatMap(([key, values]) => (
      Array.isArray(values) ? values.map(value => `${key}:${value}`) : [key]
    ))
  }
  if (payload.code_sets && typeof payload.code_sets === 'object') {
    return Object.entries(payload.code_sets).flatMap(([key, values]) => (
      Array.isArray(values) ? values.map(value => `${key}:${value}`) : [key]
    ))
  }
  return []
}

function getIndustryKnowledgePackGraphVisibleAssets() {
  return industryKnowledgePackGraphTypeGroups.value.flatMap(group => {
    return group.assets.slice(0, industryKnowledgeGraphCategoryLimit)
  })
}

function getIndustryKnowledgeGraphAssetNodeId(asset, index = 0) {
  return `industry-pack-asset-${asset?.id || asset?.asset_key || `${asset?.asset_type || 'item'}-${index}`}`
}

function getIndustryKnowledgeGraphCategoryNodeId(type) {
  return `industry-pack-category-${type || 'other'}`
}

function getIndustryKnowledgeGraphCategoryAngle(index = 0, total = 1) {
  const step = (Math.PI * 2) / Math.max(total, 1)
  return -Math.PI / 2 + index * step
}

function getIndustryKnowledgeGraphPolarPosition(angle, radius) {
  return {
    x: Math.cos(angle) * radius,
    y: Math.sin(angle) * radius,
  }
}

function getIndustryKnowledgeGraphAssetLayerRadius(asset = {}) {
  if (asset.asset_type === 'object') return 245
  if (asset.asset_type === 'relation') return 285
  if (asset.asset_type === 'attribute') return 360
  if (asset.asset_type === 'rule' || asset.asset_type === 'quality_constraint') return 330
  if (asset.asset_type === 'flow' || asset.asset_type === 'term') return 310
  return 340
}

function getIndustryKnowledgeGraphAssetAngle(asset = {}, options = {}) {
  const { index = 0, count = 1, categoryAngleByType = new Map() } = options
  const assetType = asset.virtual && asset.parentObject ? 'attribute' : asset.asset_type
  const baseAngle = asset.parentObject
    ? getIndustryKnowledgeGraphAssetAngle(asset.parentObject, { index: 0, count: 1, categoryAngleByType })
    : (categoryAngleByType.get(assetType) ?? -Math.PI / 2)
  const spread = asset.asset_type === 'attribute' ? Math.PI / 5 : Math.PI / 3.4
  if (count <= 1) return baseAngle
  const normalizedIndex = index - (count - 1) / 2
  const step = Math.min(spread / Math.max(count - 1, 1), Math.PI / 22)
  return baseAngle + normalizedIndex * step
}

function normalizeIndustryKnowledgeGraphName(value) {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/候选|对象|实体|表|类/g, '')
    .replace(/[\s_:\-（）()【】[\]{}"'“”‘’]/g, '')
}

function getIndustryKnowledgeAssetNameCandidates(asset = {}) {
  const payload = getIndustryKnowledgePayload(asset)
  const aliases = Array.isArray(payload.aliases) ? payload.aliases : []
  return [
    asset.title,
    asset.asset_key,
    asset.canonical_name,
    payload.name,
    payload.canonical_name,
    payload.object_name,
    payload.display_name,
    ...aliases,
  ].map(normalizeIndustryKnowledgeGraphName).filter(Boolean)
}

function industryKnowledgeAssetMatchesName(asset = {}, name = '') {
  const normalized = normalizeIndustryKnowledgeGraphName(name)
  if (!normalized) return false
  return getIndustryKnowledgeAssetNameCandidates(asset).some(candidate => (
    candidate === normalized || candidate.includes(normalized) || normalized.includes(candidate)
  ))
}

function getIndustryKnowledgeRelationEndpoints(asset = {}) {
  const payload = getIndustryKnowledgePayload(asset)
  return {
    source: payload.subject || payload.source || payload.from || payload.left || '',
    target: payload.object || payload.target || payload.to || payload.right || '',
  }
}

function relationIndustryKnowledgePredicateLabel(asset = {}) {
  const payload = getIndustryKnowledgePayload(asset)
  return payload.predicate || payload.relation_type || asset.title || t('关联')
}

function findIndustryKnowledgeObjectNodeByName(objectNodes = [], name = '') {
  return objectNodes.find(node => industryKnowledgeAssetMatchesName(node.asset, name)) || null
}

function industryKnowledgeAssetMatchesObject(asset = {}, objectAsset = {}) {
  const objectNames = getIndustryKnowledgeAssetNameCandidates(objectAsset)
  if (!objectNames.length) return false
  if (asset.asset_type === 'relation') {
    const endpoints = getIndustryKnowledgeRelationEndpoints(asset)
    const endpointNames = [endpoints.source, endpoints.target].map(normalizeIndustryKnowledgeGraphName).filter(Boolean)
    if (endpointNames.some(name => objectNames.some(candidate => (
      name === candidate || name.includes(candidate) || candidate.includes(name)
    )))) return true
  }
  const haystack = normalizeIndustryKnowledgeGraphName([
    asset.title,
    asset.summary,
    asset.asset_key,
    JSON.stringify(getIndustryKnowledgePayload(asset)),
  ].filter(Boolean).join(' '))
  if (!haystack) return false
  return objectNames.some(name => haystack.includes(name) || name.includes(haystack))
}

function getIndustryKnowledgeAssetChildCount(asset = {}) {
  const detailCount = getIndustryKnowledgeAssetDetailItems(asset).length
  if (asset.asset_type !== 'object') return detailCount
  const relationCount = selectedIndustryKnowledgePackAssets.value
    .filter(item => item.asset_type === 'relation' && industryKnowledgeAssetMatchesObject(item, asset))
    .length
  return detailCount + relationCount
}

function selectIndustryKnowledgePack(pack) {
  selectedIndustryKnowledgePackId.value = pack?.id || null
  if (pack?.id) {
    void ensureIndustryKnowledgePackDetail(pack.id)
  }
}

async function ensureIndustryKnowledgePackDetail(packId, options = {}) {
  const pid = projectId.value
  const key = String(packId || '')
  if (!pid || !key) return null
  if (
    !options.force
    && industryKnowledgePackDetailCache.value[key]?.assets
    && industryKnowledgeComparisons.value[Number(packId)]
  ) {
    return industryKnowledgePackDetailCache.value[key]
  }
  if (industryKnowledgePackDetailLoadingMap.value[key]) return null
  industryKnowledgePackDetailLoadingMap.value = { ...industryKnowledgePackDetailLoadingMap.value, [key]: true }
  industryKnowledgePackDetailErrorMap.value = { ...industryKnowledgePackDetailErrorMap.value, [key]: '' }
  try {
    const [detailResponse, comparisonResponse] = await Promise.all([
      api.industryKnowledge.getPack(packId),
      api.industryKnowledge.comparePack(pid, packId),
    ])
    const detail = unwrapIndustryKnowledgePayload(detailResponse)
    const summary = industryKnowledgePacks.value.find(pack => Number(pack.id) === Number(packId)) || {}
    const normalized = { ...summary, ...(detail || {}) }
    industryKnowledgePackDetailCache.value = {
      ...industryKnowledgePackDetailCache.value,
      [key]: normalized,
    }
    const comparison = unwrapIndustryKnowledgePayload(comparisonResponse)
    industryKnowledgeComparisons.value = {
      ...industryKnowledgeComparisons.value,
      [Number(packId)]: comparison,
    }
    return normalized
  } catch (error) {
    console.warn('Failed to load industry knowledge pack detail:', packId, error)
    industryKnowledgePackDetailErrorMap.value = {
      ...industryKnowledgePackDetailErrorMap.value,
      [key]: error?.message || '行业知识素材包详情加载失败',
    }
    return null
  } finally {
    industryKnowledgePackDetailLoadingMap.value = {
      ...industryKnowledgePackDetailLoadingMap.value,
      [key]: false,
    }
  }
}

async function loadIndustryKnowledgePacks(pid = projectId.value, options = {}) {
  if (!pid) {
    industryKnowledgePacks.value = []
    projectIndustryContext.value = { packs: [], assets: [], typeCounts: {} }
    industryKnowledgeUsageSummary.value = { summary: {}, packs: [] }
    return
  }
  industryKnowledgeLoading.value = true
  try {
    const [packsResponse, contextResponse, usageResponse] = await Promise.all([
      api.industryKnowledge.listPacks({ summary_only: true }),
      api.industryKnowledge.getProjectContext(pid, { limit: 80 }),
      api.industryKnowledge.getProjectUsageSummary(pid),
    ])
    const packPayload = unwrapIndustryKnowledgePayload(packsResponse)
    const contextPayload = unwrapIndustryKnowledgePayload(contextResponse)
    const usagePayload = unwrapIndustryKnowledgePayload(usageResponse)
    const packs = Array.isArray(packPayload.packs) ? packPayload.packs : []
    industryKnowledgePacks.value = packs
    if (selectedIndustryKnowledgePackId.value && !packs.some(pack => Number(pack.id) === Number(selectedIndustryKnowledgePackId.value))) {
      selectedIndustryKnowledgePackId.value = null
    }
    projectIndustryContext.value = {
      packs: Array.isArray(contextPayload.bound_packs) ? contextPayload.bound_packs : [],
      assets: Array.isArray(contextPayload.matched_assets) ? contextPayload.matched_assets : [],
      typeCounts: contextPayload.type_counts || {},
      usageBoundary: contextPayload.usage_boundary || '',
    }
    industryKnowledgeUsageSummary.value = {
      summary: usagePayload.summary || {},
      packs: Array.isArray(usagePayload.packs) ? usagePayload.packs : [],
      usageBoundary: usagePayload.usage_boundary || '',
    }
  } catch (error) {
    console.warn('Failed to load industry knowledge packs:', error)
    message.error(t('加载行业知识素材包失败'))
  } finally {
    industryKnowledgeLoading.value = false
  }
  if (options.forceSelectedDetail && selectedIndustryKnowledgePackId.value) {
    void ensureIndustryKnowledgePackDetail(selectedIndustryKnowledgePackId.value, {
      force: true,
    })
  }
}

async function openIndustryKnowledgePackModal() {
  showIndustryKnowledgePackModal.value = true
  await loadIndustryKnowledgePacks()
}

async function bindIndustryKnowledgePack(pack) {
  const pid = projectId.value
  if (!pid || !pack?.id) return
  industryKnowledgeBusyKey.value = `bind:${pack.id}`
  try {
    await api.industryKnowledge.bindPack({
      project_id: pid,
      pack_id: pack.id,
      reason: t('作为本项目建模前的行业参考素材'),
    })
    message.success(t('已启用行业知识素材包'))
    await loadIndustryKnowledgePacks(pid, { forceSelectedDetail: true })
  } catch (error) {
    console.warn('Failed to bind industry knowledge pack:', error)
    message.error(t('启用行业知识素材包失败'))
  } finally {
    industryKnowledgeBusyKey.value = ''
  }
}

async function unbindIndustryKnowledgePack(pack) {
  const pid = projectId.value
  if (!pid || !pack?.id) return
  industryKnowledgeBusyKey.value = `unbind:${pack.id}`
  try {
    await api.industryKnowledge.unbindPack({
      project_id: pid,
      pack_id: pack.id,
    })
    message.success(t('已停用行业知识素材包'))
    await loadIndustryKnowledgePacks(pid, { forceSelectedDetail: true })
  } catch (error) {
    console.warn('Failed to unbind industry knowledge pack:', error)
    message.error(t('停用行业知识素材包失败'))
  } finally {
    industryKnowledgeBusyKey.value = ''
  }
}

async function adoptIndustryKnowledgeAssets(pack) {
  const pid = projectId.value
  const assetIds = getIndustryKnowledgeCandidateAssets(pack).map(asset => asset.id).filter(Boolean)
  if (!pid || !pack?.id || !assetIds.length) {
    message.warning(t('当前行业包没有新的可采纳素材'))
    return
  }
  industryKnowledgeBusyKey.value = `adopt:${pack.id}`
  try {
    await api.industryKnowledge.adoptAssets({
      project_id: pid,
      asset_ids: assetIds,
      reason: t('从「{0}」采纳为项目知识资产', [pack.name || t('行业知识素材包')]),
    })
    message.success(t('已采纳为项目知识资产'))
    await Promise.all([
      loadIndustryKnowledgePacks(pid, { forceSelectedDetail: true }),
      loadWorkbenchResources(),
    ])
  } catch (error) {
    console.warn('Failed to adopt industry knowledge assets:', error)
    message.error(t('采纳行业知识素材失败'))
  } finally {
    industryKnowledgeBusyKey.value = ''
  }
}

function buildKnowledgeFileReextractIntent(file = {}) {
  const fileName = file.file_name || file.name || t('这个文件')
  return t('请重新提取知识文件「{0}」中的知识。', [fileName])
}

function hasFieldMappingEvidence(attr = {}) {
  return Boolean(
    attr.source_field
    || attr.source_column
    || attr.source_table
    || attr.table_name
    || attr.field_mapping
    || attr.mapping_rule
    || (Array.isArray(attr.source_fields) && attr.source_fields.length)
    || (Array.isArray(attr.source_columns) && attr.source_columns.length)
  )
}

function parseOntologyPath(value = '') {
  const text = String(value || '').trim()
  if (!text || text === '未映射') return null
  const first = text.split(/[、,，/]/).map(item => item.trim()).find(Boolean) || ''
  const [className, ...attrParts] = first.split('.')
  if (!className || !attrParts.length) return null
  return {
    className,
    attributeName: attrParts.join('.'),
    label: first,
  }
}

function resolveNodeType(node = {}) {
  const safeNode = node || {}
  const kind = String(safeNode.kind || '')
  if (kind.includes('数据来源')) return 'datasource'
  if (['源表', 'Sheet', '逻辑表'].includes(kind)) return 'table'
  if (kind.includes('字段') || kind.includes('属性')) return 'field'
  return 'generic'
}

function normalizeChangeText(value = '') {
  return String(value || '').trim().toLowerCase()
}

function resolveNodeChangeScope(node = {}) {
  const nodeType = node.nodeType || node.type || resolveNodeType(node)
  const payload = node.payload || {}
  return {
    nodeType,
    datasourceId: Number(
      node.datasourceId
      || node.rawSource?.id
      || payload.datasourceId
      || payload.datasource_id
      || 0,
    ) || null,
    datasourceName: node.datasourceName || node.title || payload.datasourceName || payload.datasource_name || '',
    tableName: node.tableName || payload.tableName || payload.table_name || '',
    fieldName: node.fieldName || node.title || payload.fieldName || payload.field_name || '',
    className: node.className || payload.class_name || payload.name || '',
    relationClasses: uniqueNonEmptyStrings([
      payload.from_class,
      payload.to_class,
      payload.source_class,
      payload.target_class,
    ]),
  }
}

function changeMatchesNode(change = {}, node = {}) {
  const scope = resolveNodeChangeScope(node)
  const changeDatasourceId = Number(change.datasourceId || 0) || null
  const changeDatasource = normalizeChangeText(change.datasourceName)
  const changeTable = normalizeChangeText(change.tableName)
  const changeTableNames = new Set([
    changeTable,
    ...(change.tableNames || []).map(normalizeChangeText),
  ].filter(Boolean))
  const changeField = normalizeChangeText(change.fieldName)
  const affected = new Set((change.affectedClasses || []).map(normalizeChangeText))
  const datasourceMatches = scope.datasourceId && changeDatasourceId
    ? scope.datasourceId === changeDatasourceId
    : changeDatasource === normalizeChangeText(scope.datasourceName)

  if (scope.nodeType === 'datasource') {
    return datasourceMatches
  }
  if (scope.nodeType === 'table') {
    return changeTableNames.has(normalizeChangeText(scope.tableName))
      && (!scope.datasourceName || datasourceMatches)
  }
  if (scope.nodeType === 'field') {
    return changeTable === normalizeChangeText(scope.tableName)
      && changeField === normalizeChangeText(scope.fieldName)
  }
  if (scope.nodeType === 'ontology-object') {
    return affected.has(normalizeChangeText(scope.className))
  }
  if (scope.nodeType === 'ontology-attribute') {
    return affected.has(normalizeChangeText(scope.className))
  }
  if (scope.nodeType === 'ontology-relation') {
    return scope.relationClasses.some(item => affected.has(normalizeChangeText(item)))
  }
  return false
}

function resolveChangesForNode(node = {}) {
  if (!node || !Object.keys(node).length) return []
  return workbenchChanges.value.filter(change => changeMatchesNode(change, node))
}

function resolveChangeSummaryForNode(node = {}) {
  const changes = resolveChangesForNode(node)
  return {
    ...summarizeWorkbenchChanges(changes),
    changes,
  }
}

function getTreeChangeSummary(node = {}) {
  return resolveChangeSummaryForNode(resolveTreeSlotNode(node) || node)
}

function shouldShowTreeChangeBadge(node = {}) {
  const data = resolveTreeSlotNode(node)
  const type = data.nodeType || data.type || resolveNodeType(data)
  if (!data?.key) return false
  if (data.nodeType === 'field') return false
  if (data.nodeType === 'ontology-attribute') return false
  return !['field', 'ontology-attribute'].includes(type)
}

function getTreeChangeBadgeLabel(summary = {}) {
  // 只提示「需要用户处理」的变更：已结案的历史记录不给徽标（用户对它做不了任何事，
  // 出现在树上只会制造噪音；要追溯历史请走变更待办中心/接口）。
  if (!summary?.activeTotal) return ''
  if (summary.high) return t('高风险 {0}', [summary.high])
  return t('待处理 {0}', [summary.activeTotal])
}

function getTreeChangeBadgeTitle(summary = {}) {
  if (!summary?.activeTotal) return ''
  const parts = [
    summary.structure ? t('结构变更 {0}', [summary.structure]) : '',
    summary.data ? t('数据变更 {0}', [summary.data]) : '',
    summary.high ? t('高风险 {0}', [summary.high]) : '',
  ].filter(Boolean)
  const activeText = parts.length ? parts.join('，') : t('待处理变更 {0}', [summary.activeTotal])
  if (summary.high) {
    return t('{0}。高风险表示当前待处理变更可能影响本体对象、关系两端、字段映射或后续数据同步，需要优先复核。', [activeText])
  }
  return t('{0}。表示该资源关联的数据结构或数据内容发生变化，建议检查是否需要更新本体和映射。', [activeText])
}

function resolveObjectAttributeCell(row = {}, column = {}) {
  const value = row?.[column.key]
  if (column.key === 'status') return value || (row.mappingCount ? t('已映射') : t('待补映射'))
  return value == null || value === '' ? '-' : String(value)
}

function resolveInspectorIssueCount(node = {}) {
  // 只统计真实质量问题；顶层 recommendations 是未评估维度的依据缺口建议，不计入问题数
  const detail = node?.detail || {}
  const report = detail.qualityReport || node?.qualityReport || {}
  const detailIssueCount = Array.isArray(detail?.qualityIssues) ? detail.qualityIssues.length : 0
  const nodeIssueCount = Array.isArray(node?.qualityIssues) ? node.qualityIssues.length : 0
  const reportIssueCount = Array.isArray(report?.issues) ? report.issues.length : 0
  const summaryIssueCount = Number(detail?.qualitySummary?.issueCount || node?.qualitySummary?.issueCount || 0)
  return Math.max(detailIssueCount, nodeIssueCount, reportIssueCount, summaryIssueCount)
}

function getInspectorTabBadge(tabKey) {
  if (selectedNodeType.value === 'knowledge-asset') return ''
  if (tabKey === 'capabilities' && selectedNodeType.value === 'ontology-object') {
    const payload = selectedNode.value?.payload || {}
    const actionCount = Array.isArray(payload.actions) ? payload.actions.length : 0
    const functionCount = Array.isArray(payload.functions) ? payload.functions.length : 0
    const total = actionCount + functionCount
    return total ? String(total) : ''
  }
  if (tabKey === 'issues') {
    const issueCount = resolveInspectorIssueCount(selectedNode.value)
    return issueCount ? String(issueCount) : ''
  }
  return ''
}

function getDrawerTabBadge(tabKey) {
  if (tabKey === 'working') {
    const changed = Boolean(workbenchLifecycleSummary.value?.working_copy?.changed_since_published)
    return changed ? { text: t('有变更'), tone: 'changed' } : { text: t('无变更'), tone: 'clean' }
  }
  if (tabKey === 'candidates') {
    // 与待提交版本列表同口径：只算当前仍可发布（草稿未变）的候选；
    // 已取消/已过期版本是历史记录，不再占用「待提交」角标。
    const count = (workbenchReleaseCandidates.value || []).filter(isActionableReleaseCandidate).length
    return count > 0 ? count : ''
  }
  if (tabKey === 'published') {
    const count = (workbenchVersionHistory.value || []).length
    return count > 0 ? count : ''
  }
  if (tabKey === 'decision-trace') return modelingDecisionTrace.value?.blocker_count ? String(modelingDecisionTrace.value.blocker_count) : ''
  return ''
}

function getRailTabBadge(tabKey) {
  if (tabKey === 'data') return workbenchDatasourceCount.value ? String(workbenchDatasourceCount.value) : ''
  if (tabKey === 'knowledge') return workbenchKnowledgeCount.value ? String(workbenchKnowledgeCount.value) : ''
  if (tabKey === 'analyticsSemantics') return workbenchAnalyticsSemanticCount.value ? String(workbenchAnalyticsSemanticCount.value) : ''
  if (tabKey === 'questions') return workbenchQuestionCount.value ? String(workbenchQuestionCount.value) : ''
  if (tabKey === 'objects') return workbenchObjectCount.value ? String(workbenchObjectCount.value) : ''
  return ''
}

function openKnowledgeGraphRail() {
  activeRailTab.value = 'knowledge'
  showTransientKnowledgeGraphTab.value = true
  activeWorkbenchGraphView.value = 'knowledge'
  lastKnownWorkbenchGraphView.value = 'knowledge'
  selectedWorkbenchResource.value = null
  selectedTreeKey.value = ''
  selectedTreeNode.value = null
  structureFocus.value = null
  attributeSourceFocus.value = null
  selectedOntologyRelationKey.value = ''
  selectedOntologyRelationGroupKey.value = ''
  void ensureWorkbenchRailTabLoaded('knowledge')
}

function openQuestionWorkbenchRail() {
  activeRailTab.value = 'questions'
  showTransientKnowledgeGraphTab.value = false
  activeWorkbenchGraphView.value = 'questions'
  lastKnownWorkbenchGraphView.value = 'questions'
  resourcePanelOpen.value = false
  selectedWorkbenchResource.value = null
  structureFocus.value = null
  attributeSourceFocus.value = null
  selectedKnowledgeReferenceClassNames.value = []
  selectedOntologyRelationKey.value = ''
  selectedOntologyRelationGroupKey.value = ''
  const first = treeGroups.questions?.[0]
  selectedTreeKey.value = first?.key || ''
  selectedTreeNode.value = first || null
  void ensureWorkbenchRailTabLoaded('questions')
}

function handleOpenKnowledgeOntologyTarget(action = {}) {
  const targetType = String(action.targetType || action.target_type || '').toLowerCase()
  const targetKey = String(action.targetKey || action.target_key || '').trim()
  if (!targetType || !targetKey) {
    message.warning(t('缺少本体目标，无法定位'))
    return
  }
  showTransientKnowledgeGraphTab.value = false
  selectedWorkbenchResource.value = null
  selectedOntologyRelationGroupKey.value = ''
  if (targetType === 'object') {
    const className = action.className || targetKey
    const ontologyTreeNode = findOntologyObjectTreeNode(className)
    activeRailTab.value = 'objects'
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    selectedKnowledgeReferenceClassNames.value = [className]
    selectedOntologyRelationKey.value = ''
    if (ontologyTreeNode) {
      selectedTreeKey.value = ontologyTreeNode.key
      selectedTreeNode.value = ontologyTreeNode
      pendingStructureFocus.value = buildStructureFocusFromTreeNode(ontologyTreeNode)
    }
    message.info(t('已定位本体对象：{0}', [className]))
    return
  }
  if (targetType === 'attribute') {
    const [classNameFromKey, ...attributeParts] = targetKey.split('.')
    const className = action.className || classNameFromKey || ''
    const attributeName = action.attributeName || attributeParts.join('.') || ''
    if (!className || !attributeName) {
      message.warning(t('缺少本体属性路径，无法定位'))
      return
    }
    const ontologyTreeNode = findOntologyAttributeTreeNode(className, attributeName)
    activeRailTab.value = 'objects'
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    selectedOntologyRelationKey.value = ''
    if (ontologyTreeNode) {
      // 映射规则画布已删除（用户 2026-11-25）：定位到属性并打开详情浮框。
      selectedTreeKey.value = ontologyTreeNode.key
      selectedTreeNode.value = ontologyTreeNode
      inspectorTab.value = 'detail'
      resourcePanelOpen.value = true
    }
    message.info(t('已定位本体属性：{0}.{1}', [className, attributeName]))
    return
  }
  if (targetType === 'relation' || targetType === 'relationship') {
    activeRailTab.value = 'objects'
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    selectedOntologyRelationKey.value = targetKey
    selectedKnowledgeReferenceClassNames.value = []
    message.info(t('已定位本体关系'))
  }
}

/** 用户 2026-09-30：本体画布「可回答率」→ 知识资产 rail TAB（画布视图由画布自己切到 knowledge）。 */
function handleOpenBusinessQuestions() {
  switchRailTab('knowledge')
}

function resolveGraphViewForRailTab(key) {
  if (key === 'data') return 'source'
  if (key === 'knowledge') return 'knowledge'
  if (key === 'objects') return 'relation'
  // 用户 2026-09-30（拍板"全删"）：`questions` 视图已随老业务问题页面删除，这里不再返回它。
  if (key === 'analyticsSemantics') return 'analytics-semantics'
  return ''
}

function buildModelingReportPanelData() {
  return buildWorkbenchModelingReportPanelData({
    currentModelingReport: currentModelingReport.value,
    industryKnowledgeTrace: buildCurrentIndustryKnowledgeTrace(),
    ontologyClasses: ontologyClasses.value,
    ontologyRelationships: ontologyRelationships.value,
    ontologyAttributes: ontologyAttributes.value,
    sourceSchemaTables: sourceSchemaTables.value,
    knowledgeAssets: knowledgeAssets.value,
    workbenchQualitySummary: workbenchQualitySummary.value,
    workbenchCoverageSummary: workbenchCoverageSummary.value,
    businessQuestionStats: resolveBusinessQuestionStats(ontologyModelJson.value.metadata || {}),
    // 「需要关注的维度」与本体待办中心同口径：直接镜像待办中心条目。
    governanceTodoItems: governanceTodoSummary.value.items || [],
    governanceTodoLoaded: Boolean(governanceTodoSummary.value.loaded),
    uniqueNonEmptyStrings,
  })
}

function buildCurrentIndustryKnowledgeTrace() {
  const packs = Array.isArray(projectIndustryContext.value?.packs) ? projectIndustryContext.value.packs : []
  const assets = Array.isArray(projectIndustryContext.value?.assets) ? projectIndustryContext.value.assets : []
  return {
    packs: packs.map(pack => ({
      pack_id: pack.id || pack.pack_id,
      name: pack.name || pack.pack_name,
      version: pack.version || pack.pack_version,
      industry_id: pack.industry_id || pack.industry,
      status: pack.status,
    })),
    adopted_assets: assets
      .filter(asset => String(asset.adoption_status || asset.adoptionStatus || '').toLowerCase() === 'adopted' || asset.project_knowledge_id)
      .map(asset => ({
        asset_id: asset.id || asset.asset_id,
        title: asset.title || asset.name,
        asset_type: asset.asset_type || asset.assetType,
        pack_name: asset.pack_name || asset.packName,
        project_knowledge_type: asset.project_knowledge_type || asset.projectKnowledgeType,
        project_knowledge_id: asset.project_knowledge_id || asset.projectKnowledgeId,
        adoption_reason: asset.adoption_reason || asset.reason,
      })),
    usage_boundary: t('行业知识素材包是候选参考，不是项目事实；正式本体和映射必须由项目依据支撑。'),
  }
}

function projectHasIndustryTemplate(projectIdValue) {
  const targetProjectId = Number(projectIdValue || 0)
  const project = Number(projectStore.currentProject?.id || 0) === targetProjectId
    ? projectStore.currentProject
    : (projectStore.projects || []).find(item => Number(item.id) === targetProjectId)
  return Boolean(project?.industry_template_id)
}

async function resolveWorkbenchOntologyId(projectIdValue = projectId.value, lifecycle = null) {
  const requestedProjectId = Number(projectIdValue || 0)
  const isCurrent = () => isWorkbenchProjectCurrent(requestedProjectId, lifecycle)
  if (!requestedProjectId || !isCurrent()) return 0
  const currentModelProjectId = Number(
    ontologyStore.currentModel?.project_id
      || ontologyStore.currentModel?.projectId
      || 0,
  )
  let ontologyId = currentModelProjectId === requestedProjectId ? Number(currentOntologyId.value || 0) : 0
  if (!ontologyId) {
    let models = await ontologyStore.fetchModels(String(requestedProjectId))
    if (!isCurrent()) return 0
    if (!models.length && projectHasIndustryTemplate(requestedProjectId)) {
      await api.ontology.ensureWorkspace(requestedProjectId)
      if (!isCurrent()) return 0
      models = await ontologyStore.fetchModels(String(requestedProjectId))
      if (!isCurrent()) return 0
    }
    const latestModel = selectLatestOntologyModel(models)
    ontologyId = Number(latestModel?.id || latestModel?.ontology_id || 0)
  }
  return ontologyId
}

async function refreshWorkbenchOntology(
  projectIdValue = projectId.value,
  ontologyIdValue = 0,
  lifecycle = null,
) {
  const requestedProjectId = Number(projectIdValue || 0)
  const isCurrent = () => isWorkbenchProjectCurrent(requestedProjectId, lifecycle)
  if (!requestedProjectId || !isCurrent()) return null
  const ontologyId = Number(ontologyIdValue || await resolveWorkbenchOntologyId(requestedProjectId, lifecycle) || 0)
  if (!ontologyId || !isCurrent()) return null
  try {
    const model = await ontologyStore.fetchModel(String(requestedProjectId), String(ontologyId))
    return isCurrent() ? model : null
  } catch (e) {
    // 模型可能刚被删除（一键删除本体/治理侧删除），此时 getModel 返回 404。
    // 清空当前模型引用，让后续 resolveWorkbenchOntologyId 重新拉取最新模型列表，避免页面报错。
    if (String(e?.response?.status || e?.status || '') === '404') {
      ontologyStore.currentModel = null
      return null
    }
    throw e
  }
}

function resolveBusinessRefreshProjectId(payload = {}) {
  return Number(
    payload.project_id
      ?? payload.source?.project_id
      ?? payload.source?.execution_context?.project_id
      ?? payload.source?.context?.project_id
      ?? 0,
  )
}

/**
 * 项目数据域 → 需要重载的工作台资源 TAB（用户 2026-10-19）。
 * 一次 AI 事件只刷真的受影响的树/列表：例如只改了知识资产，就不再连带重拉数据来源表结构、分析结果和问数语义。
 * （本体域由编排器的 refreshOntology 动作单独负责，这里不重复。）
 */
const PROJECT_DATA_DOMAIN_TABS = {
  [PROJECT_DATA_DOMAIN.RESOURCES]: ['knowledge'], // 资料库文件也出现在知识资产的「文档资料」列表里
  [PROJECT_DATA_DOMAIN.DATASOURCES]: ['data'],
  [PROJECT_DATA_DOMAIN.KNOWLEDGE]: ['knowledge'],
  [PROJECT_DATA_DOMAIN.ANALYTICS]: ['analyticsSemantics'],
}

/** 重载单个资源 TAB；若刚好有并发加载在跑（会被加载守卫跳过），等它收尾后补一次。 */
async function reloadWorkbenchResourceTab(tab) {
  await ensureWorkbenchRailTabLoaded(tab, { force: true })
  if (!loadingWorkbenchTreeTabs[tab]) return
  await new Promise(resolve => setTimeout(resolve, 1200))
  if (loadingWorkbenchTreeTabs[tab] || !isWorkbenchProjectCurrent(Number(projectId.value))) return
  await ensureWorkbenchRailTabLoaded(tab, { force: true })
}

/** 重载指定资源 TAB，并同步本体派生的树分组与选中项。失败不向上抛（后台刷新不能打断页面）。 */
async function reloadWorkbenchResourceTabs(tabs = []) {
  const targets = [...new Set((Array.isArray(tabs) ? tabs : []).filter(Boolean))]
  if (!targets.length) return
  const results = await Promise.allSettled(targets.map(reloadWorkbenchResourceTab))
  const failed = results.filter(result => result.status === 'rejected')
  if (failed.length) {
    console.warn('Failed to reload some workbench tabs:', failed.map(result => result.reason))
  }
  if (!isWorkbenchProjectCurrent(Number(projectId.value))) return
  replaceOntologyDerivedTreeGroups()
  if (targets.includes(activeRailTab.value)) ensureSelectedTreeKey()
}

async function handleWorkbenchBusinessRefresh(payload = {}) {
  const payloadProjectId = resolveBusinessRefreshProjectId(payload)
  if (payloadProjectId && payloadProjectId !== Number(projectId.value)) return
  const events = Array.isArray(payload.events) ? payload.events : []
  const { domains, unknown } = resolveProjectDataBusinessDomains(events)
  // 未登记的事件集：保守回退到整包重载（宁可多刷一次，也不能漏刷）。
  if (unknown.length) {
    await loadWorkbenchResources({ refreshOntology: true })
    return
  }
  const tabs = domains.flatMap(domain => PROJECT_DATA_DOMAIN_TABS[domain] || [])
  // 映射定义 / 版本历史与树无关：只在事件真的涉及本体/映射/版本时取，
  // 知识、问数语义、数据来源事件不再顺带拉它们（原来每个事件都多 2 个请求）。
  const needsMappingRefresh = domains.includes(PROJECT_DATA_DOMAIN.ONTOLOGY)
    || events.some(event => String(event).includes('mapping'))
    || events.includes('refreshResources')
  const needsVersionRefresh = domains.includes(PROJECT_DATA_DOMAIN.ONTOLOGY)
    || events.includes('refreshResources')
  const tasks = [reloadWorkbenchResourceTabs(tabs)]
  if (needsMappingRefresh) {
    tasks.push(loadFieldMappingDefinitions(Number(projectId.value), currentOntologyId.value).catch(() => null))
  }
  if (needsVersionRefresh) {
    workbenchVersionHistoryCacheKey = ''
    workbenchChangesCacheKey = ''
    if (governanceTodoCenterOpen.value && governanceTopTab.value === 'version') {
      tasks.push(fetchWorkbenchVersionHistoryCached().catch(() => null))
    }
  }
  await Promise.all(tasks)
}

/**
 * 跨面板显式脏域（origin=manual）：例如在「资料库」面板上传/删除文档后，工作台若仍挂载着
 * （只是隐藏），它的知识资产「文档资料」列表要跟着刷新。
 * 不带 manual 的写请求（origin=api）由发起它的组件自己 reload，这里不重复拉，避免一次上传刷两遍。
 */
function handleProjectDataRefresh(detail = {}) {
  const pid = Number(detail.project_id || 0)
  if (!pid || pid !== Number(projectId.value)) return
  const origins = Array.isArray(detail.origins) ? detail.origins : [detail.origin].filter(Boolean)
  const domains = Array.isArray(detail.domains) ? detail.domains : []
  if (domains.includes(PROJECT_DATA_DOMAIN.ONTOLOGY) && origins.includes('api') && !origins.includes('manual')) refreshCurrentLifecycle()
  if (!origins.includes('manual')) return
  if (domains.includes(PROJECT_DATA_DOMAIN.ONTOLOGY)) {
    // 手动/跨面板触发的刷新强制立即执行（节流只约束 AI 运行期的连续事件）。
    handleOntologyGraphRefresh({ force: true })
  }
  const tabs = domains
    .filter(domain => domain !== PROJECT_DATA_DOMAIN.ONTOLOGY)
    .flatMap(domain => PROJECT_DATA_DOMAIN_TABS[domain] || [])
  void reloadWorkbenchResourceTabs(tabs)
}

/**
 * 本体图谱刷新节流（用户 2026-10-21："AI 在不停写本体，右边图谱一直刷，页面很卡"）。
 *
 * AI 建模一轮可能连续写几十次本体（每次一个 ontology_progress 事件），若每次都 fetchModel +
 * 重建画布，主线程会被反复打断。这里做单飞 + 最小间隔：
 *  · 同一时刻最多跑一次 `refreshWorkbenchOntology`；
 *  · 运行期事件快速合并，最快每 4s 刷一次；
 *  · 最后一个事件一定补刷（trailing），`done` 终态强制立即补刷，避免停在中间态。
 */
const ONTOLOGY_REFRESH_MIN_INTERVAL_MS = 4000
let ontologyRefreshInFlight = false
let ontologyRefreshPending = null
let ontologyRefreshLastAt = 0
let ontologyRefreshTimer = 0

function isForcedOntologyRefresh(payload = {}) {
  const eventType = String(payload?.source?.event_type || '').trim()
  return payload?.force === true || eventType === 'done' || eventType === 'manual'
}

async function runOntologyGraphRefresh(payload = {}) {
  const model = await refreshWorkbenchOntology(projectId.value, currentOntologyId.value)
  if (model) refreshCurrentLifecycle()
  // AI/后台触发的 refresh_ontology 也要同步刷新画布底部统计；
  // 否则结构已经更新、覆盖率/映射率仍是旧值（用户反馈）。
  void refreshWorkbenchDerivedStats().catch(() => null)
  return model
}

function scheduleOntologyRefreshPump() {
  if (ontologyRefreshTimer || ontologyRefreshInFlight || !ontologyRefreshPending) return
  const pending = ontologyRefreshPending
  const delay = pending.force
    ? 0
    : Math.max(0, ontologyRefreshLastAt + ONTOLOGY_REFRESH_MIN_INTERVAL_MS - Date.now())
  ontologyRefreshTimer = window.setTimeout(async () => {
    ontologyRefreshTimer = 0
    if (ontologyRefreshInFlight || !ontologyRefreshPending) return
    const next = ontologyRefreshPending
    ontologyRefreshPending = null
    ontologyRefreshInFlight = true
    try {
      await runOntologyGraphRefresh(next.payload)
    } catch (error) {
      console.warn('Failed to refresh ontology graph:', error)
    } finally {
      ontologyRefreshInFlight = false
      ontologyRefreshLastAt = Date.now()
      // 运行期可能又积压了新事件：继续排下一次（强制事件立即，普通事件等最小间隔）。
      scheduleOntologyRefreshPump()
    }
  }, delay)
}

function handleOntologyGraphRefresh(payload = {}) {
  const payloadProjectId = resolveBusinessRefreshProjectId(payload)
  if (payloadProjectId && payloadProjectId !== Number(projectId.value)) return null
  ontologyRefreshPending = {
    payload,
    force: Boolean(ontologyRefreshPending?.force || isForcedOntologyRefresh(payload)),
  }
  scheduleOntologyRefreshPump()
  return null
}

async function handleOntologyCapabilityChanged() {
  if (!projectId.value || !currentOntologyId.value) return

  // Graph selections keep a detached resource object for the inspector. Drop
  // that snapshot while reloading so the refreshed ontology tree becomes the
  // single source for the detail panel immediately after a CRUD operation.
  const selectedBeforeRefresh = selectedWorkbenchResource.value || selectedTreeNode.value || {}
  const selectedNodeTypeBeforeRefresh = selectedBeforeRefresh.nodeType || selectedBeforeRefresh.type || resolveNodeType(selectedBeforeRefresh)
  const classNameBeforeRefresh = String(
    selectedBeforeRefresh.className
      || selectedBeforeRefresh.class_name
      || selectedBeforeRefresh.payload?.className
      || selectedBeforeRefresh.payload?.class_name
      || selectedBeforeRefresh.payload?.entity_key
      || '',
  ).trim()
  const selectedKeyBeforeRefresh = selectedTreeKey.value || selectedBeforeRefresh.key || ''
  if (selectedNodeTypeBeforeRefresh === 'ontology-object') {
    selectedWorkbenchResource.value = null
  }

  await loadWorkbenchResources({
    projectId: projectId.value,
    refreshOntology: true,
  })

  const refreshedNode = (classNameBeforeRefresh && findOntologyObjectTreeNode(classNameBeforeRefresh))
    || (selectedKeyBeforeRefresh && treeIndex.value.get(selectedKeyBeforeRefresh))
  if (refreshedNode) {
    selectedTreeKey.value = refreshedNode.key
    selectedTreeNode.value = refreshedNode
    pendingStructureFocus.value = buildStructureFocusFromTreeNode(refreshedNode)
  }
}

const workbenchRefreshOrchestrator = createWorkbenchRefreshOrchestrator({
  refreshOntology: handleOntologyGraphRefresh,
  refreshCoverage: () => loadWorkbenchCoverageSummary(projectId.value, currentOntologyId.value),
  refreshQuality: () => loadWorkbenchQualitySummary(projectId.value, currentOntologyId.value),
  refreshGovernance: () => loadGovernanceTodos({ force: true }),
  refreshResources: handleWorkbenchBusinessRefresh,
  refreshQuestions: () => ensureWorkbenchRailTabLoaded('questions', { force: true }),
  refreshSync: () => loadWorkbenchChanges(projectId.value),
})

function triggerWorkbenchBlobDownload(blob, filename) {
  const value = blob instanceof Blob ? blob : new Blob([blob])
  const url = URL.createObjectURL(value)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function handleGenerateModelingReport() {
  if (!currentOntologyId.value) {
    message.warning(t('请先完成本体建模，再生成建模报告'))
    return
  }
  modelingReportModalOpen.value = false
  openAiConversationPanel()
  try {
    await aiRuntimeStore.triggerExecution({
      projectId: projectId.value,
      conversationId: activeConversationId.value,
      routeName: currentRouteName.value,
      routePath: currentRoutePath.value,
      module: 'project_workbench',
      source: 'project_workbench.modeling_report',
      action: 'generate_modeling_report',
      skillKey: 'ontology_modeling_report',
      actionLabel: currentModelingReport.value ? t('重新生成建模报告') : t('生成建模报告'),
      instruction: [
        t('请基于当前项目的结构化本体事实源生成建模报告。'),
        t('请读取当前对象、属性、关系、业务域、字段覆盖、质量发现、业务问题验证和变更历史。'),
        t('不要只根据聊天摘要生成报告；报告保存后，请用中文简要说明已生成的内容和用户应优先查看的风险项。'),
      ].join('\n'),
      executionContext: {
        action: 'generate_modeling_report',
        skill_key: 'ontology_modeling_report',
        ontology_id: currentOntologyId.value,
        report_scope: 'full_modeling_report',
        has_existing_report: Boolean(currentModelingReport.value),
      },
    })
    message.success(t('建模报告生成已在 AI 工作台启动'))
  } catch (error) {
    console.error('Failed to generate modeling report:', error)
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('建模报告生成启动失败'))
  }
}

async function handleQuickRepairModelingPrinciple(action = {}) {
  if (!currentOntologyId.value) {
    message.warning(t('请先完成本体建模，再让 AI 调整原则问题'))
    return
  }
  const issue = action.issue || {}
  const dimension = action.dimension || {}
  const batch = action.key === 'quick_repair_modeling_all'
  const items = action.items || []
  const scope = batch ? 'all' : action.key === 'quick_repair_modeling_dimension' ? 'dimension' : 'principle'
  const prompt = batch
    ? [t('请逐项处理建模报告中的全部 {0} 项待办。', [items.length]), ...items.map(item => item.title)].join('\n')
    : t('请优化建模报告中的「{0}」。', [issue.title || dimension.title || action.group?.title])
  modelingReportModalOpen.value = false
  openWorkbenchAiDraft({
    prompt,
    executionContext: {
      source: 'project_workbench.modeling_report',
      module: 'ontology_modeling',
      action: 'repair_modeling_report_issue',
      requested_capability: 'repair_ontology_model',
      ontology_id: currentOntologyId.value,
      report_issue: {
        scope,
        ...(batch ? { items } : {}),
        group_title: action.group?.title || dimension.title || '',
        issue_title: issue.title || '',
        explanation: issue.explanation || issue.detail || dimension.summary || action.group?.summary || '',
        suggestion: issue.suggestion || '',
      },
    },
  })
  message.success(t('已填入建模问题修复请求，确认后再发送'))
}

const bulkMappingRulesAction = 'bulk_generate_mapping_rules'

const ontologyModelingStepDrafts = {
  'ai-identify-ontology': {
    promptKey: 'identify_ontology',
    successMessage: t('已填入识别本体提示，确认后再发送'),
    executionContext: {
      module: 'ontology_modeling',
      action: 'draft_ontology_objects',
      requested_capability: 'recognize_ontology_structure',
      summary: t('从分步骤建模入口识别当前项目的对象和属性。'),
    },
  },
  'ai-domain-modeling': {
    promptKey: 'domain_modeling',
    successMessage: t('已填入业务分域提示，确认后再发送'),
    executionContext: {
      module: 'ontology_modeling',
      action: 'domain_modeling',
      requested_capability: 'domain_modeling',
      summary: t('从分步骤建模入口整理当前项目的业务域及对象归属。'),
    },
  },
  'ai-build-relations': {
    promptKey: 'build_relations',
    successMessage: t('已填入关系识别提示，确认后再发送'),
    executionContext: {
      module: 'ontology_modeling',
      action: 'relationship_modeling',
      requested_capability: 'relationship_modeling',
      summary: t('从分步骤建模入口识别当前项目全部对象之间的业务关系。'),
    },
  },
  'ai-mapping-modeling': {
    promptKey: 'generate_mapping_rules',
    successMessage: t('已填入字段映射提示，确认后再发送'),
    executionContext: {
      module: 'mapping_rule_design',
      action: bulkMappingRulesAction,
      requested_capability: bulkMappingRulesAction,
      generation_scope: 'ontology',
      summary: t('从分步骤建模入口补齐当前本体的字段映射规则。'),
    },
  },
  'ai-validate-questions': {
    promptKey: 'validate_all_business_questions',
    successMessage: t('已填入问题验证提示，确认后再发送'),
    executionContext: {
      module: 'ontology_modeling',
      action: 'validate_business_questions',
      requested_capability: 'validate_business_questions',
      validation_scope: 'all_questions',
      summary: t('从分步骤建模入口验证当前本体对全部业务问题的支撑情况。'),
    },
  },
  'ai-direct-mapping-modeling': {
    promptKey: 'direct_mapping_modeling',
    successMessage: t('已填入快速建模提示，确认后再发送'),
    executionContext: {
      module: 'ontology_modeling',
      action: 'direct_mapping',
      requested_capability: 'direct_mapping',
      summary: t('根据当前项目数据来源直接建模，1:1 直映，不做对象边界推理。'),
    },
  },
  'ai-no-data-modeling': {
    promptKey: 'no_data_modeling',
    successMessage: t('已填入无数据建模提示，确认后再发送'),
    executionContext: {
      module: 'ontology_modeling',
      action: 'domain_driven_modeling',
      requested_capability: 'domain_driven_modeling',
      summary: t('无源数据，快速建出可验证、可继续造数的本体模型。'),
    },
  },
}

function buildProjectWorkbenchAiDraftPrompt(actionType) {
  const prompts = {
    modeling_guidance: t('请结合当前项目状态，引导我完成本体建模准备。'),
    identify_ontology: t('请基于当前项目依据识别并保存候选本体结构。'),
    domain_modeling: t('请基于当前项目依据整理业务域，并保存对象的业务域归属。'),
    build_ontology: t('请基于当前项目依据生成或增量更新本体模型。'),
    // 用户口径（2026-09 短意图 + 2026-10-16 复检）：这里只放**用户可见的短意图**（≤32 字），
    // 「表即对象/列即属性、不做对象边界推理」这类建模语义由 Skill/工具侧承担，不写进预填文案。
    direct_mapping_modeling: t('请按当前项目的数据来源直接建模（快速建模）。'),
    build_relations: t('请基于当前项目依据识别并补齐全部本体对象之间的业务关系。'),
    generate_mapping_rules: t('请生成并编译当前项目全部映射规则。'),
    extract_business_questions: t('请从当前项目依据中提取并保存业务问题。'),
    validate_all_business_questions: t('请验证当前项目的全部业务问题并保存结果。'),
    extract_project_analytics_semantics: t('请为当前项目补充问数术语和问数规则。'),
    validate_selected_business_question: t('请验证选中的业务问题并保存结果。'),
    generate_question_analytics_semantics: t('请为选中的业务问题补充问数术语和问数规则。'),
    no_data_modeling: t('请为【行业/领域】的【业务场景】直接建模，重点覆盖【关注点】。'),
  }
  return prompts[actionType] || ''
}

function openWorkbenchAiDraft(payload = {}) {
  const prompt = String(payload.prompt || '').trim()
  if (!prompt) {
    message.warning(t('没有可填入 AI 工作台的提示词'))
    return
  }
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(prompt, payload.executionContext || {})
}

function openOntologyModelingStepDraft(action) {
  const draft = ontologyModelingStepDrafts[action]
  if (!draft) return false
  openWorkbenchAiDraft({
    prompt: buildProjectWorkbenchAiDraftPrompt(draft.promptKey),
    successMessage: draft.successMessage,
    executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
      source: 'project_workbench.ontology_modeling_steps',
      ...draft.executionContext,
    }),
  })
  return true
}

function validateSelectedBusinessQuestion(action = {}) {
  const questionId = action.questionId || action.asset?.question_id || action.asset?.questionId || action.asset?.id || ''
  const questionTitle = action.questionTitle || action.questionText || action.asset?.title || action.asset?.question_title || action.asset?.question_text || ''
  if (!questionId) {
    message.warning(t('请先选择一个业务问题'))
    return
  }
  if (!currentOntologyId.value) {
    message.warning(t('请先完成本体建模，再验证业务问题'))
    return
  }
  openWorkbenchAiDraft({
    prompt: buildProjectWorkbenchAiDraftPrompt('validate_selected_business_question'),
    successMessage: t('已填入业务问题验证提示，确认后再发送'),
    executionContext: {
      source: 'project_workbench.business_questions',
      module: 'ontology_modeling',
      action: 'validate_business_questions',
      requested_capability: 'validate_business_questions',
      question_id: questionId,
      question_title: questionTitle,
      validation_scope: 'selected_question',
    },
  })
}

function validateAllBusinessQuestions() {
  if (!projectId.value) {
    message.warning(t('请先进入项目'))
    return
  }
  if (!currentOntologyId.value) {
    message.warning(t('请先完成本体建模，再验证业务问题'))
    return
  }
  openWorkbenchAiDraft({
    prompt: buildProjectWorkbenchAiDraftPrompt('validate_all_business_questions'),
    successMessage: t('已填入一键验证提示，确认后再发送'),
    executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
      source: 'project_workbench.business_questions',
      module: 'ontology_modeling',
      action: 'validate_business_questions',
      requested_capability: 'validate_business_questions',
      validation_scope: 'all_questions',
      summary: t('从问答验证全局入口验证当前项目的全部业务问题。'),
    }),
  })
}

function extractBusinessQuestions() {
  if (!projectId.value) {
    message.warning(t('请先进入项目'))
    return
  }
  openWorkbenchAiDraft({
    prompt: buildProjectWorkbenchAiDraftPrompt('extract_business_questions'),
    successMessage: t('已填入业务问题提取提示，确认后再发送'),
    executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
      source: 'project_workbench.business_questions',
      module: 'business_question',
      action: 'generate_business_questions',
      requested_capability: 'generate_business_questions',
      summary: t('从问答验证全局入口提取当前项目的业务问题。'),
    }),
  })
}

function generateSelectedQuestionAnalyticsSemantics(action = {}) {
  const questionId = action.questionId || action.asset?.question_id || action.asset?.questionId || action.asset?.id || ''
  const questionTitle = action.questionTitle || action.questionText || action.asset?.title || action.asset?.question_title || action.asset?.question_text || ''
  if (!questionId) {
    message.warning(t('请先选择一个业务问题'))
    return
  }
  openWorkbenchAiDraft({
    prompt: buildProjectWorkbenchAiDraftPrompt('generate_question_analytics_semantics'),
    successMessage: t('已填入问数语义生成提示，确认后再发送'),
    executionContext: {
      source: 'project_workbench.analytics_semantics',
      module: 'analytics_semantics',
      action: 'extract_analytics_semantics',
      requested_capability: 'extract_analytics_semantics',
      question_id: questionId,
      question_title: questionTitle,
      extraction_scope: 'selected_question',
    },
  })
}

function buildQuestionNextStepAiPrompt() {
  return t('请处理选中业务问题的当前缺口。')
}

function openQuestionNextStepAiDraft(action = {}) {
  const questionId = action.questionId || action.asset?.question_id || action.asset?.questionId || action.asset?.id || ''
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(buildQuestionNextStepAiPrompt(), {
    source: 'project_workbench.business_questions.next_step',
    module: 'ontology_modeling',
    action: 'repair_business_question_gap',
    requested_capability: 'repair_business_question_gap',
    question_id: questionId,
    question_title: action.questionText || action.questionTitle || '',
    validation_status: action.supportStatus || '',
    validation_reason: action.reasonText || '',
    gap_summary: action.gapText || '',
    suggested_repair: action.suggestionText || action.text || '',
  })
  message.success(t('已打开 AI 工作台，并填好处理建议'))
}

function extractProjectAnalyticsSemantics() {
  if (!projectId.value) {
    message.warning(t('请先进入项目'))
    return
  }
  openWorkbenchAiDraft({
    prompt: buildProjectWorkbenchAiDraftPrompt('extract_project_analytics_semantics'),
    successMessage: t('已填入问数语义提取提示，确认后再发送'),
    executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
      source: 'project_workbench.analytics_semantics',
      module: 'analytics_semantics',
      action: 'extract_analytics_semantics',
      requested_capability: 'extract_analytics_semantics',
      summary: t('从问数语义全局入口提取当前项目的术语和规则。'),
    }),
  })
}

function resolveDatasourceNodeForAction(action = {}) {
  const sourceId = String(action.sourceId || action.datasourceId || '').trim()
  const candidates = [
    action.sourceNode,
    selectedTreeNode.value,
    selectedNode.value,
    selectedWorkbenchResource.value,
  ].filter(Boolean)
  const matchedNode = candidates.find((node) => {
    const nodeSourceId = String(node.datasourceId || node.rawSource?.id || node.payload?.id || node.id || '').trim()
    return (node.nodeType === 'datasource' || node.rawSource || node.payload) && (!sourceId || nodeSourceId === sourceId)
  })
  if (matchedNode) return matchedNode
  const storeSource = Array.isArray(dataAccessStore.dataSources)
    ? dataAccessStore.dataSources.find(item => String(item.id || '') === sourceId)
    : null
  return storeSource ? { nodeType: 'datasource', datasourceId: storeSource.id, rawSource: storeSource, title: storeSource.name } : null
}

function resolveWorkbenchSourceFilename(sourceNode = {}, action = {}) {
  const source = sourceNode.rawSource || sourceNode.payload || sourceNode || {}
  const config = source.config || source.rawConfig || {}
  return config.original_filename
    || config.file_name
    || source.original_filename
    || source.file_name
    || action.fileName
    || source.name
    || sourceNode.title
    || String(config.file_path || config.file || '').split(/[\\/]/).filter(Boolean).pop()
    || 'source-file'
}

async function downloadWorkbenchSourceFile(action = {}) {
  const sourceNode = resolveDatasourceNodeForAction(action)
  const sourceId = action.sourceId || action.datasourceId || sourceNode?.datasourceId || sourceNode?.rawSource?.id || sourceNode?.payload?.id
  if (!projectId.value || !sourceId) {
    message.warning(t('请先选择可下载的文件型数据来源'))
    return
  }
  try {
    const blob = await api.dataAccess.downloadSourceFile(sourceId, projectId.value)
    if (!blob) {
      message.warning(t('没有可下载的源文件'))
      return
    }
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = resolveWorkbenchSourceFilename(sourceNode || {}, action)
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  } catch (error) {
    const detail = error?.response?.data?.message || error?.response?.data?.detail || error.message || t('源文件下载失败')
    message.error(detail)
  }
}

function stopQualityRunPolling() {
  qualityRunPollGeneration += 1
  if (qualityRunPollTimer) {
    clearTimeout(qualityRunPollTimer)
    qualityRunPollTimer = null
  }
}

function scheduleQualityRunPolling() {
  stopQualityRunPolling()
  const summaryStatus = String(qualityRunStore.activeRun?.summary?.model_summary_status || '').toLowerCase()
  const summaryIsRunning = ['queued', 'running'].includes(summaryStatus)
  if (!qualityRunStore.activeRun?.runId || (!qualityRunStore.isRunning && !summaryIsRunning)) return
  const generation = qualityRunPollGeneration
  qualityRunPollTimer = setTimeout(async () => {
    if (generation !== qualityRunPollGeneration) return
    await refreshQualityRunModal({ quiet: true })
    const currentSummaryStatus = String(qualityRunStore.activeRun?.summary?.model_summary_status || '').toLowerCase()
    if (generation === qualityRunPollGeneration && (qualityRunStore.isRunning || ['queued', 'running'].includes(currentSummaryStatus))) {
      scheduleQualityRunPolling()
    }
  }, 2000)
}

async function loadQualityRunResults(runId = qualityRunStore.activeRun?.runId) {
  const run = qualityRunStore.activeRun
  if (!runId || run?.runId !== runId || !run?.datasourceId) return
  const [reportResult, findingsResult] = await Promise.allSettled([
    api.quality.getLatestReport(run.projectId || projectId.value, run.datasourceId, run.runId),
    qualityRunStore.loadFindings({
      project_id: run.projectId || projectId.value,
      datasource_id: run.datasourceId,
      quality_run_id: run.runId,
      limit: 200,
    }, { expectedRunId: runId }),
  ])
  if (qualityRunStore.activeRun?.runId !== runId) return
  const warnings = []
  if (reportResult.status === 'fulfilled') {
    const reportResponse = reportResult.value
    const candidateReport = reportResponse?.data || reportResponse || {}
    const exactReport = isExactQualityRunReport(runId, candidateReport) ? candidateReport : null
    if (exactReport) qualityRunReport.value = exactReport
    if (
      ['completed', 'partial'].includes(qualityRunStore.activeRun?.status)
      && !exactReport
    ) {
      warnings.push(t('本次运行尚未生成可回读的精确质量报告。'))
    }
  } else {
    if (!isExactQualityRunReport(runId, qualityRunReport.value)) qualityRunReport.value = {}
    warnings.push(t('质量报告读取失败，运行状态仍以服务器事实为准。'))
  }
  if (findingsResult.status === 'rejected') {
    console.warn('Failed to load quality findings:', findingsResult.reason)
    warnings.push(t('失败定位读取失败，已保留其他可用结果。'))
  }
  qualityRunWarnings.value = warnings
}

async function refreshQualityRunModal({ quiet = false } = {}) {
  const runId = qualityRunStore.activeRun?.runId
  if (!runId) return
  if (!quiet) qualityRunLoading.value = true
  qualityRunError.value = ''
  qualityRunWarnings.value = []
  try {
    const run = await qualityRunStore.loadRun(runId)
    if (['completed', 'partial', 'failed', 'cancelled'].includes(run?.status)) {
      const summaryStatus = String(run?.summary?.model_summary_status || '').toLowerCase()
      const summaryIsRunning = ['queued', 'running'].includes(summaryStatus)
      // 摘要（AI 解读）仍在生成时，主评估虽已结束但整体还没收尾：这里只继续轻量
      // 轮询跟踪摘要进度，不触发 loadWorkbenchResources/loadGovernanceTodos 这类
      // 全量重载，否则每 2 秒整页刷新一次、质量中心/工作台不断闪烁。
      if (summaryIsRunning) {
        scheduleQualityRunPolling()
        return
      }
      stopQualityRunPolling()
      await loadQualityRunResults(runId)
      if (['completed', 'partial'].includes(run.status)) {
        void loadWorkbenchResources({ force: true })
      }
      // 质量中心正在展示时，评估结束后同步刷新问题明细与待办计数
      if (qualityCenterOpen.value) {
        qualityCenterFindingsRevision.value += 1
        void loadGovernanceTodos({ force: true })
      }
    }
  } catch (error) {
    qualityRunError.value = error?.response?.data?.detail || error?.response?.data?.message || error.message || t('质量运行状态读取失败')
  } finally {
    if (!quiet) qualityRunLoading.value = false
  }
}

async function openQualityRunModal(sourceId, { start = false } = {}) {
  if (!DATA_QUALITY_ASSESSMENT_ENABLED) {
    message.warning(DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE)
    return
  }
  const numericSourceId = Number(sourceId || 0)
  if (!numericSourceId) {
    message.warning(t('缺少数据来源，无法开始质量评估'))
    return
  }
  qualityRunInitialFindingId.value = ''
  qualityRunLoading.value = true
  qualityRunError.value = ''
  qualityRunWarnings.value = []
  qualityRunReport.value = {}
  qualityRunStore.reset()
  stopQualityRunPolling()
  try {
    const source = await dataAccessStore.fetchDataSource(numericSourceId, projectId.value)
    qualityRunDatasourceName.value = source?.name || t('当前数据来源')
    // 合并后统一在数据质量中心内展示运行进度与结果，不再弹第二个弹框
    qualityCenterInitialDatasourceId.value = String(numericSourceId)
    qualityCenterOpen.value = true
    if (start) {
      // 显式点击“开始评估/立即评估/重新评估”时才发起新运行
      qualityRunIdleDatasourceId.value = 0
      await qualityRunStore.startRun({
        project_id: projectId.value,
        datasource_id: numericSourceId,
        scan_scope: 'full',
        check_keys: [],
        enable_ai_summary: true,
      })
    } else {
      // 进入中心不自动开始：有报告就停留在最近一次评估结果，没有则停在“尚未评估”待开始状态
      qualityRunIdleDatasourceId.value = numericSourceId
    }
    if (qualityRunStore.isRunning) scheduleQualityRunPolling()
    else if (qualityRunStore.activeRun) await loadQualityRunResults()
  } catch (error) {
    qualityRunError.value = error?.response?.data?.detail || error?.response?.data?.message || error.message || t('质量评估启动失败')
  } finally {
    qualityRunLoading.value = false
  }
}

async function pauseQualityRun() {
  await qualityRunStore.pauseRun()
  stopQualityRunPolling()
}

async function resumeQualityRun() {
  await qualityRunStore.resumeRun()
  scheduleQualityRunPolling()
}

async function cancelQualityRun() {
  Modal.confirm({
    title: t('取消质量评估'),
    content: t('取消后会保留已经生成的运行事实，但本次扫描不会继续。'),
    okText: t('取消评估'),
    cancelText: t('返回'),
    okButtonProps: { danger: true },
    async onOk() {
      const cancelledRun = await qualityRunStore.cancelRun()
      stopQualityRunPolling()
      if (cancelledRun) await loadQualityRunResults(cancelledRun.runId)
    },
  })
}

async function openQualityRunAiReview() {
  const run = qualityRunStore.activeRun
  if (!run) return
  try {
    qualityRunLoading.value = true
    const response = await api.quality.requestSummary(run.runId)
    const updatedRun = response?.data || response || {}
    if (updatedRun?.run_id || updatedRun?.runId) qualityRunStore.adoptRun(updatedRun)
    message.success(t('AI 解读已提交，将在本弹框中显示'))
    await refreshQualityRunModal({ quiet: true })
    scheduleQualityRunPolling()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('AI 解读提交失败'))
  } finally {
    qualityRunLoading.value = false
  }
}

// ── 质量评估弹框行动闭环：定位 / 预览 / AI 处理 / 建模范围 / 处置标记 ──

function selectQualityFindingNode(node, tableName = '', fieldName = '') {
  qualityRunModalOpen.value = false
  activeRailTab.value = 'data'
  // 定位到数据来源树：资源栏若被收起则自动展开（否则定位结果看不见）
  updateLeftPanelState('reveal-resource-pane')
  selectedTreeKey.value = node.key
  selectedTreeNode.value = node
  nextTick(() => scrollTreeNodeIntoView(node.key))
  message.info(t('已定位 {0}{1}', [tableName, fieldName ? `.${fieldName}` : '']))
}

function handleQualityFindingLocate({ datasourceId = 0, tableName = '', fieldName = '' } = {}) {
  const resolveNode = () => (
    fieldName
      ? (findSourceFieldTreeNode(tableName, fieldName, datasourceId) || findSourceTableTreeNode(tableName, datasourceId))
      : findSourceTableTreeNode(tableName, datasourceId)
  )
  const node = resolveNode()
  if (node) {
    selectQualityFindingNode(node, tableName, fieldName)
    return
  }
  void ensureWorkbenchRailTabLoaded('data').then(async () => {
    // 数据树可能仍在后台水合（首次加载进行中时 ensure 会提前返回）：
    // 给一个短重试窗口再判定“找不到”，避免刚点进去就报错
    let retryNode = resolveNode()
    for (let attempt = 0; attempt < 10 && !retryNode; attempt++) {
      await new Promise(resolve => setTimeout(resolve, 500))
      retryNode = resolveNode()
    }
    if (!retryNode) {
      message.warning(t('工作台资源树中找不到对应的表，可能尚未加载或表名已变化'))
      return
    }
    selectQualityFindingNode(retryNode, tableName, fieldName)
  })
}

async function handleQualityFindingPreview({ datasourceId = 0, tableName = '', rowIndex = -1, rowNumber = 0 } = {}) {
  let tableNode = findSourceTableTreeNode(tableName, datasourceId)
  if (!tableNode) {
    await ensureWorkbenchRailTabLoaded('data')
    tableNode = findSourceTableTreeNode(tableName, datasourceId)
  }
  if (!tableNode) {
    message.warning(t('工作台资源树中找不到对应的表，无法打开数据预览'))
    return
  }
  qualityRunModalOpen.value = false
  openTableDataPreview(tableNode)
  // openTableDataPreview 会把定位行归零（供普通表预览复用），因此必须在其后
  // 再写入目标行号，否则「定位行 115」会被重置回第 1 页，无法跳转到冲突行。
  const explicitIndex = Number(rowIndex)
  sourceDataPreviewRowIndex.value = Number.isInteger(explicitIndex) && explicitIndex >= 0
    ? explicitIndex
    : (Number(rowNumber) > 0 ? Number(rowNumber) - 1 : -1)
}

function handleQualityFindingExclude({ datasourceId = 0, tableName = '', fieldName = '' } = {}) {
  // P2：字段级建模范围——有字段时优先定位字段节点，找不到再回退表节点
  const resolveNode = () => (
    fieldName
      ? (findSourceFieldTreeNode(tableName, fieldName, datasourceId) || findSourceTableTreeNode(tableName, datasourceId))
      : findSourceTableTreeNode(tableName, datasourceId)
  )
  const openScope = (node) => openModelingScope(node)
  const node = resolveNode()
  if (node) {
    openScope(node)
    return
  }
  void ensureWorkbenchRailTabLoaded('data').then(() => {
    const retryNode = resolveNode()
    if (!retryNode) {
      message.warning(t('工作台资源树中找不到对应的表或字段，无法设置建模范围'))
      return
    }
    openScope(retryNode)
  })
}

function buildQualityFindingInstruction({ findings = [], requireDatasource = true } = {}) {
  const run = qualityRunStore.activeRun
  const targetFindings = (findings || []).filter(Boolean).slice(0, 20)
  const datasourceId = Number(run?.datasourceId || targetFindings[0]?.datasourceId || 0)
  const qualityRunId = String(run?.runId || targetFindings[0]?.qualityRunId || '').trim()
  // 治理待办里的质量发现不一定带数据来源（如 source_scan_failed：数据来源未完成远端绑定，
  // locator.datasource_id 为空）。「AI 处理」只预填草稿，不能因为没有数据来源就静默返回，
  // 否则用户点击后页面毫无反应（2026-11-13 项目 317 现场）。
  if (!targetFindings.length || (requireDatasource && !datasourceId)) return null
  const findingLines = targetFindings.map((item, index) => {
    const severityText = item.severity ? t('{0}{1}', [item.severity, item.blocking ? t('，阻断') : '']) : ''
    const conflictLines = (Array.isArray(item.conflictExamples) ? item.conflictExamples : [])
      .slice(0, 3)
      .map(example => {
        const identity = (example.identity_values || example.identityValues || []).join('、')
        const details = (Array.isArray(example.conflicts) ? example.conflicts : [])
          .map(conflict => `${conflict.field}：${(conflict.values || []).join(' | ')}`)
          .join('；')
        return t('冲突示例：{0} → {1}', [identity, details])
      })
    const parts = [
      `${index + 1}. ${item.target || '-'}${severityText ? `（${severityText}）` : ''}`,
      item.description,
      ...conflictLines,
      item.recommendation ? t('平台建议：{0}', [item.recommendation]) : '',
      item.affectedRowCount ? t('影响行数约 {0}', [item.affectedRowCount]) : '',
    ]
    return parts.filter(Boolean).join('；')
  })
  return {
    instruction: [
      t('质量评估发现以下问题，请逐条分析成因并给出可执行的处理方案：'),
      ...findingLines,
      t('处理时请遵守：能用现有工具直接执行的治理动作请在能力范围内执行；涉及源数据修改、删除数据或源端约束变更的，请明确告知我需要在哪里处理，不要虚构执行结果。处理后请说明每条问题的处理结果或后续步骤。'),
    ].join('\n'),
    datasourceId,
    qualityRunId,
    targetFindings,
  }
}

async function handleQualityFindingAiHandle({ findings = [] } = {}) {
  const payload = buildQualityFindingInstruction({ findings })
  if (!payload) return
  const { instruction, datasourceId, qualityRunId, targetFindings } = payload
  const params = {
    action_label: t('处理质量问题'),
    datasource_id: datasourceId,
    datasource_name: qualityRunDatasourceName.value,
    quality_run_id: qualityRunId,
    finding_ids: targetFindings.map(item => item.findingId),
    findings: targetFindings.map(item => ({
      finding_id: item.findingId,
      table_name: item.tableName,
      field_name: item.fieldName,
      severity: item.severity,
      blocking: Boolean(item.blocking),
      description: item.description,
      recommendation: item.recommendation,
    })),
  }
  qualityRunModalOpen.value = false
  await aiRuntimeStore.triggerExecution({
    module: 'data_quality_assessment',
    action: 'review_quality_findings',
    actionLabel: t('处理质量问题'),
    instruction,
    params,
    executionContext: {
      source: 'project_workbench.quality_finding_action',
      module: 'data_quality_assessment',
      action: 'review_quality_findings',
      action_label: t('处理质量问题'),
      project_id: projectId.value,
      ...params,
      params,
    },
    projectId: projectId.value,
    autoOpen: true,
  })
}

/**
 * 待办中心「数据质量」问题的「AI 处理」：与本体问题/范围冲突同口径——
 * 关闭待办弹框、打开 AI 面板并预填质量处理草稿，由用户确认后发送（不自动发送）。
 */
function handleQualityFindingAiDraft({ findings = [] } = {}) {
  // 治理待办的「AI 处理」只预填草稿：没有数据来源上下文（source_scan_failed 等）也要打开 AI，
  // 至少让用户看到问题内容与建议，不能再静默返回。
  const payload = buildQualityFindingInstruction({ findings, requireDatasource: false })
  if (!payload) {
    message.warning(t('该问题缺少可处理的质量发现信息，无法生成 AI 草稿'))
    return
  }
  const { instruction, datasourceId, qualityRunId, targetFindings } = payload
  const params = {
    action_label: t('处理质量问题'),
    datasource_id: datasourceId,
    datasource_name: qualityRunDatasourceName.value,
    quality_run_id: qualityRunId,
    finding_ids: targetFindings.map(item => item.findingId),
    findings: targetFindings.map(item => ({
      finding_id: item.findingId,
      table_name: item.tableName,
      field_name: item.fieldName,
      severity: item.severity,
      blocking: Boolean(item.blocking),
      description: item.description,
      recommendation: item.recommendation,
    })),
  }
  governanceTodoCenterOpen.value = false
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(instruction, {
    source: 'project_workbench.governance_todo',
    module: 'data_quality_assessment',
    action: 'review_quality_findings',
    action_label: t('处理质量问题'),
    project_id: projectId.value,
    ...params,
    params,
  })
  message.success(t('已打开 AI 工作台并填入质量处理请求，确认后可发送处理'))
}

async function handleQualityCenterAiIdentify({ datasourceId = 0, datasourceName = '', tables = [] } = {}) {
  const numericDatasourceId = Number(datasourceId || 0)
  if (!numericDatasourceId) return
  const tableList = (tables || []).filter(Boolean)
  const instruction = [
    t('请为数据来源「{0}」自动识别并确认业务键（身份键）。', [datasourceName || t('当前数据来源')]),
    tableList.length ? t('需要确认的表：{0}。', [tableList.join('、')]) : t('请为所有还没有稳定身份键的表识别业务键。'),
    t('处理方式：'),
    t('1. 用 analyze_source_relationships 分析这些表的身份候选（叶子/明细/日志表也要给出身份字段，不能因为不是关系两端就省略）；'),
    t('2. 把采纳的身份候选作为 key_candidate 调查批量交给 investigate_data_quality 做全量非空与唯一性验证；'),
    t('3. 验证通过后，把确认的业务键写入对应表的 quality_identity_keys 配置（身份键确认渠道），并说明每张表最终确认了哪个字段。'),
    t('只确认确实非空且唯一的字段；不确定的表保留待确认并说明原因，不要臆断。'),
  ].join('\n')
  await aiRuntimeStore.triggerExecution({
    module: 'data_quality_assessment',
    action: 'identify_business_keys',
    actionLabel: t('AI 自动识别身份键'),
    instruction,
    params: {
      datasource_id: numericDatasourceId,
      datasource_name: datasourceName || '',
      tables: tableList,
    },
    executionContext: {
      source: 'project_workbench.quality_center_identity',
      module: 'data_quality_assessment',
      action: 'identify_business_keys',
      action_label: t('AI 自动识别身份键'),
      project_id: projectId.value,
      datasource_id: numericDatasourceId,
      datasource_name: datasourceName || '',
      tables: tableList,
    },
    projectId: projectId.value,
    autoOpen: true,
  })
}

const QUALITY_FINDING_MARK_LABELS = {
  acknowledged: t('标记已处理'),
  ignored: t('标记忽略'),
  reopen: t('重新打开'),
}

async function handleQualityFindingMarkStatus({ findings = [], status: nextStatus = 'acknowledged' } = {}, isCurrent = () => true) {
  const pid = projectId.value
  const targets = (findings || []).filter(item => item?.findingId)
  if (!targets.length) return false
  const actionLabel = QUALITY_FINDING_MARK_LABELS[nextStatus] || t('更新状态')
  const confirmed = await new Promise(resolve => {
    Modal.confirm({
      title: t('{0} {1} 项问题？', [actionLabel, targets.length]),
      content: nextStatus === 'reopen'
        ? t('重新打开后，这些问题会回到待处理列表。')
        : t('标记后这些问题会从待处理中移除；下次重新评估如果仍然检测到，会自动重新打开。'),
      okText: actionLabel,
      cancelText: t('取消'),
      onOk: () => resolve(true),
      onCancel: () => resolve(false),
    })
  })
  if (!confirmed || !isCurrent() || projectId.value !== pid) return false
  try {
    await Promise.all(targets.map(item => (
      api.quality.updateFindingStatus(item.findingId, { status: nextStatus }, pid)
    )))
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('问题状态更新失败'))
    return false
  }
  message.success(t('已{0} {1} 项问题', [actionLabel, targets.length]))
  if (!isCurrent() || projectId.value !== pid) return true
  try {
    const run = qualityRunStore.activeRun
    if (run?.runId) {
      await qualityRunStore.loadFindings({
        project_id: run.projectId || projectId.value,
        datasource_id: run.datasourceId,
        quality_run_id: run.runId,
        limit: 200,
      }, { expectedRunId: run.runId })
    }
  } catch (error) {
    message.error(error?.message || t('质量检查加载失败'))
  }
  return true
}

function handleQualityRunRestart() {
  // 有运行事实用运行的数据来源；弹框停在“尚未评估”状态时用待开始数据来源
  const sourceId = qualityRunStore.activeRun?.datasourceId || qualityRunIdleDatasourceId.value
  if (!sourceId) {
    message.warning(t('缺少数据来源信息，无法重新评估'))
    return
  }
  void openQualityRunModal(sourceId, { start: true })
}

function handleQualityRunGotoModeling() {
  qualityRunModalOpen.value = false
  activeRailTab.value = 'objects'
  activeWorkbenchGraphView.value = 'relation'
  lastKnownWorkbenchGraphView.value = 'relation'
  message.info(t('已切回本体建模视图，可以继续建模流程'))
}

// ── 打开已有质量运行结果（报告卡“处理问题”、通知深链共用入口） ──────────

async function openQualityRunModalForRun(runId, options = {}) {
  if (!DATA_QUALITY_ASSESSMENT_ENABLED) {
    message.warning(DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE)
    return
  }
  const normalizedRunId = String(runId || '').trim()
  if (!normalizedRunId) {
    message.warning(t('缺少质量运行标识，无法打开评估结果'))
    return
  }
  qualityRunInitialFindingId.value = String(options.initialFindingId || '').trim()
  qualityRunIdleDatasourceId.value = 0
  qualityRunLoading.value = true
  qualityRunError.value = ''
  qualityRunWarnings.value = []
  qualityRunReport.value = {}
  stopQualityRunPolling()
  try {
    const response = await api.quality.getRun(normalizedRunId)
    const rawRun = response?.data || response || {}
    if (!rawRun?.run_id && !rawRun?.runId) throw new Error('quality_run_not_found')
    qualityRunStore.reset()
    qualityRunStore.adoptRun(rawRun)
    const run = qualityRunStore.activeRun
    qualityRunDatasourceName.value = options.datasourceName || t('当前数据来源')
    if (run?.datasourceId && !options.datasourceName) {
      try {
        const source = await dataAccessStore.fetchDataSource(Number(run.datasourceId), projectId.value)
        qualityRunDatasourceName.value = source?.name || t('当前数据来源')
      } catch {
        // 数据来源名称读取失败不影响结果展示
      }
    }
    // 合并后统一在数据质量中心内展示该次运行
    qualityCenterInitialDatasourceId.value = String(run?.datasourceId || options.datasourceId || '')
    qualityCenterOpen.value = true
    if (qualityRunStore.isRunning) scheduleQualityRunPolling()
    else if (run?.runId) await loadQualityRunResults(run.runId)
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('质量评估结果读取失败'))
  } finally {
    qualityRunLoading.value = false
  }
}

// ── 质量问题深链：优先打开该问题所属的质量评估运行并聚焦明细；无运行标识时退回资源树定位 ──

async function handleQualityFindingOpenDetail({ findingId = '', qualityRunId = '', datasourceId = 0, tableName = '', fieldName = '' } = {}) {
  const normalizedRunId = String(qualityRunId || '').trim()
  if (!normalizedRunId) {
    handleQualityFindingLocate({ datasourceId, tableName, fieldName })
    return
  }
  governanceTodoCenterOpen.value = false
  qualityCenterOpen.value = false
  await openQualityRunModalForRun(normalizedRunId, {
    datasourceId: Number(datasourceId || 0) || undefined,
    initialFindingId: String(findingId || '').trim(),
  })
}

// ── 质量报告历史 ───────────────────────────────────────────────────────

async function loadQualityReportHistory() {
  qualityHistoryLoading.value = true
  try {
    const response = await api.quality.listReports(projectId.value, qualityHistoryDatasourceId.value, 20)
    const data = response?.data || response || {}
    qualityHistoryItems.value = Array.isArray(data.items) ? data.items : []
  } catch (error) {
    qualityHistoryItems.value = []
    message.error(error?.response?.data?.detail || error?.message || t('质量报告历史读取失败'))
  } finally {
    qualityHistoryLoading.value = false
  }
}

async function handleQualityHistoryOpenResult(report = {}) {
  const reportData = report.report_data && typeof report.report_data === 'object' ? report.report_data : {}
  const runId = String(reportData.quality_run_id || report.quality_run_id || '').trim()
  if (!runId) {
    message.warning(t('该历史报告没有关联质量运行，无法打开处理结果'))
    return
  }
  qualityHistoryOpen.value = false
  await openQualityRunModalForRun(runId, {
    datasourceId: qualityHistoryDatasourceId.value,
    datasourceName: qualityHistoryDatasourceName.value,
  })
}

// ── 本体问题面板：定位 / AI 处理 / 忽略（可逆） ───────────────────────────

function handleOntologyIssueLocate(issue = {}) {
  if (!issue || typeof issue !== 'object') return
  // 治理待办的 locator 是后端蛇形键（ontology_object_key/table_name…），
  // 本体问题弹窗传的是驼峰键；两种来源都要能定位
  const pick = (camelKey, snakeKey = '') => {
    const camel = issue[camelKey]
    const snake = snakeKey ? issue[snakeKey] : ''
    return camel === undefined || camel === null || camel === '' ? (snake ?? '') : camel
  }
  const attributeKey = pick('attributeKey', 'attribute_key')
  const attributeName = pick('attributeName', 'attribute_name')
  const ontologyObjectName = pick('ontologyObjectName', 'ontology_object_name')
  const ontologyObjectKey = pick('ontologyObjectKey', 'ontology_object_key')
  const relationshipKey = pick('relationshipKey', 'relationship_key')
  const relationshipName = pick('relationshipName', 'relationship_name')
  const datasourceId = pick('datasourceId', 'datasource_id')
  const tableName = pick('tableName', 'table_name')
  const fieldName = pick('fieldName', 'field_name')
  if (attributeKey || attributeName) {
    const className = ontologyObjectName || ontologyObjectKey || ''
    const attributeNameValue = attributeKey || attributeName || ''
    if (className && attributeNameValue) {
      handleOpenKnowledgeOntologyTarget({
        targetType: 'attribute',
        targetKey: `${className}.${attributeNameValue}`,
        className,
        attributeName: attributeNameValue,
      })
      ontologyIssuesModalOpen.value = false
      return
    }
  }
  if (ontologyObjectKey || ontologyObjectName) {
    const className = ontologyObjectName || ontologyObjectKey || ''
    handleOpenKnowledgeOntologyTarget({
      targetType: 'object',
      targetKey: className,
      className,
    })
    ontologyIssuesModalOpen.value = false
    return
  }
  if (relationshipKey || relationshipName) {
    handleOpenKnowledgeOntologyTarget({
      targetType: 'relation',
      targetKey: relationshipKey || relationshipName || '',
    })
    ontologyIssuesModalOpen.value = false
    return
  }
  if (datasourceId && tableName) {
    handleQualityFindingLocate({
      datasourceId,
      tableName,
      fieldName: fieldName || '',
    })
    ontologyIssuesModalOpen.value = false
    return
  }
  message.info(t('该问题没有可定位的对象位置，请通过 AI 处理或标记忽略'))
}

function isMappingReadinessIssueKind(issueKind = '') {
  const kind = String(issueKind || '').trim().toLowerCase()
  if (!kind) return false
  // 与后端 _ontology_issue_group 的 mapping_rule 分组口径一致：
  // 缺可执行映射 IR / 需样例试跑 / 映射规则类型漂移 / 规则缺失 才归到映射规则阶段。
  // 「采纳原文直连」的缺口（补原文属性 + 原文 direct 映射）同属该阶段，
  // 否则 Agent 拿不到 save_ontology_field_mappings 等写工具。
  return (
    kind.includes('mapping_ir')
    || kind.includes('mapping_dry_run')
    || kind.includes('mapping_rule')
    || kind.includes('rule_missing')
    || kind.includes('text_original_direct')
  )
}

function buildOntologyIssueAiPayload(issues = []) {
  const targets = (issues || []).filter(Boolean).slice(0, 10)
  if (!targets.length) return null
  const lines = targets.map((issue, index) => {
    const parts = [
      t('{0}. {1}（{2}）', [index + 1, issue.title || t('本体质量问题'), issue.category || t('本体质量')]),
      issue.problem,
      issue.action ? t('平台建议：{0}', [issue.action]) : '',
    ]
    return parts.filter(Boolean).join('；')
  })
  // 映射规则就绪类问题（缺可执行规则/样例试跑/类型漂移等）必须走 mapping_rule_design 阶段，
  // 否则本体建模模块不绑定 generate_mapping_rule_canvas / batch_compile_mapping_rules 等
  // 写工具，Agent 只能发现工具却无法调用，最终误报「跨阶段权限阻断」。
  const mappingReadinessOnly = targets.length > 0
    && targets.every(issue => isMappingReadinessIssueKind(issue.issueKind))
  const instruction = [
    mappingReadinessOnly
      ? t('以下映射规则就绪度问题需要补齐可执行映射规则，请直接处理：')
      : t('本体工作台质量检查发现以下问题，请逐条分析并给出可执行的处理方案：'),
    ...lines,
    mappingReadinessOnly
      ? t('能确定的立即执行；确实缺少依据无法生成的，保留缺口说明，不要伪造规则。')
      : t('处理时请遵守：能用现有工具直接执行的治理动作（补充属性来源映射、修正关系两端、调整本体对象）请在能力范围内执行；需要我先确认的业务取舍请明确列出。处理后请逐条说明处理结果。'),
    ...(targets.some(issue => issue.issueKind === 'source_field_semantic_exception')
      ? [t('关于“依据不足”字段：请批量直接处置——语义明确的立即补属性与映射，确实无法判定的保留依据不足理由；不要逐字段向用户提问，也不要把这类字段重新交回给用户处理。')]
      : []),
  ].join('\n')
  const params = {
    action_label: mappingReadinessOnly ? t('处理映射规则就绪度问题') : t('处理本体问题'),
    ontology_id: currentOntologyId.value,
    issues: targets.map(item => ({
      issue_key: item.issueKey,
      issue_kind: item.issueKind,
      category: item.category,
      severity: item.tone,
      title: item.title,
      target: item.location,
      detail: item.problem,
      suggestion: item.action,
    })),
  }
  return {
    instruction,
    params,
    executionContext: {
      source: 'project_workbench.ontology_issues_modal',
      module: mappingReadinessOnly ? 'mapping_rule_design' : 'ontology_modeling',
      action: mappingReadinessOnly ? 'bulk_generate_mapping_rules' : 'review_ontology_issues',
      requested_capability: mappingReadinessOnly ? 'bulk_generate_mapping_rules' : undefined,
      action_label: mappingReadinessOnly ? t('处理映射规则就绪度问题') : t('处理本体问题'),
      project_id: projectId.value,
      ontology_id: currentOntologyId.value,
      generation_scope: mappingReadinessOnly ? 'ontology' : undefined,
      params,
    },
  }
}

async function handleOntologyIssueAiHandle(issues = []) {
  const payload = buildOntologyIssueAiPayload(issues)
  if (!payload) return
  ontologyIssuesModalOpen.value = false
  // 模块/动作以 payload.executionContext 为准：映射规则就绪类问题走 mapping_rule_design，
  // 其余本体问题走 ontology_modeling，不再无脑写死 ontology_modeling。
  await aiRuntimeStore.triggerExecution({
    module: payload.executionContext.module || 'ontology_modeling',
    action: payload.executionContext.action || 'review_ontology_issues',
    actionLabel: payload.executionContext.action_label || t('处理本体问题'),
    instruction: payload.instruction,
    params: payload.params,
    executionContext: payload.executionContext,
    projectId: projectId.value,
    autoOpen: true,
  })
}

function handleGovernanceTodoAiDraft(item = {}, locator = {}) {
  // 待办中心「AI 处理」：关闭待办弹框，打开 AI 面板并预填问题草稿，
  // 由用户确认后发送（不自动发送），保留逐条目标与平台建议
  const rawTargets = Array.isArray(item.rawTargets) && item.rawTargets.length
    ? item.rawTargets
    : (Array.isArray(item.targets) ? item.targets : [])
  const payload = buildOntologyIssueAiPayload([{
    issueKey: locator.issue_key,
    issueKind: item.issue_kind,
    category: item.category,
    tone: item.severity,
    title: item.title,
    problem: item.detail,
    action: item.suggestion,
    location: rawTargets.join('、'),
  }])
  if (!payload) return
  governanceTodoCenterOpen.value = false
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(payload.instruction, {
    ...payload.executionContext,
    source: 'project_workbench.governance_todo',
  })
  message.success(t('已打开 AI 工作台并填入待办问题，确认后可发送处理'))
}

function handleGovernanceTodosBatchAi(items = []) {
  const targets = items.filter(item => item && !item.ignored && item.actions?.includes('ai'))
  if (!targets.length) return
  const mappingOnly = targets.every(item => item.group === 'mapping_rule' || isMappingReadinessIssueKind(item.issue_kind))
  governanceTodoCenterOpen.value = false
  openAiConversationPanel()
  const issues = targets.map(item => ({
    issue_key: item.locator?.issue_key,
    issue_kind: item.issue_kind,
    title: item.title,
    detail: item.detail,
    suggestion: item.suggestion,
    locator: item.locator,
    targets: item.finding_details?.length ? item.finding_details : (item.detail_rows?.length ? item.detail_rows : item.targets || []),
  }))
  aiRuntimeStore.prefillWorkbenchInput(
    `${t('请逐项处理以下发布检查问题，保留现有建模成果；不要通过忽略问题或移除数据来绕过检查。')}\n${JSON.stringify(issues, null, 2)}`,
    { source: 'project_workbench.governance_todo', module: mappingOnly ? 'mapping_rule_design' : 'ontology_modeling',
      action: mappingOnly ? 'bulk_generate_mapping_rules' : 'review_ontology_issues',
      project_id: projectId.value, ontology_id: currentOntologyId.value, params: { issues } },
  )
  message.success(t('已填入批量问题，请在对话输入框确认后发送'))
}

async function saveOntologyIssueDisposition(issueKey, status, pid, oid) {
  if (!issueKey || !oid) {
    message.warning(t('该问题没有可持久化的标识，无法标记处置'))
    return false
  }
  try {
    await api.ontology.setWorkbenchIssueDisposition(oid, { issue_key: issueKey, status }, pid)
    message.success(status === 'ignored' ? t('问题已忽略，可随时重新打开') : t('问题已重新打开'))
    return true
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('问题处置失败'))
    return false
  }
}

async function handleOntologyIssueDisposition({ issue = {}, status = 'ignored' } = {}) {
  await handleWorkbenchTodoDisposition({ type: 'ontology_issue', issue_key: issue.issueKey }, {}, status)
}

async function handleWorkbenchTodoDisposition(locator, item, status) {
  const pid = projectId.value
  const oid = currentOntologyId.value
  const isCurrent = () => projectId.value === pid && currentOntologyId.value === oid
  await applyGovernanceTodoDisposition({
    item, locator, status, isCurrent,
    saveIssue: (issueKey, nextStatus) => saveOntologyIssueDisposition(issueKey, nextStatus, pid, oid),
    saveFindings: (ids, nextStatus) => handleQualityFindingMarkStatus({
      findings: ids.map(findingId => ({ findingId })), status: nextStatus,
    }, isCurrent),
    recheck: () => triggerPublishCheck({ dispositionScopeIsCurrent: isCurrent }),
  })
}

function openDirectMappingQuickModeling(action = {}) {
  const node = action.sourceNode || selectedTreeNode.value || selectedNode.value || {}
  const rawSource = node.rawSource || node.dataRef?.rawSource || {}
  const datasourceId = Number(action.sourceId || rawSource.id || node.datasourceId || node.payload?.id || 0)
  if (!projectId.value) {
    message.warning(t('缺少项目上下文，无法打开手动建模'))
    return
  }
  // 无数据来源上下文（例如从「一键建模」下拉、AI 空状态进入）不再阻断：
  // 弹框自带数据来源选择器，不再要求用户先去资源树点一下。
  manualWorkbenchMode.value = 'prefill'
  directMappingTarget.value = datasourceId
    ? {
        datasourceId,
        datasourceName: rawSource.name || node.title || action.sourceName || t('数据来源'),
      }
    : { datasourceId: 0, datasourceName: '' }
  directMappingModalOpen.value = true
}

function handleDirectMappingEditAttribute(target = {}) {
  // 1:1 弹框里「已经是本体属性」的字段，直接用本体建模页的真实属性弹框编辑：
  // 保存写库 + 保存后的映射桥接都由既有链路负责，1:1 弹框不复制这套实现。
  openWorkbenchAttributeEditor(
    {
      className: target.className,
      attributeName: target.attributeName,
      payload: target.payload || {},
      raw: target.payload || {},
    },
    {},
  )
}

async function handleDirectMappingCommitted() {
  // 首次直映写入可能懒创建本体（currentOntologyId 还是 0/旧值）：先走 loadWorkbenchResources
  // 用 resolveWorkbenchOntologyId 重新解析本体 id，并刷新映射定义——「生成映射规则」按钮的
  // 就绪度（generatableCount）依赖 fieldMappingDefinitions，不刷它按钮会一直禁用，直到整页刷新。
  // 手动建模工作台里「真删」对象/属性/关系后也复用这条刷新（@deleted），保证图谱/列表/待办同步更新。
  await loadWorkbenchResources({ refreshOntology: true })
  // 治理待办强制刷新（loadWorkbenchResources 里的 quality 只做了非强制刷新，可能被缓存拦住）
  await loadGovernanceTodos({ force: true })
}

// 手动建模工作台里的「字段映射」：打开手动建模工作台并直接跳到字段映射步骤，
// 把源字段接到本体属性上、由平台编译可执行规则。该工作台读的是已落库的本体（initialEntities），
// 所以对象要先「确认写入」本体，目标属性下拉才有可选项。
function handleDirectMappingOpenFieldMapping() {
  openManualModelingWorkbenchAtFieldMapping(null)
}

// 统一的「打开工作台并跳到字段映射步骤」入口：旧批量字段映射弹框的触发点全部重定向到这里。
/** 画布点「去精修台」：关掉画布，打开精修台并直接落到字段映射步骤（P1-5） */
/** 精修台点「去手动建模画布」：关掉精修台，打开画布（P0-4 让位入口） */
function handleWorkbenchOpenCanvas() {
  directMappingModalOpen.value = false
  openManualModelingCanvas()
}
/** 画布「让 AI 接着做」（P2-8）：把画布现状预填进对话框（只预填，用户确认后再发） */
// 画布可寻址（P1-4，2026-10-09）：打开时写 ?view=modeling，关闭时移除。
// 这样 F5 刷新能回到画布、链接也能直接分享给同事。
// ⚠️ 2026-10-10 十三次反馈修：这里原来**同步**读 `route.query` 快照再整份 replace，
// 同一轮里如果别处也在改 query（例如画布「去看关系图谱」要切 `view=ontology`），
// 这次 replace 会用旧快照把它覆盖回去（实测 URL 停在 `?view=chat`，图谱尺寸 0、按钮点不到）。
// 先 `await nextTick()` 让同轮的其它 query 变更落地，再基于**最新** route 增删 `modeling`。
/**
 * 用户 2026-10-14 报的 BUG：「在建模画布的右侧点某个对象，会**再次打开一个新的建模画布弹框**」。
 * 根因（真机用 MutationObserver 抓到：点对象后 DOM 里新增了一个含 `.mmc` 的 modal，带 zoom-enter 动画）：
 *   `?modeling=1` 这条深链的恢复**不是一次性的** —— 关闭画布时的 `router.replace`（异步）与
 *   `watch(() => route.query?.modeling, () => restoreCanvasFromUrl())` 会**竞态**：URL 里那一刻还是 `modeling=1`，
 *   于是又把 `manualModelingCanvasOpen` 置回 true，画布被重新挂载/弹回来（同 6536 行注释记过的那类坑）。
 * 修法：**只认首屏那一次恢复**；并且**关过一次就再也不从 URL 恢复**（用户主动关掉的东西不该自己回来）。
 */
let canvasUrlRestoreDone = false

/**
 * 诊断面包屑（2026-10-15，临时）：记录"谁把画布弹框开/关"。
 * 背景：用户报「点对象 → 又开一个建模画布弹框」，已用 MutationObserver 证明 DOM 里**新增了含 `.mmc` 的 ant-modal**，
 * 但不知道是谁把 `manualModelingCanvasOpen` 又置回 true。读 `window.__canvasOpenLog` 即可看到完整翻转序列。
 * 只写一个 window 字段，无副作用；查完可删。
 */
function markCanvasOpen(source, open) {
  try {
    const log = window.__canvasOpenLog || (window.__canvasOpenLog = [])
    log.push({ t: Math.round(performance.now()), source, open })
    if (log.length > 60) log.shift()
    window.__canvasOpenBy = `${source}:${open}`
  } catch { /* 忽略 */ }
}

watch(manualModelingCanvasOpen, async (open) => {
  markCanvasOpen('watch:open', open)
  await nextTick()
  // 关闭过 ⇒ 深链不再恢复（否则点别处的动作会顺着残留的 ?modeling=1 把画布弹回来）
  if (!open) canvasUrlRestoreDone = true
  const query = { ...route.query }
  // 注意：view / canvas 都是工作台自己的参数（模块与本体子视图），画布不能借用 —— 踩过
  if (open) query.modeling = '1'
  else if (query.modeling) delete query.modeling
  const same = JSON.stringify(query) === JSON.stringify(route.query)
  if (same) return
  router.replace({ query }).catch(() => {})
})
// 首屏按 URL 打开画布（P1-4）：刷新/分享链接回到画布（配合上面的 query 同步）。
// projectId 可能晚于 onMounted 就绪，所以带重试，而不是赌一个固定延时。
// 深链参数（P1-4）：?focus=object:<key> / class:<className> / domain:<domainKey> / table:<ds>:<t> / field:<ds>:<t>:<f>
// `canvasFocusFromGraph`：关系图谱「在建模画布里继续」带过来的聚焦目标（内存态，不写 URL）。
// 优先级：图谱带过来的 > URL 深链（用户刚点的操作优先于刷新时的旧链接）。
const canvasFocusFromGraph = ref('')
const canvasInitialFocus = computed(() => canvasFocusFromGraph.value || String(route.query?.focus || ''))
/**
 * 关系图谱「在建模画布里继续」：把当前业务域/选中对象翻译成画布的聚焦串并打开画布。
 * 图谱只知道本体的 domain_key / class_name，画布接受 `domain:<key>` / `class:<name>` 两种形式
 * （见画布 `applyInitialFocus`），这里只做翻译，不去猜画布内部的桶 key。
 */
function handleGraphOpenModelingCanvas(payload = {}) {
  const domainKey = String(payload?.domainKey || '').trim()
  const objectName = String(payload?.objectName || '').trim()
  canvasFocusFromGraph.value = domainKey ? `domain:${domainKey}` : (objectName ? `class:${objectName}` : '')
  openManualModelingCanvas()
}
/**
 * 画布「去看关系图谱」：关掉画布、切到关系图谱，并把刚写入的对象选中。
 * ⚠️ 走 `handleGraphDetail({ type: 'ontology-object', className })` —— 那是图谱自己点节点时的**同一条**路径
 * （它负责切视图、切左栏到「对象」、选中树节点，进而驱动 `selectedOntologyObjectName` 让图谱聚焦）。
 * 不要直接给 `selectedOntologyObjectName` 赋值：那是个 computed，只读。
 */
/**
 * 画布「去看关系图谱」：关掉画布，把**右栏窗口**切到「本体模型」面板并选中刚写入的对象。
 *
 * ⚠️ 2026-10-10 十三次反馈，这条动线排查了很久，结论写在这里（别再走弯路）：
 * 项目工作台跑在 `ProjectLayout` 的**右栏窗口宿主**里（`WorkbenchWindowHost` + `.shell-right-route`），
 * 右栏显示什么由 `rightActivePanel` 决定，而 `.shell-right-route` 只在
 * `panelMatchesRoute(rightActivePanel, route.name)` 为真时才 `display:flex`。
 * 从 AI 对话场景（`?view=chat`）出发时激活的是会话面板 ⇒ 路由容器 `display:none` ⇒
 * **图谱组件虽然存在但尺寸 0×0，任何按钮都点不到**（实测 w=h=0）。
 * 早先试过的两条路都不对：只改 `activeWorkbenchGraphView`（布局没变）、
 * `router.push(?view=ontology)`（会被画布关闭时的 query 同步 `cancelled`，而且工作台路由本来就映射到
 * 默认面板 `ontology.model`，`rightActivePanel` 仍取 store 里的会话面板）。
 * **正解就是这一句 `openPanel('ontology.model')`** —— 与左栏点「本体模型」同一条路。
 */
/**
 * 画布「去看关系图谱」：切到「本体模型」面板的关系视图，带上刚写入的对象。
 *
 * ⚠️ 这条动线排查了很久，**结论与踩过的坑都写在这里，别再走弯路**：
 * 项目工作台跑在 `ProjectLayout` 的右栏窗口宿主里，右栏显示什么由 `panel=` 深链参数决定
 * （`applyPanelsFromQuery`），而 `.shell-right-route` 只在
 * `panelMatchesRoute(rightActivePanel, route.name)` 为真时才 `display:flex`。
 * 从 AI 对话场景（`?view=chat`）出发时：
 *  - 只改 `activeWorkbenchGraphView` → 布局没变，图谱仍是 0×0（实测 w=h=0，按钮点不到）；
 *  - `router.push(?view=ontology)` → 会被画布关闭时的"移除 ?modeling"同步 `cancelled`
 *    （vue-router 失败态 `type===8`），而且工作台路由本来就映射到默认面板 `ontology.model`，
 *    `rightActivePanel` 仍取 store 里的会话面板 ⇒ 右栏路由容器照旧 `display:none`；
 *  - 只调 `layoutStore.openPanel()` → 面板开了，但面板重新挂载时 `restoreCanvasFromUrl()`
 *    会照着 URL 里还在的 `?modeling=1` **把画布又弹回来**（实测）。
 * **正解 = 用同一条深链做整页跳转**：`?view=ontology&tab=objects&panel=ontology.model`
 * （实测该 URL 下网格 720×852、右栏路由容器 `display:flex`、关系工具条与「放到最大」按钮 32×24 可点）。
 * 顺带好处：这条 URL 可分享、F5 也能回到关系图谱。整页跳转约 2 秒，对"去看图谱"这个动作可以接受。
 */
function handleCanvasOpenRelationGraph(payload = {}) {
  const objectName = String((payload?.objectNames || [])[0] || '').trim()
  const query = new URLSearchParams({ view: 'ontology', tab: 'objects', panel: 'ontology.model' })
  // 带上刚写入的对象名：图谱侧用 `focus` 深链聚焦（`WorkbenchOntologyGraph` 认本体对象名）
  if (objectName) query.set('focus_class', objectName)
  manualModelingCanvasOpen.value = false
  const base = `${window.location.pathname}?${query.toString()}`
  window.location.assign(base)
}

/**
 * 「把图谱放到最大」（用户 2026-10-10 十三次反馈）。
 * **复用平台已有的「占满页面」**（右栏标签栏右上角那颗按钮 → `layoutStore.toggleRightMaximized()`），
 * 不再自己藏左树/AI 面板 —— 那正是本次评审要消灭的"重复造轮子"。
 * 图谱只负责发意图，状态由 store 持有（`maximized` prop 回读）。
 */
function toggleGraphMaximized() {
  workbenchLayoutStore.toggleRightMaximized()
}

function restoreCanvasFromUrl() {
  // 只恢复一次：首屏/刷新进来自动回画布；此后任何一次 query 变动都不再触发（见上面 `canvasUrlRestoreDone` 注释）
  if (canvasUrlRestoreDone) return
  if (String(route.query?.modeling || '') !== '1') return
  // 旧深链 ?modeling=1 兼容：跳到页面级画布路由，不再恢复弹框。
  let attempts = 0
  const tryOpen = () => {
    attempts += 1
    if (projectId.value) {
      canvasUrlRestoreDone = true
      const focus = String(route.query?.focus || '')
      router.replace({
        name: 'project-modeling-canvas',
        params: { projectId: projectId.value },
        query: focus ? { focus } : {},
      })
      return
    }
    if (attempts < 120) window.setTimeout(tryOpen, 500)
  }
  tryOpen()
}
function handleCanvasAskAi(payload = {}) {
  const prompt = String(payload?.prompt || '').trim()
  if (!prompt) return
  manualModelingCanvasOpen.value = false
  aiRuntimeStore.prefillWorkbenchInput(prompt, buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
    source: 'manual-modeling-canvas',
  }))
  message.info(t('已把画布现状写进对话框（不会自动发送），确认后再点发送'))
}
function handleCanvasOpenFieldMapping(payload = {}) {
  try { window.__mmcJump = { at: 'workbench-handler', payload } } catch { /* 诊断用 */ }
  manualModelingCanvasOpen.value = false
  // 带上画布选中的字段折算出的属性目标：精修台会直接落到那条映射上（P1-5）
  openManualModelingWorkbenchAtFieldMapping(payload?.target || null)
  const count = Number(payload?.fieldCount || 0)
  if (count) message.info(t('已切到字段映射步骤；画布上选中了 {0} 个字段', [count]))
}
function openManualModelingWorkbenchAtFieldMapping(target = null) {
  manualModelingInitialFieldMappingTarget.value = target
  manualModelingInitialStep.value = 2
  // 字段映射是**专用入口**（批量字段映射）：没有步骤导航、每步立即保存
  manualWorkbenchMode.value = 'mapping'
  directMappingModalOpen.value = true
}

// 语义识别走 Harness 对话（ai-schema-recognition Skill 的语义阶段），不做独立弹框：
// 打开 AI 工作台并预填请求，由用户确认后执行。资源树动作与 1:1 弹框的
// 「去语义识别」共用这一条链路，避免第二套实现。
function startSemanticRecognitionForDatasource(sourceId) {
  try {
    const prepared = prefillAiWorkbenchForDatasourceTask(t('语义识别'), sourceId, {
      action: 'ai_semantic_recognition',
      actionLabel: t('表与字段语义识别'),
      source: 'project_workbench.datasource_inspector',
      instruction: t('请对选中数据来源的表和字段进行语义识别：读取表结构与字段定义，补充字段的中文语义描述（优先采用已有注释，缺失时结合字段名、类型与样本推断），并为表名/Sheet 名生成中文业务名。'),
      requestedCapability: 'recognize_datasource_schema',
    })
    if (prepared) message.success(t('已新建会话并填入语义识别请求，请确认发送'))
    return prepared
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('语义识别请求打开失败'))
    return null
  }
}

function handleDirectMappingSemanticRecognition(target = {}) {
  // 1:1 预填前提示「先完成语义识别」时的去办入口：先收起弹框，再打开 AI 工作台。
  const datasourceId = Number(target.datasourceId || directMappingTarget.value?.datasourceId || 0)
  directMappingModalOpen.value = false
  if (!datasourceId) {
    message.warning(t('缺少数据来源上下文，无法发起语义识别'))
    return
  }
  startSemanticRecognitionForDatasource(datasourceId)
}

async function handleDrawerAction(action = {}) {
  if (!action?.label) return
  if (action.key === 'direct_mapping_quick_modeling') {
    openDirectMappingQuickModeling(action)
    return
  }
  if (action.key === 'edit_ontology_relation') {
    const rel = action.relation || selectedNode.value?.payload || selectedNode.value
    graphCanvasRef.value?.openEditRelation?.(rel)
    return
  }
  if (action.key === 'delete_ontology_relation') {
    const rel = action.relation || selectedNode.value?.payload || selectedNode.value
    graphCanvasRef.value?.deleteRelation?.(rel)
    return
  }
  if (action.key === 'edit_ontology_object') {
    const cls = action.object || selectedNode.value?.payload || selectedNode.value
    graphCanvasRef.value?.openEditObject?.(cls)
    return
  }
  if (action.key === 'delete_ontology_object') {
    const cls = action.object || selectedNode.value?.payload || selectedNode.value
    graphCanvasRef.value?.deleteObject?.(cls)
    return
  }
  if (action.key === 'edit_ontology_attribute') {
    const attribute = {
      ...(action.attribute || selectedNode.value?.payload || {}),
      class_name: action.className || selectedNode.value?.className || '',
    }
    graphCanvasRef.value?.openEditAttribute?.(attribute)
    return
  }
  if (action.key === 'delete_ontology_attribute') {
    const attribute = {
      ...(action.attribute || selectedNode.value?.payload || {}),
      class_name: action.className || selectedNode.value?.className || '',
    }
    graphCanvasRef.value?.deleteAttribute?.(attribute)
    return
  }
  if (action.key === 'reanalyze-field-advice') {
    await ensureFieldModelingAdvice(selectedNode.value, { force: true })
    return
  }
  if (action.key === 'generate-field-advice') {
    // 用户主动点击生成；已有建议时直接复用缓存，不重复生成
    await ensureFieldModelingAdvice(selectedNode.value)
    return
  }
  if (action.key === 'adopt-field-modeling-advice') {
    await adoptFieldModelingAdvice(selectedNode.value)
    return
  }
  if (action.key === 'open-governance-todo-center') {
    modelingReportModalOpen.value = false
    openGovernanceTodoCenter()
    return
  }
  if (action.key === 'governance_todo_ai') {
    // 建模报告「需要关注的维度」的「AI 处理」与待办中心「AI 处理」同口径：
    // 按 issue_kind 选择正确的模块/动作（问数语义、映射规则、范围冲突等各有专属动作）。
    await handleGovernanceTodoAction({ item: action.todoItem || {}, action: 'ai' })
    return
  }
  if (action.key === 'open_ontology_target') {
    handleOpenKnowledgeOntologyTarget(action)
    return
  }
  if (action.key === 'edit_object_report_attribute') {
    handleEditAttributeRowAction({ objectName: action.objectName }, action.attribute || {})
    return
  }
  if (action.key === 'prepare_object_report_draft') {
    const draft = action.draft
    if (!draft || Number(draft.executionContext.project_id) !== Number(projectId.value)
      || Number(draft.executionContext.ontology_id) !== Number(currentOntologyId.value)) return
    openWorkbenchAiDraft(draft)
    return
  }
  if (action.key === 'open_modeling_report') {
    modelingReportModalOpen.value = true
    return
  }
  if (action.key === 'export_lineage_spec' || action.key === 'export_lineage_instances') {
    if (!currentOntologyId.value) {
      message.warning(t('请先完成本体建模'))
      return
    }
    try {
      const namespace = String(ontologyStore.currentModel?.namespace || 'ontology').replace(/[\\/:*?"<>|]/g, '-')
      const ontologyId = Number(currentOntologyId.value)
      if (action.key === 'export_lineage_spec') {
        const blob = await api.ontology.exportLineageSpec(Number(projectId.value), ontologyId)
        triggerWorkbenchBlobDownload(blob, `${namespace}-${ontologyId}.lineage-spec.json`)
      } else {
        const binding = await api.ontology.prepareInstanceLineageDownload(Number(projectId.value), ontologyId)
        const ticket = binding?.data?.ticket || binding?.ticket
        if (!ticket) throw new Error(t('未取得下载凭证，请重试'))
        const form = document.createElement('form')
        form.method = 'POST'
        const apiBase = import.meta.env.VITE_API_BASE_URL || '/api'
        form.action = `${apiBase}/v1/ontology/${ontologyId}/lineage/instances/file?project_id=${Number(projectId.value)}`
        const input = document.createElement('input')
        input.type = 'hidden'
        input.name = 'ticket'
        input.value = ticket
        form.append(input)
        document.body.append(form)
        try { form.submit() } finally { form.remove() }
      }
      message.success(t('映射导出已开始下载'))
    } catch (error) {
      let body = error?.response?.data
      if (body instanceof Blob) {
        try { body = JSON.parse(await body.text()) } catch { body = null }
      }
      message.error(body?.detail?.message || body?.message || body?.detail || error?.message || t('映射导出失败'))
    }
    return
  }
  if (action.key === 'generate_modeling_report') {
    await handleGenerateModelingReport()
    return
  }
  if (['quick_repair_modeling_principle', 'quick_repair_modeling_dimension', 'quick_repair_modeling_all'].includes(action.key)) {
    await handleQuickRepairModelingPrinciple(action)
    return
  }
  if (action.key === 'create-release-candidate') {
    await createReleaseCandidateFromWorkingCopy()
    return
  }
  if (action.key === 'publish_version_snapshot') {
    graphCanvasRef.value?.handlePublishVersion?.()
    return
  }
  if (action.key === 'import_to_model_library') {
    openModelLibraryImportModal()
    return
  }
  if (action.key === 'validate_business_question') {
    await validateSelectedBusinessQuestion(action)
    return
  }
  if (action.key === 'generate_question_analytics_semantics') {
    await generateSelectedQuestionAnalyticsSemantics(action)
    return
  }
  if (action.key === 'ask_ai_handle_question_next_step') {
    openQuestionNextStepAiDraft(action)
    return
  }
  if (action.source === 'field-coverage') {
    await handleCoverageDrawerAction(action)
    return
  }
  if (action.key === 'create_knowledge_asset') {
    openKnowledgeAssetCreateModal(action.assetType || resolveKnowledgeAssetTypeFromNode(selectedNode.value || selectedTreeNode.value || {}))
    return
  }
  if (action.key === 'sediment_flow_all') {
    await sedimentFlowAll(action)
    return
  }
  if (action.key === 'sediment_flow_objects') {
    await sedimentFlowObjects(action)
    return
  }
  if (action.key === 'sediment_flow_relations') {
    await sedimentFlowRelations(action)
    return
  }
  if (action.key === 'sediment_flow_states') {
    await sedimentFlowStates(action)
    return
  }
  if (action.key === 'edit_knowledge_asset') {
    openKnowledgeAssetEditModal(action.asset ? { payload: action.asset, knowledgeAssetType: action.assetType } : (selectedNode.value || selectedTreeNode.value || {}))
    return
  }
  if (action.key === 'delete_knowledge_asset') {
    confirmDeleteKnowledgeAsset(action.asset ? { payload: action.asset, knowledgeAssetType: action.assetType } : (selectedNode.value || selectedTreeNode.value || {}))
    return
  }
  if (action.key === 'mark_knowledge_asset_status') {
    await updateKnowledgeAssetStatus(action.assetType, action.asset || {}, action.statusValue)
    return
  }
  if (['model_with_knowledge_asset', 'resolve_knowledge_conflict'].includes(action.key)) {
    await startKnowledgeModelingWithAi(action)
    return
  }
  if (action.key === 'create_datasource') {
    openCreateDatasourceModal()
    return
  }
  if (action.key === 'edit_datasource') {
    const node = action.sourceNode || (selectedTreeNode.value?.nodeType === 'datasource' ? selectedTreeNode.value : selectedNode.value)
    openEditDatasourceModal(node || {})
    return
  }
  if (action.key === 'delete_datasource') {
    const node = action.sourceNode || (selectedTreeNode.value?.nodeType === 'datasource' ? selectedTreeNode.value : selectedNode.value)
    confirmDeleteDatasource(node || {})
    return
  }
  if (action.key === 'extract_knowledge') {
    const node = action.sourceNode || (selectedTreeNode.value?.nodeType === 'datasource' ? selectedTreeNode.value : selectedNode.value)
    await startKnowledgeExtractionFromDatasource({
      ...(node || {}),
      datasourceId: action.sourceId || node?.datasourceId,
    })
    return
  }
  if (action.key === 'semantic_recognition') {
    startSemanticRecognitionForDatasource(action.sourceId)
    return
  }
  if (action.key === 'download_source_file') {
    await downloadWorkbenchSourceFile(action)
    return
  }
  if (action.key === 'recognize_schema') {
    // 文件型数据来源走 AI 接入（Harness 对话）：由 Agent 识别表结构、表头行与主键，
    // 不再走 ai_assisted 启发式确定性流水线（表头/主键启发式易误判）。
    const node = action.sourceNode || (selectedTreeNode.value?.nodeType === 'datasource' ? selectedTreeNode.value : selectedNode.value)
    const sourceType = String(node?.datasourceType || node?.type || node?.rawSource?.type || '').toLowerCase()
    if (['excel', 'csv', 'json', 'parquet', 'tsv'].includes(sourceType)) {
      try {
        const prepared = prefillAiWorkbenchForDatasourceTask(t('结构识别'), action.sourceId, {
          action: 'ai_recognize_schema',
          actionLabel: t('AI识别表结构与数据'),
          source: 'project_workbench.datasource_inspector',
          instruction: t('请识别选中文件数据来源的表与字段结构：逐个 Sheet 读取前几行判断表头行与数据起始行，识别字段与主键（注意「（主键）」「工号」「编号」等中文主键标记），并写入表结构。'),
          requestedCapability: 'recognize_datasource_schema',
        })
        if (prepared) message.success(t('已新建会话并填入结构识别请求，请确认发送'))
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('结构识别请求打开失败'))
      }
      return
    }
    // 在线数据库/API 连接器：结构来自 DDL/接口定义，直接确定性读取（DDL + 受控采样），
    // 不做 AI 结构识别；Harness 仅保留为可选的语义补充通道
    const connectionTypes = ['mysql', 'polardb', 'postgresql', 'oracle', 'sqlserver', 'dm', 'http_api', 'api_source']
    if (connectionTypes.includes(sourceType)) {
      try {
        await api.dataAccess.recognizeConnectionStructure(action.sourceId, projectId.value)
        message.success(t('已在后台确定性读取表结构（DDL + 受控采样）'))
        openStructureRecognitionProgress({
          datasourceId: action.sourceId,
          datasourceName: node?.title || node?.rawSource?.name || node?.name || '',
        })
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('结构读取任务启动失败'))
      }
      return
    }
    try {
      const prepared = prefillAiWorkbenchForDatasourceTask(t('结构识别'), action.sourceId, {
        action: 'ai_recognize_schema',
        actionLabel: t('AI识别表结构与数据'),
        source: 'project_workbench.datasource_inspector',
        instruction: t('请识别选中数据来源的结构与字段语义。'),
        requestedCapability: 'recognize_datasource_schema',
      })
      if (prepared) message.success(t('已新建会话并填入结构识别请求，请确认发送'))
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('结构识别请求打开失败'))
    }
    return
  }
  if (action.key === 'open_quality_run_result') {
    await openQualityRunModalForRun(action.qualityRunId, {
      datasourceId: action.sourceId || selectedNode.value?.datasourceId || selectedTreeNode.value?.datasourceId,
      datasourceName: selectedNode.value?.title || selectedTreeNode.value?.title || '',
    })
    return
  }
  if (action.key === 'open_quality_history') {
    qualityHistoryDatasourceId.value = Number(action.sourceId || selectedNode.value?.datasourceId || selectedTreeNode.value?.datasourceId || 0) || null
    qualityHistoryDatasourceName.value = selectedNode.value?.title || selectedTreeNode.value?.title || ''
    qualityHistoryOpen.value = true
    await loadQualityReportHistory()
    return
  }
  if (action.key === 'open_quality_center') {
    closeResourceDetailPanel()
    openQualityCenter(action.sourceId || selectedNode.value?.datasourceId || selectedTreeNode.value?.datasourceId || '')
    return
  }
  if (action.key === 'assess_quality') {
    // 按钮本身就叫“立即评估”，属于显式发起；进入质量弹框的一般入口则停留在上次结果
    await openQualityRunModal(action.sourceId, { start: true })
    return
  }
  if (action.key === 'configure_source_change_policy') {
    sourceChangePolicyDatasource.value = action.sourceNode || selectedTreeNode.value || null
    sourceChangePolicyOpen.value = true
    return
  }
  if (action.key === 'scan_source_changes') {
    try {
      await dataAccessStore.scanSchemaDrift(projectId.value, action.sourceId, { force: true, trigger: 'manual' })
      await loadWorkbenchChanges(projectId.value)
      await loadWorkbenchResources()
      message.success(t('结构变更扫描完成'))
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.message || t('结构变更扫描失败'))
    }
    return
  }
  if (action.key === 'scan_source_identity') {
    try {
      const response = await api.dataAccess.fetchSourceIdentityReadiness(
        action.sourceId,
        projectId.value,
        { scan: true },
      )
      const payload = response?.data?.data ?? response?.data ?? response
      if (!payload || typeof payload !== 'object') {
        throw new Error(t('身份扫描未返回有效结果'))
      }
      setIdentityScanResult(action.sourceId, payload)
      await loadWorkbenchResources()
      const summary = payload.summary || {}
      const candidateCount = Number(summary.candidate_count || 0)
      const noIdentityCount = Number(summary.no_identity_count || 0)
      message.success(t('身份扫描完成：待确认身份 {0} 张，未找到稳定身份 {1} 张', [candidateCount, noIdentityCount]))
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.message || t('身份扫描失败'))
    }
    return
  }
  if (action.key === 'scan_data_change') {
    try {
      const body = await dataAccessStore.scanDataChange(action.sourceId, projectId.value)
      await loadWorkbenchChanges(projectId.value)
      await loadWorkbenchResources()
      message.success(body?.message || t('数据变更扫描已触发'))
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.message || t('数据变更扫描失败'))
    }
    return
  }
  if (action.key === 'start_source_cdc') {
    try {
      await dataAccessStore.createSourceCDCTask(action.sourceId, projectId.value, {})
      await loadWorkbenchResources()
      message.success(t('已按当前策略启动增量监测'))
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.message || t('增量监测启动失败'))
    }
    return
  }
  if (action.key === 'pause_source_cdc' || action.key === 'resume_source_cdc' || action.key === 'stop_source_cdc') {
    const operation = action.key.replace('_source_cdc', '')
    try {
      await dataAccessStore.operateSourceCDC(action.sourceId, projectId.value, operation)
      await loadWorkbenchResources()
      message.success(operation === 'stop' ? t('增量监测已停止') : operation === 'pause' ? t('增量监测已暂停') : t('增量监测已恢复'))
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.message || t('增量监测操作失败'))
    }
    return
  }
  if (action.key === 'merge_changes_with_ai') {
    await mergeSelectedChangesWithAi()
    return
  }
  if (action.key === 'focus_changed_graph') {
    activeRailTab.value = 'objects'
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    message.info(t('已切到对象树并高亮受影响本体对象'))
    return
  }
  if (action.key === 'open_change_graph') {
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    openGovernanceModal('changes')
    message.info(t('已聚焦变更图谱与待处理队列'))
    return
  }
  if (action.key === 'test_connection') {
    const node = resolveDatasourceNodeForAction(action)
    const source = node?.rawSource || node?.payload || node || {}
    const sourceType = String(source.type || source.datasourceType || '').trim().toLowerCase()
    const relationalTypes = ['mysql', 'polardb', 'postgresql', 'oracle', 'sqlserver', 'dm']
    if (!relationalTypes.includes(sourceType)) {
      message.info(t('当前数据来源类型不支持直接连接测试，请在编辑弹框中配置后测试'))
      return
    }
    try {
      const tested = await api.dataAccess.testExistingDatasourceConnection(action.sourceId, projectId.value)
      const data = tested?.data || tested || {}
      if (data.connected === true) {
        message.success(t('连接成功（耗时 {0}ms）', [data.elapsed_ms ?? '-']))
      } else {
        message.error(data.message || t('连接失败，请检查连接参数'))
      }
    } catch (error) {
      message.error(error?.response?.data?.detail || error?.message || t('连接测试失败'))
    }
    return
  }
  message.info(t('{0} 功能暂未接入当前资源操作流', [action.label]))
}

function openModelLibraryImportModal() {
  if (!projectId.value || !currentOntologyId.value) {
    message.warning(t('请先加载本体模型'))
    return
  }
  if (!ontologyClasses.value.length) {
    message.warning(t('当前没有本体对象可同步到模型库'))
    return
  }
  showImportToLibraryModal.value = true
}

async function handleCoverageDrawerAction(action = {}) {
  if (action.key === 'open_batch_field_mapping') {
    openManualModelingWorkbenchAtFieldMapping(null)
    return
  }
  if (action.key === 'ask_ai_fix_coverage') {
    openCoverageAiDraft(action.coverageSummary || action.payload || {})
    return
  }
  if (action.key === 'focus_coverage_gap') {
    const focused = focusCoverageSourceNode(action.payload || {})
    if (!focused) message.warning(t('未在左侧数据来源树中找到该字段'))
    return
  }
  if (action.key === 'focus_coverage_table') {
    const focused = focusCoverageSourceNode(action.payload || {})
    if (!focused) message.warning(t('未在左侧数据来源树中找到该表'))
  }
}

function openCoverageAiDraft() {
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(buildCoverageAiPrompt(), buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
    source: 'project_workbench.field_coverage',
    module: 'mapping_rule_design',
    action: 'repair_field_coverage',
    requested_capability: 'repair_field_coverage',
    coverage_scope: 'project',
    summary: t('从字段覆盖全局入口处理当前项目的全部覆盖缺口。'),
  }))
  message.success(t('已打开 AI 工作台，并填好字段覆盖处理请求'))
}

function buildCoverageAiPrompt() {
  return t('请检查并处理当前项目的字段覆盖缺口。')
}

function focusCoverageSourceNode(payload = {}) {
  const tableName = payload.table_name || payload.tableName || ''
  const fieldName = payload.field_name || payload.fieldName || ''
  const datasourceId = payload.datasource_id || payload.datasourceId || ''
  if (!tableName && !fieldName) return false
  const node = fieldName
    ? findSourceFieldTreeNode(tableName, fieldName, datasourceId)
    : findSourceTableTreeNode(tableName, datasourceId)
  if (!node) return false
  activeRailTab.value = 'data'
  activeWorkbenchGraphView.value = 'source'
  lastKnownWorkbenchGraphView.value = 'source'
  selectTreeNode(node)
  message.info(fieldName ? t('已定位来源字段：{0}.{1}', [tableName, fieldName]) : t('已定位来源表：{0}', [tableName]))
  return true
}

async function handleDrawerRowAction(section = {}, action = {}, row = {}) {
  const sectionTitle = String(section.title || '')
  // 对象详情“所属业务流程”行操作：切到流程画布并选中该流程
  if (action.key === 'open_flow') {
    const pid = projectId.value
    if (!knowledgeAssets.value.flows?.length) await refreshKnowledgeTree()
    if (projectId.value !== pid) return
    const flowNode = findKnowledgeAssetTreeNode('flow', row.flowId || row.role, row.name)
    if (flowNode) {
      openKnowledgeFlowCanvas(flowNode.payload.id)
      message.success(t('已打开业务流程「{0}」', [row.name]))
    } else {
      message.info(t('未在知识树中找到该流程，请刷新后重试'))
    }
    return
  }
  // ── 数据来源/表/字段质量问题逐条行动（与质量评估弹框同一套闭环） ──
  if (['quality-locate', 'quality-preview', 'quality-exclude', 'quality-ai', 'quality-mark'].includes(action.key)) {
    const datasourceId = row.datasourceId
      || selectedNode.value?.datasourceId
      || selectedTreeNode.value?.datasourceId
    const target = {
      datasourceId: Number(datasourceId || 0) || null,
      tableName: row.tableName || '',
      fieldName: row.fieldName || '',
    }
    if (action.key === 'quality-locate') {
      handleQualityFindingLocate(target)
      return
    }
    if (action.key === 'quality-preview') {
      await handleQualityFindingPreview(target)
      return
    }
    if (action.key === 'quality-exclude') {
      handleQualityFindingExclude(target)
      return
    }
    if (action.key === 'quality-ai') {
      await handleQualityFindingAiHandle({
        findings: [{
          findingId: row.findingId || '',
          datasourceId: target.datasourceId,
          tableName: target.tableName,
          fieldName: target.fieldName,
          target: row.target || [target.tableName, target.fieldName].filter(Boolean).join('.'),
          severity: row.status || '',
          description: row.alias || row.description || '',
          recommendation: row.description || '',
        }],
      })
      return
    }
    if (action.key === 'quality-mark') {
      if (!row.findingId) {
        message.warning(t('该问题缺少治理记录标识，请打开质量评估结果处理'))
        return
      }
      await handleQualityFindingMarkStatus({
        findings: [{ findingId: row.findingId }],
        status: action.status || 'acknowledged',
      })
      return
    }
  }
  if (row.candidateId && action.key === 'accept-identity-rebuild') {
    await confirmIdentityRebuild(Number(row.candidateId))
    return
  }
  if (row.candidateId && action.key === 'review-identity-migration') {
    identityReviewCandidate.value = Number(row.candidateId)
    identityReviewOpen.value = true
    return
  }
  if (row.rowType === 'release-candidate' && row.candidateId) {
    if (action.key === 'revoke-release-waiver') {
      if (!row.waiverDecisionId) {
        message.warning(t('缺少豁免记录标识，无法撤销'))
        return
      }
      const confirmed = await new Promise(resolve => {
        Modal.confirm({
          title: t('撤销风险豁免？'),
          content: t('撤销后该候选回到待复核状态，需要重新检查并确认后才能发布。豁免记录会保留为已撤销留痕。'),
          okText: t('撤销豁免'),
          cancelText: t('取消'),
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        })
      })
      if (!confirmed) return
      try {
        await api.ontology.revokeReleaseWaiver(projectId.value, row.waiverDecisionId, {
          reason: t('用户撤销风险豁免'),
        })
        message.success(t('豁免已撤销，候选需要重新复核'))
        await fetchWorkbenchVersionHistory().catch(() => null)
      } catch (error) {
        const detail = error?.response?.data?.detail
        const detailMessage = typeof detail === 'object' ? detail.message : detail
        message.error(detailMessage || error?.message || t('豁免撤销失败'))
      }
      return
    }
    if (action.key === 'record-release-waiver') {
      void openReleaseWaiverModal({
        candidate: findWorkbenchReleaseCandidate(row.candidateId) || row,
      })
      return
    }
    if (action.key === 'cancel-release-candidate') {
      const confirmed = await new Promise(resolve => {
        Modal.confirm({
          title: t('撤回待提交版本？'),
          content: t('撤回后 {0} 标记为已取消，本体回到草稿状态；草稿内容不受影响，需要发布时重新创建待提交版本。', [row.version]),
          okText: t('撤回版本'),
          okButtonProps: { danger: true },
          cancelText: t('取消'),
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        })
      })
      if (!confirmed) return
      try {
        await api.ontology.cancelReleaseCandidate(projectId.value, row.candidateId)
        message.success(t('待提交版本已撤回，本体回到草稿状态'))
        await fetchWorkbenchVersionHistory()
        await loadGovernanceTodos({ force: true }).catch(() => null)
      } catch (error) {
        const detail = error?.response?.data?.detail
        const detailMessage = typeof detail === 'object' ? detail.message : detail
        message.error(detailMessage || error?.message || t('版本撤回失败'))
      }
      return
    }
    try {
      const candidate = findWorkbenchReleaseCandidate(row.candidateId) || row
      if (action.key === 'refresh-release-validation') {
        const report = await refreshWorkbenchCandidateValidation(row.candidateId, candidate)
        await fetchWorkbenchVersionHistory().catch(() => null)
        if (report?.snapshot?.status === 'completed') message.success(t('发布检查已更新'))
        else {
          const error = workbenchValidationError.value
          message.error(error?.message || (typeof error === 'string' && error) || t('本次发布检查未完成'))
        }
        return
      }
      if (action.key === 'confirm-release-candidate') {
        const binding = await resolveCandidateValidationBinding(candidate)
        await api.ontology.confirmReleaseCandidate(projectId.value, row.candidateId, '', binding)
        message.success(t('已确认，可由有发布权限的成员发布'))
      } else if (action.key === 'confirm-and-publish-release-candidate') {
        if (!(await confirmWhileProjectAiActive('publish'))) return
        if (candidate.status === 'approved') {
          const binding = await resolveCandidateValidationBinding(candidate)
          await api.ontology.publishReleaseCandidate(projectId.value, row.candidateId, binding)
        } else {
          await api.ontology.confirmAndPublishReleaseCandidate(projectId.value, row.candidateId)
        }
        message.success(t('本体版本已固化，可以进入数据同步'))
      } else {
        return
      }
      await fetchWorkbenchVersionHistory()
      await ontologyStore.fetchModel(String(projectId.value), String(currentOntologyId.value))
    } catch (error) {
      const detail = error?.response?.data?.detail
      const detailMessage = typeof detail === 'object' ? detail.message : detail
      message.error(detailMessage || error?.message || t('版本治理操作失败'))
    }
    return
  }
  if (action.key === 'create-release-candidate') {
    await createReleaseCandidateFromWorkingCopy()
    return
  }
  if (action.key === 'compare-published-version' && row.versionId) {
    versionDiffCanvasOpen.value = true
    versionDiffCanvasLoading.value = true
    versionDiffCanvasData.value = {
      diff: null,
      draftGraph: ontologyModelJson.value || {},
      targetGraph: {},
      targetLabel: row.version || t('已固化版本'),
    }
    try {
      const [diff, snapshotResponse] = await Promise.all([
        compareWorkbenchVersions(row.version, row.versionId),
        api.ontology.getVersionSnapshot(projectId.value, currentOntologyId.value, row.versionId),
      ])
      if (!diff) return
      const snapshotPayload = snapshotResponse?.snapshot || snapshotResponse?.data?.snapshot || snapshotResponse?.data || snapshotResponse || {}
      versionDiffCanvasData.value = {
        diff,
        draftGraph: ontologyModelJson.value || {},
        targetGraph: snapshotPayload,
        targetLabel: row.version || t('版本 {0}', [row.versionId]),
      }
    } catch (error) {
      versionDiffCanvasOpen.value = false
      const detail = error?.response?.data?.detail
      const detailMessage = typeof detail === 'object' ? detail.message : detail
      message.error(detailMessage || error?.message || t('版本差异读取失败'))
    } finally {
      versionDiffCanvasLoading.value = false
    }
    return
  }
  if (action.key === 'restore-published-version' && row.versionId) {
    Modal.confirm({
      title: t('恢复为草稿'),
      content: t('将 {0} 的已固化版本恢复为当前可编辑草稿，不会直接修改已固化版本。', [row.version]),
      okText: t('恢复'),
      cancelText: t('取消'),
      async onOk() {
        await rollbackWorkbenchVersion(row.version, row.versionId)
        await fetchWorkbenchVersionHistory()
      },
    })
    return
  }
  if (action.key === 'fix-with-ai') {
    openAiConversationPanel()
    message.info(t('已切到 AI 工作台，请让 AI 修复此异常：{0}', [row.reason || row.source || t('样例试跑异常')]))
    return
  }
  if (sectionTitle === '属性列表') {
    if (action.key === 'create-attribute') {
      handleCreateAttributeSectionAction(section)
      return
    }
    if (action.key === 'edit-attribute') {
      handleEditAttributeRowAction(section, row)
      return
    }
    if (action.key === 'delete-attribute') {
      handleDeleteAttributeRowAction(section, row)
      return
    }
  }
  // 2026-11-07：删除一条字段映射（此前平台只有"新增/覆盖"，撤销错误映射只能覆盖成
  // ignored 或删属性，AI/用户都无法闭环）。与 write_ontology(remove_mapping_keys)
  // 和 DELETE /mapping-definitions/{id} 同一实现。
  if (action.key === 'delete-mapping') {
    handleDeleteMappingRowAction(row)
    return
  }
}
async function handleDeleteMappingRowAction(row = {}) {
  const mappingId = String(
    row.mappingId || row.rawDefinitionId || row.id || row.mapping_key || ''
  ).trim()
  const pid = projectId.value
  const oid = currentOntologyId.value
  if (!mappingId || !pid || !oid) {
    message.warning(t('这条映射缺少稳定标识，暂时无法删除'))
    return
  }
  const sourceText = String(row.sourceText || row.source || row.name || '').trim()
  const targetText = String(row.targetText || row.target || '').trim()
  Modal.confirm({
    title: t('删除这条字段映射？'),
    content: t('将删除「{0} → {1}」。只删映射事实，不动源字段与本体属性；对应可执行规则会一并失效。来源字段会回到「未处置」，如需保留处置请在字段映射里补忽略/依据不足。', [sourceText || t('来源字段'), targetText || t('本体属性')]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      try {
        const result = await api.ontology.deleteMappingDefinition(pid, oid, mappingId, {
          reason: t('用户在前端删除字段映射'),
        })
        const removed = Number(result?.removed_count ?? 1)
        message.success(t('已删除 {0} 条字段映射，并失效 {1} 个规则版本', [removed, Number(result?.retired_rule_versions || 0)]))
        await loadFieldMappingDefinitions(pid, oid)
        await loadGovernanceTodos({ force: true }).catch(() => null)
        await loadWorkbenchResources().catch(() => null)
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('删除字段映射失败'))
      }
    },
  })
}
function handleEditAttributeRowAction(section = {}, row = {}) {
  openWorkbenchAttributeEditor(row, {
    objectName: String(section.objectName || '').trim(),
    role: row?.role,
    status: row?.status,
  })
}

function handleCreateAttributeSectionAction(section = {}) {
  const objectName = String(section.objectName || '').trim()
  if (!objectName) {
    message.warning(t('缺少本体对象，无法新增属性'))
    return
  }
  openWorkbenchAttributeEditor({}, {
    create: true,
    objectName,
  })
}

/**
 * 图谱视图里的「编辑属性 / 新增属性」（用户 2026-10-11 现场反馈）：
 * 图谱侧原来打开的是没有字段映射的简陋 AttributeModal，这里统一收敛到工作台唯一入口
 * `openWorkbenchAttributeEditor`——完整弹框的基本信息页里直接含字段映射与约束生成规格，
 * 新增属性时字段映射与属性一起提交（options.create = true）。
 */
function handleGraphEditAttribute(payload = {}) {
  const objectName = String(payload?.className || '').trim()
  const attribute = payload?.attribute || {}
  if (!objectName || !attribute?.name) {
    message.warning(t('缺少本体对象或属性信息，无法编辑属性'))
    return
  }
  openWorkbenchAttributeEditor(attribute, { objectName, requestedTab: payload?.requestedTab })
}

function handleGraphCreateAttribute(payload = {}) {
  const objectName = String(payload?.className || '').trim()
  if (!objectName) {
    message.warning(t('缺少本体对象，无法新增属性'))
    return
  }
  openWorkbenchAttributeEditor({}, { create: true, objectName })
}

/**
 * 工作台内唯一的属性编辑入口（左侧对象树「编辑」与右侧对象浮框属性行「编辑」共用）：
 * 统一打开居中的属性编辑弹框（与对象/关系编辑一致），基本信息页里直接含字段映射，
 * 可同时维护基础信息、来源字段映射与约束生成规格。
 * options.create = true 时进入新建模式：英文名可编辑，字段映射与属性一起提交。
 */
/**
 * 「编辑表信息」弹框里"类型处置"的出路（2026-10-11 P1）：
 * - 不参与下游 → 复用「建模范围排除」（字段不进建模范围，也就不会同步）。
 * 弹框自己不做写操作，写操作走既有通道。
 */
function handleSourceTableExcludeFromSync(payload = {}) {
  sourceTableEditOpen.value = false
  handleQualityFindingExclude({
    datasourceId: Number(payload.datasourceId || 0),
    tableName: String(payload.tableName || ''),
    fieldName: String(payload.fieldName || ''),
  })
}

function openWorkbenchAttributeEditor(target = {}, options = {}) {
  const payload = target?.raw || target?.payload || target || {}
  // 字段映射已并入「基本信息」页，弹框只剩两页（+ 身份字段那条属性多出来的「对象身份」页）；
  // 历史调用可能仍传 'mapping'，统一落到基本信息（弹框内 normalizeAttributeModalTab 也会兜底，
  // 且「对象身份」页不存在时会自己退回基本信息）。
  attributeEditInitialTab.value = ['contract', 'identity'].includes(String(options.requestedTab || ''))
    ? String(options.requestedTab)
    : 'basic'
  const objectName = String(
    options.objectName
    || target?.className
    || payload?.class_name
    || payload?.className
    || selectedNode.value?.payload?.class_name
    || selectedNode.value?.className
    || ''
  ).trim()
  if (!objectName) {
    message.warning(t('缺少本体对象，无法编辑属性'))
    return
  }
  const isCreate = Boolean(options.create)
  if (isCreate) {
    editAttributeForm.name = ''
    editAttributeForm.alias = ''
    editAttributeForm.type = 'string'
    editAttributeForm.is_pk = false
    editAttributeForm.is_nullable = true
    editAttributeForm.description = ''
    editAttributeForm.source_table = ''
    editAttributeForm.source_field = ''
    editAttributeForm.enabled = true
    editAttributeForm.identity_rule = null
    // 新建态：身份视图只用来保证"面板不显示"时的取值安全（新建属性不可能是身份字段）
    loadAttributeIdentityForm(objectName)
    setEditAttributeContractForm({ nullable: true, required: false })
    editingWorkbenchTarget.value = {
      type: 'ontology-attribute',
      objectName,
      attributeName: '',
      title: t('新属性'),
      summary: t('新建 · 业务属性'),
      payload: {},
      create: true,
    }
    attributeEditBaseline.value = attributeEditSnapshot()
    attributeEditModalOpen.value = true
    return
  }
  // 属性稳定键优先（与对象树/详情浮框/映射定义同一口径）：payload.name 是展示名（可能驼峰），
  // 用它会拿不到映射定义，也会把映射目标写成展示名。
  const attributeName = String(
    target?.attributeName
    || resolveOntologyAttributeKey(payload && Object.keys(payload).length ? payload : (target || {}))
    || ''
  ).trim()
  if (!attributeName) {
    message.warning(t('缺少属性标识，无法编辑属性'))
    return
  }
  const isIdentity = options.role === '身份规则'
    || Boolean(payload?.is_primary_key || payload?.primary_key || payload?.is_pk)
    || Boolean(payload?.mappingPresentation?.isIdentity)
  const alias = String(target?.alias || payload?.alias || payload?.name_zh || payload?.display_name || attributeName).trim()
  editAttributeForm.name = attributeName
  editAttributeForm.alias = alias
  editAttributeForm.type = String(target?.type || payload?.type || payload?.data_type || 'string').trim() || 'string'
  editAttributeForm.is_pk = isIdentity
  editAttributeForm.is_nullable = payload?.required === true || payload?.nullable === false ? false : !isIdentity
  editAttributeForm.description = String(target?.detail || payload?.description || '').trim()
  // 2026-11-07：「不需要映射（不发布）」开关的初始值（后端 enabled=false 表示该属性不参与发布）
  editAttributeForm.enabled = payload?.enabled === undefined || payload?.enabled === null ? true : Boolean(payload.enabled)
  editAttributeForm.source_table = String(target?.sourceTable || payload?.source_table || payload?.table_name || '').trim()
  editAttributeForm.source_field = String(target?.sourceField || payload?.source_field || payload?.field_name || '').trim()
  editAttributeForm.identity_rule = payload?.source_field_refs?.identity_rule || payload?.identity_rule || payload?.identityRule || null
  // A 案第 2 步：这条属性若是身份字段，属性弹框会多出「对象身份」页 —— 装载对象级身份视图
  loadAttributeIdentityForm(objectName, editAttributeForm.identity_rule)
  setEditAttributeContractForm({
    ...payload,
    nullable: payload?.nullable ?? (payload?.required === true ? false : !isIdentity),
    required: payload?.required ?? isIdentity,
  })
  editingWorkbenchTarget.value = {
    type: 'ontology-attribute',
    objectName,
    attributeName,
    title: alias || attributeName || t('本体属性'),
    summary: t('{0} · {1}', [isIdentity ? t('身份规则') : t('业务属性'), options.status || payload?.mapping_status || t('草稿')]),
    payload,
  }
  // 脏检查基线（切换栏"切走前先落库"用；见 `attributeEditDirty`）
  attributeEditBaseline.value = attributeEditSnapshot()
  attributeEditModalOpen.value = true
}

// ── 属性弹框左侧「对象 / 属性」切换栏（用户 2026-10-13）────────────────────────
// 用户原话："能否增加多表、多属性的切换？…一个属性一个属性地编辑效率太低了"。
// 口径：弹框本身只显示 + emit（`WorkbenchAttributeEditModal` 的 nav* props），
// 数据与"切走前先落库"都在这里做 —— 一条属性改完点下一条，不用关弹框再找。
/** 可切换的对象（当前本体的对象 + 属性数）。 */
const attributeNavObjects = computed(() => (ontologyClasses.value || [])
  .map(cls => ({
    key: String(cls.class_name || cls.entity_key || ''),
    label: String(cls.name_zh || cls.display_name || cls.class_name || ''),
    count: (cls.attributes || []).length,
  }))
  .filter(item => item.key))

/** 某个对象下的属性清单（key 与 `openWorkbenchAttributeEditor` 同一口径，点了能直接装载）。 */
function attributeNavRowsOf(objectKey = '') {
  const cls = (ontologyClasses.value || [])
    .find(item => String(item.class_name || item.entity_key || '') === String(objectKey))
  if (!cls) return []
  return (cls.attributes || [])
    .map(attr => {
      const key = String(resolveOntologyAttributeKey(attr) || attr.name_en || attr.attr_key || attr.name || '')
      return {
        key,
        raw: attr,
        label: String(attr.name_zh || attr.display_name || attr.name_en || key),
        type: String(attr.data_type || attr.type || ''),
        isIdentity: Boolean(attr.is_primary_key || attr.primary_key || attr.is_pk),
        mapped: Boolean(attr.mapping_key || (attr.mapping_status && attr.mapping_status !== 'unmapped')),
      }
    })
    .filter(item => item.key)
}
const attributeNavAttributes = computed(() => attributeNavRowsOf(attributeNavActiveObjectKey.value))
const attributeNavActiveObjectKey = computed(() => String(
  editingWorkbenchTarget.value?.objectName
  || selectedNode.value?.payload?.class_name
  || selectedNode.value?.className
  || '',
).trim())
const attributeNavActiveAttributeKey = computed(() => String(editingWorkbenchTarget.value?.attributeName || '').trim())

/** 脏检查基线：每次装载表单时记一份快照（切换前用它判断"这条改过没有"）。 */
const attributeEditBaseline = ref('')
function attributeEditSnapshot() {
  return JSON.stringify({ form: editAttributeForm, contract: editAttributeContractForm })
}
/**
 * 弹框报"表单稳定了"（三态选项拉完、自动预填的类型已落地）⇒ 这时候再记基线。
 * ⚠️ 不能在打开那一刻就记：自动预填会改到表单，会被算成"用户改过" ⇒ 切换属性时白存一次（实测）。
 */
function handleAttributeEditReady() {
  nextTick(() => { attributeEditBaseline.value = attributeEditSnapshot() })
}
const attributeEditDirty = computed(() => Boolean(attributeEditBaseline.value)
  && attributeEditSnapshot() !== attributeEditBaseline.value)

/**
 * 切走之前：把当前这条落库（用户点了别的属性＝"这条改完了"）。
 * 新建态还没落库 ⇒ 先问一句；保存失败 / 用户取消 ⇒ **不切**（不静默丢改动）。
 */
async function ensureAttributeSwitchAway(payload = {}) {
  const target = editingWorkbenchTarget.value
  if (!target || target.type !== 'ontology-attribute') return true
  if (target.create) {
    return await new Promise(resolve => {
      Modal.confirm({
        title: t('这条新属性还没保存'),
        content: t('切走会丢掉它，继续切吗？'),
        okText: t('丢掉并切走'),
        okType: 'danger',
        cancelText: t('留在这里继续编辑'),
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      })
    })
  }
  if (!attributeEditDirty.value) return true
  const ok = await persistAttributeEdit(target)
  if (!ok) return false
  if (attributeEditorWritePolicy(target.payload || {}).allowFieldMapping) {
    await saveStagedAttributeFieldMappings(payload?.fieldMappingDefinitions)
  }
  // 刚存过 ⇒ 刷新基线，免得下一次切换重复保存
  attributeEditBaseline.value = attributeEditSnapshot()
  return true
}

/**
 * 属性弹框「回到对象编辑」（用户 2026-10-14：对象 → 逐个编辑属性 → 要能走回来才闭环）。
 * 与"切属性/切对象"同一套安全口径：脏了先落库，落库失败就**不走**（不静默丢改动）；
 * 走的出口是本页同一条对象编辑出口（`graphCanvasRef.openEditObject`，与树上「编辑对象」一致）。
 */
function handleAttributeOpenObjectEditor() {
  const target = editingWorkbenchTarget.value
  const objectName = String(target?.objectName || attributeNavActiveObjectKey.value || '').trim()
  if (!objectName) {
    message.warning(t('缺少本体对象，无法回到对象编辑'))
    return
  }
  void (async () => {
    if (!(await ensureAttributeSwitchAway())) return
    const cls = (ontologyClasses.value || []).find(item => ontologyClassMatches(item, objectName)) || { class_name: objectName }
    closeAttributeEditModal()
    graphCanvasRef.value?.openEditObject?.(cls)
  })()
}

/** 用"对象 + 属性 key"装载弹框（切属性/切对象共用）。 */
function openAttributeEditorForNav(objectKey = '', attributeKey = '') {
  const row = attributeNavRowsOf(objectKey).find(item => String(item.key) === String(attributeKey))
  if (!row) {
    message.warning(t('这个对象下找不到这条属性'))
    return
  }
  openWorkbenchAttributeEditor(
    { className: objectKey, attributeName: row.key, alias: row.label, payload: row.raw },
    { objectName: objectKey },
  )
}

function handleAttributeNavSelectAttribute(payload = {}) {
  const key = String(payload?.key || '')
  if (!key || key === attributeNavActiveAttributeKey.value) return
  const objectKey = attributeNavActiveObjectKey.value
  void (async () => {
    if (!(await ensureAttributeSwitchAway(payload))) return
    openAttributeEditorForNav(objectKey, key)
  })()
}

function handleAttributeNavSelectObject(payload = {}) {
  const objectKey = String(payload?.key || '')
  if (!objectKey || objectKey === attributeNavActiveObjectKey.value) return
  void (async () => {
    if (!(await ensureAttributeSwitchAway(payload))) return
    const first = attributeNavRowsOf(objectKey)[0]
    if (!first) {
      message.info(t('这个对象还没有属性，点左下角「＋ 新增属性」建一条'))
      return
    }
    openAttributeEditorForNav(objectKey, first.key)
  })()
}

function handleAttributeNavCreate() {
  const objectKey = attributeNavActiveObjectKey.value
  if (!objectKey) return
  void (async () => {
    if (!(await ensureAttributeSwitchAway({}))) return
    openWorkbenchAttributeEditor({ className: objectKey }, { objectName: objectKey, create: true })
  })()
}

function handleDeleteAttributeRowAction(section = {}, row = {}) {
  const objectName = String(section.objectName || selectedNode.value?.payload?.class_name || selectedNode.value?.className || '').trim()
  // 稳定键优先（与映射定义 target.attribute_name 同口径），后端也有 name_en/name_zh 兜底
  const attributeName = String(
    row?.raw?.attr_key
    || row?.attrKey
    || row?.attributeKey
    || row?.name
    || row?.raw?.name
    || '',
  ).trim()
  if (!objectName || !attributeName) {
    message.warning(t('缺少对象或属性信息，无法删除'))
    return
  }
  Modal.confirm({
    title: t('删除属性'),
    content: t('确定删除「{0}」吗？删除会同时清理它的字段映射与映射规则。', [row.alias || row.name || attributeName]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      // 真删除：DELETE /classes/{class}/attributes/{attr}（会清理依赖的字段映射与规则）。
      // 2026-09-18 修：此前这里调的是 updateAttribute 附带一个 deleted 标记，
      // 而 PUT 的属性更新契约里根本没有该字段（Pydantic 默认忽略未知字段），
      // 于是「删除」只是原样更新了一次属性 → 属性还在、updated_at 被顶、却提示「属性已删除」。
      const success = await deleteAttribute(objectName, attributeName)
      if (success) {
        // deleteAttribute 自己会刷新模型并提示成功，这里只补工作台/待办/映射定义的联动刷新
        await loadWorkbenchResources()
        await loadGovernanceTodos({ force: true }).catch(() => null)
        await loadFieldMappingDefinitions(projectId.value, currentOntologyId.value).catch(() => null)
      }
    },
  })
}


function collectModeledSourceKeys(classes = []) {
  const keys = new Set()
  const add = (value) => {
    if (value == null || value === '') return
    keys.add(String(value).trim().toLowerCase())
  }
  for (const cls of classes) {
    add(cls.datasource_id)
    add(cls.data_source_id)
    add(cls.source_datasource_id)
    add(cls.datasource_name)
    add(cls.source_datasource_name)
    for (const item of cls.source_datasources || []) add(typeof item === 'object' ? item.id || item.name : item)
    for (const attr of cls.attributes || []) {
      add(attr.datasource_id)
      add(attr.data_source_id)
      add(attr.source_datasource_id)
      add(attr.datasource_name)
      add(attr.source_datasource_name)
    }
  }
  return keys
}

function resolveBusinessQuestionStats(metadata = {}) {
  const total = Number(
    metadata.business_question_count
    ?? metadata.total_business_questions
    ?? metadata.question_count
    ?? metadata.total_questions
    ?? 0
  )
  const verified = Number(
    metadata.verifiable_question_count
    ?? metadata.answerable_question_count
    ?? metadata.verified_question_count
    ?? metadata.validated_question_count
    ?? 0
  )
  return {
    total: Number.isFinite(total) ? total : 0,
    verified: Number.isFinite(verified) ? Math.min(verified, Number.isFinite(total) && total > 0 ? total : verified) : 0,
  }
}





/**
 * 画布点表 → 左树定位 + 展开字段（用户 2026-11-25）。
 * 不走 selectTreeNode：它会顺手 openRightContextPanel，弹出右侧浮框。
 * 这里只做三件事：展开到该表（含自己）、选中行、滚动到可见。
 */
/**
 * 画布节点悬停工具条 → 复用左树右键菜单那几件事（用户 2026-11-25）。
 * 画布给的是表对象，树/弹框要的是树节点，所以统一先按「数据来源 + 表名」找回节点。
 */
function resolveSourceTableNodeFromCanvas(table = {}) {
  const tableName = table.tableName || table.table_name || table.name || ''
  const datasourceId = table.datasourceId || table.datasource_id || ''
  return findSourceTableTreeNode(tableName, datasourceId) || findSourceTableTreeNode(tableName, '')
}

function handleOpenSourceTableDetail(table = {}) {
  const node = resolveSourceTableNodeFromCanvas(table)
  if (!node) {
    message.warning(t('左侧资源树里找不到这张表，可能尚未加载完成'))
    return
  }
  activeRailTab.value = 'data'
  selectedTreeKey.value = node.key
  selectedTreeNode.value = node
  selectedWorkbenchResource.value = null
  inspectorTab.value = 'detail'
  resourcePanelOpen.value = true
}

function handlePreviewSourceTableData(table = {}) {
  const node = resolveSourceTableNodeFromCanvas(table)
  if (!node) return
  openTableDataPreview(node)
}

function handleQuickMapSourceTableFromCanvas(table = {}) {
  const node = resolveSourceTableNodeFromCanvas(table)
  if (!node) return
  handleQuickMapSourceTables(node)
}

function handleSourceTableRowScopeFromCanvas(table = {}) {
  const node = resolveSourceTableNodeFromCanvas(table)
  if (!node) return
  handleTableRowAction('row-scope', node)
}

function handleLocateSourceTable(resource = {}) {
  const payload = resource.payload || resource.table || resource
  const tableName = resource.tableName || payload.tableName || payload.table_name || payload.name || payload.title || ''
  const datasourceId = resource.datasourceId || payload.datasourceId || payload.datasource_id || ''
  let node = findSourceTableTreeNode(tableName, datasourceId)
  if (!node) node = findSourceTableTreeNode(tableName, '')
  if (!node) {
    message.warning(t('左侧资源树里找不到这张表，可能尚未加载完成'))
    return
  }
  activeRailTab.value = 'data'
  updateLeftPanelState('reveal-resource-pane')
  const path = findNodePathInTree(activeTreeData.value, item => item.key === node.key) || []
  const nextKeys = new Set(expandedKeysByTab.value.data || [])
  path.forEach(item => { if (item?.key) nextKeys.add(item.key) })
  nextKeys.add(node.key)
  expandedKeysByTab.value = { ...expandedKeysByTab.value, data: Array.from(nextKeys) }
  selectedTreeKey.value = node.key
  selectedTreeNode.value = node
  selectedWorkbenchResource.value = null
  resourcePanelOpen.value = false
  nextTick(() => scrollTreeNodeIntoView(node.key))
}

function handleTreeExpand(keys) {
  expandedKeysByTab.value = {
    ...expandedKeysByTab.value,
    [activeRailTab.value]: keys,
  }
}

function switchAttributeSourceFocus(delta) {
  const focus = attributeSourceFocus.value
  const fields = focus?.fields || []
  if (!fields.length) return
  const nextIndex = (Number(focus.activeIndex || 0) + delta + fields.length) % fields.length
  const result = revealSourceTreeNodesForAttribute(focus.className, focus.attributeName, focus.payload || {}, nextIndex)
  attributeSourceFocus.value = {
    ...focus,
    fields: result.fields?.length ? result.fields : fields.map((field, index) => ({ ...field, active: index === nextIndex })),
    activeIndex: result.activeIndex ?? nextIndex,
  }
}

function handleAttributeSourceFieldClick(section = {}, payload = {}) {
  const target = payload || {}
  if (!target.tableName) return
  const row = target.row || {}
  const sourceFields = Array.isArray(row.sourceFields) && row.sourceFields.length
    ? row.sourceFields
    : [{ tableName: target.tableName, fieldName: target.fieldName }]
  const activeIndex = Math.max(0, sourceFields.findIndex(field => (
    String(field.tableName || field.table_name || '').toLowerCase() === String(target.tableName || '').toLowerCase()
    && (!target.fieldName || String(field.fieldName || field.field_name || '').toLowerCase() === String(target.fieldName || '').toLowerCase())
  )))
  attributeSourceFocus.value = {
    className: section.objectName || selectedNode.value?.payload?.class_name || selectedNode.value?.className || '',
    attributeName: row.name || row.attr_key || '',
    payload: row.raw || row,
    fields: sourceFields.map((field, index) => ({
      ...field,
      tableName: field.tableName || field.table_name || target.tableName,
      fieldName: field.fieldName || field.field_name || '',
      active: index === activeIndex,
    })),
    activeIndex,
  }
  handleGraphDetail({
    type: target.fieldName ? 'source-field' : 'source-table',
    tableName: target.tableName,
    fieldName: target.fieldName || '',
    title: target.fieldName || target.tableName,
    payload: {
      tableName: target.tableName,
      fieldName: target.fieldName || '',
    },
    defaultDrawerTab: 'detail',
  })
}

function switchRailTab(key) {
  if (key === 'sync') {
    openDataSyncPluginPage()
    return
  }
  updateLeftPanelState('reveal-resource-pane')
  if (key === 'questions') {
    openQuestionWorkbenchRail()
    return
  }
  activeRailTab.value = key
  showTransientKnowledgeGraphTab.value = false
  selectedWorkbenchResource.value = null
  structureFocus.value = null
  const nextGraphView = resolveGraphViewForRailTab(key)
  if (nextGraphView) {
    activeWorkbenchGraphView.value = nextGraphView
    lastKnownWorkbenchGraphView.value = nextGraphView
  }
  if (key !== 'data') attributeSourceFocus.value = null
  if (key !== 'knowledge') selectedKnowledgeReferenceClassNames.value = []
  if (key !== 'objects') {
    selectedOntologyRelationKey.value = ''
    selectedOntologyRelationGroupKey.value = ''
  }
  const isOntologyRootView = key === 'objects'
  // 知识资产 TAB 的首个分组是「知识资产分类」，分类详情无实际内容，不再自动弹出右侧浮框
  if (key === 'analyticsSemantics' || isOntologyRootView || key === 'knowledge') resourcePanelOpen.value = false
  const first = treeGroups[key]?.[0]
  if (first) {
    selectedTreeKey.value = first.key
    selectedTreeNode.value = first
    if (key !== 'analyticsSemantics' && !isOntologyRootView && key !== 'knowledge') openRightContextPanel(first.defaultDrawerTab)
  }
  void ensureWorkbenchRailTabLoaded(key)
}

async function requestModelingNextStepAdvice(payload = {}) {
  if (!projectId.value) {
    message.warning(t('请先选择项目'))
    return
  }
  openAiConversationPanel()
  const context = modelingPlanContext.value || {}
  const activeStage = payload.activeStage || {}
  await aiRuntimeStore.triggerExecution({
    module: 'ontology_modeling',
    action: 'modeling_next_step_advice',
    actionLabel: t('AI 建议下一步'),
    instruction: [
      t('请结合当前项目真实状态，给出本体建模下一步建议。'),
      t('要求：先说明当前最需要关注的 1-3 件事，再给出建议执行的下一步动作；不要生成泛泛模板，不要直接落库或修改模型。'),
      activeStage.title ? t('当前用户关注的工作台上下文：{0} {1}。', [activeStage.index || '', activeStage.title]) : '',
    ].filter(Boolean).join('\n'),
    params: {
      action_label: t('AI 建议下一步'),
      requested_capability: 'modeling_next_step_advice',
      active_stage: activeStage,
      modeling_plan_signals: payload.signals || {},
      modeling_plan_overview: payload.overview || [],
      modeling_plan_context: context,
    },
    executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
      source: 'project_workbench.modeling_plan.next_step_advice',
      module: 'ontology_modeling',
      action: 'modeling_next_step_advice',
      project_id: Number(projectId.value),
      active_stage: activeStage,
      modeling_plan_signals: payload.signals || {},
      modeling_plan_overview: payload.overview || [],
      summary: t('基于当前项目整体建模状态生成下一步建议。'),
    }),
    projectId: projectId.value,
    autoOpen: true,
  })
}

function handleWorkbenchModelingAction(action, payload = {}) {
  if (action === 'modeling-guidance') {
    openWorkbenchAiDraft({
      prompt: buildProjectWorkbenchAiDraftPrompt('modeling_guidance'),
      successMessage: t('已填入建模引导提示，确认后再发送'),
      executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
        source: 'project_workbench.modeling_guidance',
        module: 'ontology_modeling',
        action: 'modeling_preparation_guidance',
        requested_capability: 'modeling_preparation_guidance',
        summary: t('基于当前项目整体状态提供建模准备引导。'),
      }),
    })
    return
  }
  if (action === 'next-step') {
    requestModelingNextStepAdvice(payload)
    return
  }
  if (action === 'open-workbench-tab') {
    const tab = String(payload?.tab || '').trim()
    if (tab) switchRailTab(tab)
    return
  }
  const graph = graphCanvasRef.value
  const handlers = {
    // 一键建模收敛到 AI 对话框预填充，与「一键建模」按钮一致
    'one-click': () => handleTreeAction('ai-build-ontology'),
    recognize: () => graph?.handleAIRecognizeEntities?.(),
    domain: () => graph?.handleDomainModeling?.(),
    relationship: () => graph?.handleRelationshipModeling?.(),
    // AI 空状态的手动建模：直接开确定性工作台（底稿=当前本体），不填提示词。
    'direct-mapping-modeling': () => openDirectMappingQuickModeling({}),
    // AI 空状态的手动建模画布：散点框选 + 拖进对象桶（用户 2026-09-29）
    'manual-modeling-canvas': () => openManualModelingCanvas(),
    validate: () => graph?.handleValidateQuestions?.(),
  }
  const handler = handlers[action]
  if (!handler) return
  handler()
}

function resolveWorkbenchQuestionSupportStats(summary = {}) {
  const support = summary?.question_support || summary?.questionSupport || {}
  const total = Number(
    support.total_question_count
    ?? support.totalQuestionCount
    ?? summary.total_question_count
    ?? summary.totalQuestionCount
    ?? 0
  )
  const answerable = Number(
    support.answerable_count
    ?? support.answerableQuestionCount
    ?? support.answerable_question_count
    ?? summary.answerable_count
    ?? 0
  )
  const explicitRate = Number(
    support.answerable_rate
    ?? support.answerableRate
    ?? summary.answerable_rate
  )
  const safeTotal = Number.isFinite(total) && total > 0 ? total : 0
  const safeAnswerable = Number.isFinite(answerable)
    ? Math.min(answerable, safeTotal || answerable)
    : 0
  const rate = Number.isFinite(explicitRate)
    ? Math.round(explicitRate)
    : safeTotal > 0
      ? Math.round((safeAnswerable / safeTotal) * 100)
      : 0
  return {
    total: safeTotal,
    answerable: safeAnswerable,
    rate,
  }
}

function clearWorkbenchGraphSelection() {
  selectedWorkbenchResource.value = null
  selectedTreeKey.value = ''
  selectedTreeNode.value = null
  structureFocus.value = null
  attributeSourceFocus.value = null
  selectedOntologyRelationKey.value = ''
  selectedOntologyRelationGroupKey.value = ''
}

function handleWorkbenchPrimaryAction(action = {}) {
  const eventName = String(action.eventName || '')
  const eventValue = action.eventValue
  if (eventName === 'mapping-rule-action') {
    if (eventValue === 'generate-and-compile-all') {
      // 生成并编译全部规则已确定性化（无 LLM）：直接调用 batch_compile 接口，
      // 弹加载/进度提示直到完成，不再经 Harness，也不再先打开映射率明细弹框。
      runDeterministicBatchCompile({ generationScope: 'ontology' })
    }
    return
  }
  if (eventName === 'tree-action') {
    handleTreeAction(eventValue)
    return
  }
  if (eventName === 'question-action') {
    handleQuestionAction(eventValue)
    return
  }
  if (eventName === 'analytics-semantic-action') {
    handleAnalyticsSemanticAction(eventValue)
    return
  }
  if (eventName === 'knowledge-action') {
    handleKnowledgeAction(eventValue)
    return
  }
  if (eventName === 'upload-file-datasource') openFileDatasourceUploadModal()
  if (eventName === 'configure-project-change-policy') {
    sourceChangePolicyDatasource.value = null
    sourceChangePolicyOpen.value = true
  }
  if (eventName === 'ontology-tree-row-action') handleOntologyTreeRowAction(eventValue)
}

function handleExternalOntologySync() {
  const ontologyId = Number(currentOntologyId.value || 0)
  if (!ontologyId) {
    message.warning(t('请先完成本体建模，再检查问数更新'))
    return
  }
  router.push({
    name: 'project-remote-plugin',
    params: {
      projectId: projectId.value,
      pluginKey: 'project-data-sync',
    },
    query: {
      projectId: projectId.value,
      ontologyId,
      sync_tab: 'onn',
      sync_capability: 'jsonrule_sync',
      externalSync: '1',
    },
  })
}


const BATCH_DELETE_TAB_LABELS = {
  objects: t('本体对象'),
  data: t('数据来源'),
  knowledge: t('知识资产'),
  questions: t('业务问题'),
  analyticsSemantics: t('问数语义'),
}

/** 批量删除数据来源：与单个删除同一套影响面提示（+ 可勾选保留上传原件）。 */
async function confirmBatchDeleteDatasources(list, pid) {
  const ids = list.map(k => Number(k)).filter(Boolean)
  if (!ids.length) return
  let impact = null
  try {
    const response = await api.dataAccess.getDeletionImpact(pid, ids)
    impact = response?.data || response || null
  } catch (e) {
    console.warn('Failed to load datasource deletion impact:', e)
  }
  const fileCount = Number(impact?.counts?.uploaded_files || 0)
  confirmDatasourceDelete({
    subject: t('选中的 {0} 个数据来源', [ids.length]),
    impacts: [...buildDatasourceDeletionImpactLines(impact)],
    purgeFilesOption: fileCount
      ? { count: fileCount, sizeText: formatImpactBytes(impact?.total_file_size), defaultChecked: true }
      : null,
    async onOk({ purgeFiles }) {
      try {
        await api.dataAccess.batchDeleteSources(pid, ids, purgeFiles)
        message.success(
          purgeFiles === false
            ? t('批量删除完成（上传原件已保留在资料库）')
            : t('批量删除完成'),
        )
        await handleManualWorkbenchRefresh()
      } catch (e) {
        message.error(e?.response?.data?.message || e?.message || t('批量删除失败'))
        throw e
      }
    },
  })
}

async function handleBatchDelete({ tab, keys }) {
  const list = (keys || []).map(String).filter(Boolean)
  if (!list.length) return
  const pid = Number(projectId.value || 0)
  if (!pid) return
  if (tab === 'data') {
    await confirmBatchDeleteDatasources(list, pid)
    return
  }
  const label = BATCH_DELETE_TAB_LABELS[tab] || t('资源')
  Modal.confirm({
    title: t('批量删除'),
    content: t('确认删除选中的 {0} 个{1}吗？删除后不可恢复。', [list.length, label]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      try {
        if (tab === 'objects') {
          const ontologyId = Number(currentOntologyId.value || 0)
          if (!ontologyId) {
            message.warning(t('请先生成本体模型'))
            return
          }
          await api.ontology.batchDeleteOntology(pid, ontologyId, { entity_keys: list })
        } else if (tab === 'knowledge') {
          // 知识资产树的 key 形如 knowledge-objects-123；按类型解析后再删，
          // 并如实反馈删除条数（此前 Number(key)=NaN 被过滤成空列表，
          // 接口收空数组仍回成功，用户看到「删除完成但刷新还在」）。
          const result = await deleteKnowledgeAssets(api, pid, list)
          if (!result.deleted) {
            message.warning(t('没有删除任何知识资产：请勾选具体的对象 / 关系 / 术语 / 规则 / 业务流程'))
            return
          }
          message.success(
            result.failed
              ? t('已删除 {0} 条知识资产，{1} 条删除失败', [result.deleted, result.failed])
              : t('已删除 {0} 条知识资产', [result.deleted]),
          )
          await handleManualWorkbenchRefresh()
          return
        } else if (tab === 'questions') {
          await api.businessQuestion.batchDelete(pid, list)
        } else if (tab === 'analyticsSemantics') {
          await api.analyticsSemantics.batchDelete(pid, list.map(k => Number(k)).filter(Boolean))
        }
        message.success(t('批量删除完成'))
        await handleManualWorkbenchRefresh()
      } catch (e) {
        message.error(e?.response?.data?.message || e?.message || t('批量删除失败'))
      }
    },
  })
}

async function handleBatchDeleteAll({ tab, kind }) {
  if (tab !== 'objects') return
  const pid = Number(projectId.value || 0)
  const ontologyId = Number(currentOntologyId.value || 0)
  if (!pid || !ontologyId) {
    message.warning(t('请先生成本体模型'))
    return
  }
  const isRelationships = kind === 'relationships'
  const isDomains = kind === 'domains'
  const isMappingRules = kind === 'mapping_rules'
  const label = isRelationships ? t('关系') : isDomains ? t('业务域') : isMappingRules ? t('映射规则') : t('属性')
  const count = isMappingRules
    ? -1  // 映射规则数量未知，直接确认
    : isRelationships
      ? ontologyRelationships.value.length
      : isDomains
        ? ontologyDomains.value.length
        : ontologyAttributes.value.length
  if (!isMappingRules && !count) {
    message.info(t('当前没有{0}', [label]))
    return
  }
  Modal.confirm({
    title: t('删除全部{0}', [label]),
    content: isMappingRules
      ? t('确认删除当前本体的全部映射规则吗？删除后不可恢复。')
      : t('确认删除当前本体的全部 {0} 个{1}吗？删除后不可恢复。', [count, label]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      try {
        if (isRelationships) {
          const keys = ontologyRelationships.value
            .map(r => String(r.relationship_key || r.relation_key || '').trim())
            .filter(Boolean)
          await api.ontology.batchDeleteOntology(pid, ontologyId, { relationship_keys: keys })
        } else if (isDomains) {
          const keys = ontologyDomains.value
            .map(d => String(d.domain_key || d.id || '').trim())
            .filter(Boolean)
          await api.ontology.batchDeleteOntology(pid, ontologyId, { domain_keys: keys })
        } else if (isMappingRules) {
          await api.ontology.deleteAllMappingRules(pid, ontologyId)
        } else {
          const refs = []
          for (const cls of ontologyClasses.value) {
            const entityKey = String(cls.entity_key || cls.name || cls.class_name || '').trim()
            for (const attr of (cls.attributes || [])) {
              const attrKey = String(attr.attr_key || attr.name || '').trim()
              if (entityKey && attrKey) refs.push({ entity_key: entityKey, attr_key: attrKey })
            }
          }
          await api.ontology.batchDeleteOntology(pid, ontologyId, { attribute_refs: refs })
        }
        message.success(t('已删除全部{0}', [label]))
        await handleManualWorkbenchRefresh()
      } catch (e) {
        message.error(e?.response?.data?.message || e?.message || t('删除失败'))
      }
    },
  })
}

const batchValidatingRelations = ref(false)

async function handleBatchValidateRelationshipConnections(requestedKeys, recheck = false) {
  if (batchValidatingRelations.value || !governancePermissions.value.canEdit) return
  const pid = Number(projectId.value || 0)
  const ontologyId = Number(currentOntologyId.value || 0)
  if (!pid || !ontologyId) {
    message.warning(t('请先生成本体模型'))
    return
  }
  const keys = Array.isArray(requestedKeys) && requestedKeys.length ? [...new Set(requestedKeys)] : relationshipValidationKeys(ontologyRelationships.value)
  if (!keys.length) {
    message.info(t('当前没有需要校验实例的关系'))
    return
  }

  const isCurrent = () => isWorkbenchProjectCurrent(pid) && currentOntologyId.value === ontologyId
  const progressKey = `batch-check-relations-${pid}-${Date.now()}`
  const counts = { verified: 0, dataCondition: 0, pending: 0, failed: 0, requestError: 0, zeroSamples: 0 }
  const showProgress = completed => message.loading({
    content: t('正在校验关系实例 {0}/{1}', [completed, keys.length]), key: progressKey, duration: 0,
  })
  batchValidatingRelations.value = true
  showProgress(0)
  try {
    // 单条校验会同时写入关系证据，必要时也会更新共享端点的身份策略。
    for (const [index, key] of keys.entries()) {
      if (!isCurrent()) return
      try {
        const job = await pollRelationshipValidation({ api: api.ontology, projectId: pid, ontologyId, relationshipKey: key, action: 'start', isCurrent })
        if (!isCurrent()) return
        if (job?.status === 'failed') counts.failed += 1
        else if (!job || job.status === 'stale') counts.pending += 1
        else {
          const result = job.result || {}
          counts[relationshipDiagnosticOutcome(result)] += 1
          if (relationshipSampleMatchedCount(result) === 0) counts.zeroSamples += 1
        }
      } catch {
        counts.requestError += 1
      }
      if (isCurrent()) showProgress(index + 1)
    }
  } finally {
    message.destroy(progressKey)
    batchValidatingRelations.value = false
  }
  if (!isCurrent()) return
  message.info(t('关系实例校验完成：已验证 {0} 条，数据条件未验证 {1} 条，待验证 {2} 条，校验异常 {3} 条，请求失败 {4} 条；样本试连零命中 {5} 条', [
    counts.verified, counts.dataCondition, counts.pending, counts.failed, counts.requestError, counts.zeroSamples,
  ]), 7)
  if (recheck) await triggerPublishCheck({ dispositionScopeIsCurrent: isCurrent })
  if (!isCurrent()) return
  // 模型回读不占用进度提示，刷新后的证据供图谱诊断使用。
  void refreshWorkbenchOntology(pid, ontologyId).catch(() => null)
}

async function handleDeleteOntologyModel() {
  const pid = Number(projectId.value || 0)
  const ontologyId = Number(currentOntologyId.value || 0)
  if (!pid || !ontologyId) {
    message.warning(t('请先生成本体模型'))
    return
  }
  // 2026-10-09：删除前先把「级联会带走什么 / 显式清什么 / 什么保留」摆出来
  // （原本文案只说「对象、属性、域、关系、映射」，发布检查与治理问题的去向没交代）。
  let impact = null
  try {
    const response = await api.ontology.getDeletionImpact(pid, ontologyId)
    impact = response?.data || response || null
  } catch (e) {
    // 影响面拿不到不阻塞删除（后端仍会执行清理），但要在控制台留痕。
    console.warn('Failed to load ontology deletion impact:', e)
  }
  confirmOntologyDelete({
    kind: 'model',
    title: t('一键删除本体模型'),
    subject: t('当前本体模型'),
    okText: t('删除本体'),
    extraImpacts: impact ? buildOntologyDeletionImpactLines(impact) : [],
    async onOk() {
      try {
        // 用 ontologyStore.deleteModel，它会清空 currentModel、从列表移除，
        // 这样后续刷新不会用已删除的 id 去查 model 报 404。
        await ontologyStore.deleteModel(String(pid), String(ontologyId))
        message.success(t('本体模型已删除'))
        await handleManualWorkbenchRefresh()
      } catch (e) {
        message.error(e?.response?.data?.message || e?.message || t('删除本体模型失败'))
        throw e
      }
    },
  })
}

function handleTreeAction(action) {
  if (action === 'manual-modeling') {
    // 2026-10-13（A 案）：手动建模的**主入口就是画布** —— 对象/属性/关系/业务域的手动编辑、拖拽落库、
    // 建模路线都在那里；工作台已收窄成两条专用入口（按数据来源铺本体 / 批量字段映射），不再是"手动建模"首页。
    if (!projectId.value) {
      message.warning(t('缺少项目上下文，无法打开手动建模'))
      return
    }
    openManualModelingCanvas()
    return
  }
  if (action === 'direct-mapping-quick-modeling') {
    // 数据来源「…」菜单的手动建模入口：已经把该数据来源带进工作台，点「从数据来源预填」即可用。
    openDirectMappingQuickModeling({})
    return
  }
  if (openOntologyModelingStepDraft(action)) return
  if (action === 'ai-build-ontology') {
    openWorkbenchAiDraft({
      prompt: buildProjectWorkbenchAiDraftPrompt('build_ontology'),
      successMessage: t('已填入 AI 建模提示，确认后再发送'),
      executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
        source: 'project_workbench.resource_tree',
        module: 'ontology_modeling',
        action: 'model_ontology',
        requested_capability: 'one_click_modeling',
        summary: t('从本体建模全局入口生成或更新当前项目的本体模型。'),
      }),
    })
    return
  }
  if (action === 'create') {
    if (activeRailTab.value === 'data') {
      openCreateDatasourceModal()
      return
    }
    if (activeRailTab.value === 'knowledge') {
      handleKnowledgeAction('create-extraction')
      return
    }
    if (activeRailTab.value === 'objects') {
      graphCanvasRef.value?.openCreateObject?.()
      return
    }
    message.info(t('新增会接入当前资源树的创建流程'))
    return
  }
}

function handleKnowledgeAction(action, node = null) {
  // 知识资产是本产品的模块：提取、访谈和再提取都在这里完成，不再转交平台会话。
  if (action === 'open-industry-packs') {
    openIndustryKnowledgePackModal()
    return
  }
  if (action === 'upload-document') {
    knowledgeExtractionInitialSourceKind.value = 'document'
    showKnowledgeExtractionModal.value = true
    return
  }
  if (action === 'create-extraction') {
    knowledgeExtractionInitialSourceKind.value = 'datasource'
    showKnowledgeExtractionModal.value = true
    return
  }
  if (action === 'start-interview') {
    openWorkbenchAiDraft({
      prompt: t('请以访谈方式引导我梳理业务需求，逐题问答并沉淀为知识资产。'),
      executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
        source: 'project_workbench.knowledge_flow_empty',
        module: 'business_interview',
        action: 'business_requirements_interview',
        requested_capability: 'business_requirements_interview',
      }),
    })
    return
  }
  if (action === 'reextract-uploaded-file') {
    openWorkbenchAiDraft({
      prompt: buildKnowledgeFileReextractIntent(node),
      successMessage: t('已新建会话并填入知识重新提取请求，请确认发送'),
      executionContext: {
        source: 'project_workbench.knowledge_file',
        module: 'semantic_material',
        action: 'reextract_knowledge_file',
        requested_capability: 'extract_knowledge',
        file_id: node.file_id || '',
        file_name: node.file_name || node.name || '',
      },
    })
  }
}

function resetQuestionEditForm() {
  questionEditForm.question_text = ''
  questionEditForm.priority = 'medium'
  questionEditForm.notes = ''
  editingQuestionId.value = null
}

function openQuestionCreateModal() {
  resetQuestionEditForm()
  showQuestionEditModal.value = true
}

function resolveQuestionActionData(node = {}) {
  const data = resolveTreeSlotNode(node) || node
  return data.payload || data.dataRef?.payload || data
}

function resolveQuestionActionId(node = {}) {
  const data = resolveTreeSlotNode(node) || node
  const payload = resolveQuestionActionData(data)
  return String(data.questionId || data.question_id || payload.question_id || payload.questionId || payload.id || '').trim()
}

function openQuestionEditModal(node = {}) {
  const data = resolveTreeSlotNode(node) || node
  const payload = resolveQuestionActionData(data)
  const questionId = resolveQuestionActionId(data)
  if (!questionId) {
    message.error(t('未找到业务问题编号，无法编辑'))
    return
  }
  editingQuestionId.value = questionId
  questionEditForm.question_text = String(
    payload.question_text || payload.question || payload.text || payload.title || data.title || '',
  ).trim()
  questionEditForm.priority = String(
    payload.priority || payload.questionPriority || payload.priority_level || data.priority || 'medium',
  ).trim().toLowerCase() || 'medium'
  questionEditForm.notes = String(payload.notes || '').trim()
  showQuestionEditModal.value = true
}

function openQuestionImportModal() {
  questionImportFileList.value = []
  questionImportPreview.value = []
  showQuestionImportModal.value = true
}

function openQuestionGenerateModal() {
  questionGenerateForm.user_requirement = ''
  questionGenerateForm.complexity_levels = ['simple', 'professional', 'complex']
  questionGenerateForm.limit = 20
  questionGenerateForm.question_set_name = t('候选业务问题集')
  showQuestionGenerateModal.value = true
}

function handleQuestionAction(action, node = {}) {
  if (action === 'extract') {
    extractBusinessQuestions()
    return
  }
  if (action === 'validate-all') {
    validateAllBusinessQuestions()
    return
  }
  if (action === 'import') {
    openQuestionImportModal()
    return
  }
  if (action === 'generate') {
    message.info(t('AI 生成问题暂时关闭'))
    return
  }
  if (action === 'create') {
    openQuestionCreateModal()
    return
  }
  if (action === 'edit') {
    openQuestionEditModal(node)
    return
  }
  if (action === 'delete') confirmDeleteQuestion(node)
}

async function refreshBusinessQuestionWorkbench() {
  await loadWorkbenchResources()
  await loadWorkbenchQuestionSummary()
  replaceTreeGroup('questions', buildQuestionTree())
  activeRailTab.value = 'questions'
  activeWorkbenchGraphView.value = 'questions'
  lastKnownWorkbenchGraphView.value = 'questions'
}

async function saveQuestionModal() {
  if (!questionEditForm.question_text.trim()) {
    message.warning(t('请输入业务问题'))
    return
  }
  if (!projectId.value) {
    message.warning(t('请先选择项目'))
    return
  }
  savingQuestion.value = true
  try {
    const questionText = questionEditForm.question_text.trim()
    const payload = {
      project_id: projectId.value,
      title: questionText.slice(0, 80),
      question_text: questionText,
      priority: questionEditForm.priority || 'medium',
      notes: questionEditForm.notes.trim() || undefined,
    }
    const savedAsEdit = Boolean(editingQuestionId.value)
    if (editingQuestionId.value) {
      await api.businessQuestion.update(editingQuestionId.value, payload)
    } else {
      await api.businessQuestion.create({
        ...payload,
        question_type: 'analysis',
      })
    }
    showQuestionEditModal.value = false
    resetQuestionEditForm()
    await refreshBusinessQuestionWorkbench()
    message.success(savedAsEdit ? t('业务问题已更新') : t('业务问题已创建'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('保存失败'))
  } finally {
    savingQuestion.value = false
  }
}

function confirmDeleteQuestion(node = {}) {
  const questionId = resolveQuestionActionId(node)
  const payload = resolveQuestionActionData(node)
  const questionText = String(payload.question_text || payload.question || payload.title || t('该业务问题')).trim()
  if (!questionId || !projectId.value) {
    message.error(t('缺少项目或业务问题编号，无法删除'))
    return
  }
  Modal.confirm({
    title: t('删除业务问题'),
    content: t('确定删除“{0}”吗？相关验证结果和本体引用也会一并清理。', [questionText]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.businessQuestion.delete(questionId, projectId.value)
        if (selectedTreeKey.value === (resolveTreeSlotNode(node)?.key || node.key)) {
          selectedTreeKey.value = ''
          selectedTreeNode.value = null
          selectedWorkbenchResource.value = null
          resourcePanelOpen.value = false
        }
        await refreshBusinessQuestionWorkbench()
        message.success(t('业务问题已删除'))
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('删除失败'))
        throw error
      }
    },
  })
}

async function generateBusinessQuestions() {
  if (!questionGenerateForm.user_requirement.trim()) {
    message.warning(t('请输入需求描述'))
    return
  }
  if (!projectId.value) {
    message.warning(t('请先选择项目'))
    return
  }
  generatingQuestions.value = true
  try {
    await api.businessQuestion.generate({
      project_id: projectId.value,
      complexity_levels: questionGenerateForm.complexity_levels,
      limit: questionGenerateForm.limit,
      question_set_name: questionGenerateForm.question_set_name || t('候选业务问题集'),
      user_instruction: questionGenerateForm.user_requirement.trim(),
    })
    showQuestionGenerateModal.value = false
    await refreshBusinessQuestionWorkbench()
    message.success(t('候选业务问题已生成'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('生成失败'))
  } finally {
    generatingQuestions.value = false
  }
}

function parseQuestionCsvLine(line) {
  const result = []
  let current = ''
  let inQuotes = false
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index]
    const nextChar = line[index + 1]
    if (char === '"') {
      if (inQuotes && nextChar === '"') {
        current += '"'
        index += 1
      } else {
        inQuotes = !inQuotes
      }
    } else if (char === ',' && !inQuotes) {
      result.push(current.trim())
      current = ''
    } else {
      current += char
    }
  }
  result.push(current.trim())
  return result.map(item => item.replace(/^"|"$/g, '').trim())
}

async function parseQuestionImportFile(file) {
  let text
  try {
    const bytes = new Uint8Array(await file.arrayBuffer())
    text = decodeCsvBytes(bytes)
  } catch (error) {
    questionImportPreview.value = []
    message.error(error?.message || t('无法识别 CSV 文件编码，请另存为 UTF-8、GBK 或 GB18030 编码后重试'))
    return
  }
  const lines = text
    .replace(/^\ufeff/, '')
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(Boolean)
  if (lines.length < 2) {
    message.warning(t('导入文件不能为空'))
    questionImportPreview.value = []
    return
  }
  const headers = parseQuestionCsvLine(lines[0])
  const requiredHeaders = ['question_text', 'question_type', 'priority', 'notes']
  const missingHeaders = requiredHeaders.filter(item => !headers.includes(item))
  if (missingHeaders.length) {
    message.error(t('模板字段缺失：{0}', [missingHeaders.join('、')]))
    questionImportPreview.value = []
    return
  }
  questionImportPreview.value = lines
    .slice(1, 51)
    .map((line, index) => {
      const values = parseQuestionCsvLine(line)
      const row = Object.fromEntries(headers.map((key, valueIndex) => [key, values[valueIndex] || '']))
      const questionText = row.question_text || row.question || row.title || ''
      return {
        row_key: `${index}_${questionText}`,
        title: (row.title || questionText).slice(0, 80),
        question_text: questionText,
        question_type: row.question_type || 'analysis',
        priority: row.priority || 'medium',
        notes: row.notes || '',
      }
    })
    .filter(item => item.question_text)
  if (!questionImportPreview.value.length) {
    message.warning(t('未解析到有效问题，请检查模板内容'))
  }
}

const questionUploadProps = computed(() => ({
  accept: '.csv',
  maxCount: 1,
  beforeUpload: (file) => {
    questionImportFileList.value = [file]
    parseQuestionImportFile(file)
    return false
  },
  onRemove: () => {
    questionImportFileList.value = []
    questionImportPreview.value = []
  },
}))

async function submitQuestionImport() {
  if (!questionImportPreview.value.length) {
    message.warning(t('请先上传有效模板文件'))
    return
  }
  if (!projectId.value) {
    message.warning(t('请先选择项目'))
    return
  }
  importingQuestions.value = true
  try {
    const importCount = questionImportPreview.value.length
    const sourceFileName = String(questionImportFileList.value[0]?.name || t('模板导入'))
      .replace(/\.csv$/i, '')
      .trim()
    const questionSetName = `${sourceFileName || '模板导入'} 导入`
    for (const item of questionImportPreview.value) {
      const questionText = String(item.question_text || '').trim()
      await api.businessQuestion.create({
        project_id: projectId.value,
        question_set_name: questionSetName,
        title: String(item.title || questionText).slice(0, 80),
        question_text: questionText,
        question_type: item.question_type,
        priority: item.priority,
        notes: item.notes || undefined,
        origin: 'imported',
      })
    }
    showQuestionImportModal.value = false
    questionImportFileList.value = []
    questionImportPreview.value = []
    await refreshBusinessQuestionWorkbench()
    message.success(t('已导入 {0} 个业务问题', [importCount]))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('导入失败'))
  } finally {
    importingQuestions.value = false
  }
}

function downloadQuestionTemplate() {
  const rows = [
    ['question_text', 'question_type', 'priority', 'notes'],
    ['请分析近30天退款率最高的商品及其关联订单、客户和渠道特征', 'analysis', 'high', '用于售后治理'],
    ['对比华东与华南区域近90天销量、毛利和退货率差异，并定位异常原因', 'comparison', 'medium', ''],
  ]
  const csv = rows
    .map(row => row
      .map(cell => {
        const value = String(cell ?? '')
        if (value.includes(',') || value.includes('"') || /\r?\n/.test(value)) {
          return `"${value.replace(/"/g, '""')}"`
        }
        return value
      })
      .join(','))
    .join('\n')
  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = t('业务问题导入模板.csv')
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

function resolveKnowledgeAssetDisplayName(asset = {}, assetType = '') {
  if (assetType === 'term') return asset.term || asset.name || asset.displayName || asset.display_name || ''
  if (assetType === 'relation') {
    const subject = asset.subject_object_name || asset.subjectObjectName || ''
    const object = asset.object_object_name || asset.objectObjectName || ''
    const predicate = asset.predicate || asset.name || ''
    return [subject, predicate, object].filter(Boolean).join(' ') || predicate || asset.name || ''
  }
  if (assetType === 'question') return asset.question || asset.title || asset.name || ''
  return asset.displayName || asset.display_name || asset.canonicalName || asset.canonical_name || asset.name || asset.rule_name || asset.flow_name || asset.title || ''
}

function buildKnowledgeModelingInstruction(actionKey = '', assetType = '', asset = {}) {
  const assetName = resolveKnowledgeAssetDisplayName(asset, assetType) || t('知识 {0}', [asset.id])
  if (actionKey === 'resolve_knowledge_conflict') {
    return [
      t('请分析并处理知识资产「{0}」与当前本体之间的依据冲突。', [assetName]),
      t('请读取素材详情与原始依据、源结构、样例摘要和当前本体，判断应修改素材对应的本体结果、合并语义，还是本轮不使用。'),
      t('需要调整本体时保存实际修改；实际使用该素材时保存知识引用。本轮不使用时只说明理由，不创建待办、审批或排除状态。'),
    ].join('\n')
  }
  if (assetType === 'flow') {
    return [
      t('请基于业务流程「{0}」梳理其中隐藏的本体内容并建模。', [assetName]),
      t('先读取该流程的节点、流转和参与者，结合当前本体、源结构、样本和依据处理；依据充分时保存对象、属性、关系等本体调整结果并记录知识引用，依据不足时只说明缺口，不编造节点、流转或约束。'),
    ].join('\n')
  }
  return [
    t('请基于知识资产「{0}」生成或调整当前本体模型。', [assetName]),
    t('请先读取素材详情与原始依据、源结构和当前本体，再判断它本轮应作为对象、属性、关系、业务域或映射规则的依据，还是暂不使用或不适用于当前范围。'),
    t('实际使用时请保存对象、属性、关系、业务域或映射规则等本体调整结果，并记录知识资产与真实本体目标之间的引用关系。'),
    t('本轮暂不使用或不适用时只说明依据理由，不创建引用、待办、审批或状态；依据不足时说明缺口，不要编造字段或接口。'),
  ].join('\n')
}

// ── 流程沉淀：把业务流程里的节点对象与状态变成真实知识资产（默认状态为候选）─────
// 节点即对象：任务/事件/对象节点 -> 业务对象；状态节点 -> 对象状态属性；
// 泳道（participants/actor）是参与者（谁来做），不直接作为对象沉淀。
function resolveFlowCandidateObjectNames(asset = {}) {
  const nodes = Array.isArray(asset.nodes) ? asset.nodes : []
  return uniqueNonEmptyStrings(nodes
    .filter(node => typeof node === 'object')
    .filter(node => ['activity', 'event', 'participant'].includes(String(node?.kind || '').toLowerCase()))
    .map(node => String(node?.name || node?.label || node?.title || '').trim()))
}

async function sedimentFlowObjects(action = {}) {
  const asset = action.asset || {}
  const flowName = asset.name || asset.flow_name || t('业务流程')
  const names = resolveFlowCandidateObjectNames(asset)
  if (!names.length) {
    message.info(t('该流程没有可作为对象的节点（任务/事件/对象），暂无可沉淀对象'))
    return
  }
  const existingNames = new Set((knowledgeAssets.value.objects || []).map(item => (
    String(item.displayName || item.display_name || item.canonicalName || item.canonical_name || item.name || '').trim()
  )))
  const missing = names.filter(name => name && !existingNames.has(name))
  if (!missing.length) {
    message.info(t('流程节点对象都已沉淀为对象'))
    return
  }
  Modal.confirm({
    title: t('沉淀对象'),
    content: t('将把以下节点沉淀为对象：{0}。沉淀后可在对象详情中回看它们参与的流程。', [missing.join('、')]),
    okText: t('沉淀'),
    cancelText: t('取消'),
    async onOk() {
      for (const name of missing) {
        await api.knowledge.createObject(projectId.value, {
          name,
          definition: t('来自业务流程「{0}」的对象。', [flowName]),
        })
      }
      await refreshKnowledgeTree()
      message.success(t('已沉淀 {0} 个对象', [missing.length]))
    },
  })
}

async function sedimentFlowAll(action = {}) {
  // 一键沉淀：调用后端确定性同步（保存时自动执行；这里供历史流程手动触发，幂等）
  const asset = action.asset || {}
  const flowId = asset.id ?? asset.flow_id
  if (!flowId || !projectId.value) {
    message.warning(t('缺少流程信息，无法沉淀'))
    return
  }
  try {
    const res = await api.knowledge.syncFlowCandidates(projectId.value, flowId)
    const stats = res?.candidates_synced || res?.data?.candidates_synced || {}
    await refreshKnowledgeTree()
    message.success(t('已沉淀：对象 {0}、动作 {1}、状态属性 {2}、决策规则 {3}、关系 {4}', [stats.objects || 0, stats.actions || 0, stats.attributes || 0, stats.rules || 0, stats.relations || 0]))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('流程沉淀失败'))
  }
}

async function sedimentFlowRelations(action = {}) {
  const asset = action.asset || {}
  const flowName = asset.name || asset.flow_name || t('业务流程')
  const nodes = Array.isArray(asset.nodes) ? asset.nodes : []
  const edges = Array.isArray(asset.edges) ? asset.edges : []
  const objects = knowledgeAssets.value.objects || []
  const objectByName = new Map(objects.map(item => [
    String(item.displayName || item.display_name || item.canonicalName || item.canonical_name || item.name || '').trim(),
    item,
  ]))
  const nodeByEndpoint = new Map()
  nodes.forEach((node, index) => {
    if (typeof node === 'string') return
    const id = String(node?.id || node?.node_id || node?.key || `step_${index + 1}`).trim()
    if (id) nodeByEndpoint.set(id, node)
  })
  function resolveEndpointObject(endpoint = '') {
    // 节点即对象：端点按节点名解析到已沉淀的对象
    const node = nodeByEndpoint.get(String(endpoint || '').trim())
    if (!node) return null
    const name = String(node?.name || node?.label || node?.title || '').trim()
    return objectByName.get(name) || null
  }
  const plan = []
  const seen = new Set()
  for (const edge of edges) {
    const label = String(edge?.label || edge?.name || edge?.condition || edge?.action || '').trim()
    if (!label) continue
    const subject = resolveEndpointObject(edge?.source || edge?.from)
    const object = resolveEndpointObject(edge?.target || edge?.to)
    if (!subject || !object || subject.id === object.id) continue
    const key = `${subject.id}->${label}->${object.id}`
    if (seen.has(key)) continue
    seen.add(key)
    plan.push({ label, subject, object })
  }
  if (!plan.length) {
    message.info(t('没有可沉淀的关系：流转需要带动作标签，且两端节点都要先沉淀为对象（先执行“沉淀对象”）。'))
    return
  }
  Modal.confirm({
    title: t('沉淀关系'),
    content: t('将沉淀 {0} 条关系：{1}{2}', [plan.length, plan.slice(0, 8).map(item => `${item.subject.displayName || item.subject.name || item.subject.id} ——${item.label}→ ${item.object.displayName || item.object.name || item.object.id}`).join('；'), plan.length > 8 ? t(' 等') : '']),
    okText: t('沉淀'),
    cancelText: t('取消'),
    async onOk() {
      for (const item of plan) {
        await api.knowledge.createRelation(projectId.value, {
          subject_object_id: item.subject.id,
          predicate: item.label,
          object_object_id: item.object.id,
          relation_type: 'flow_transition',
          description: t('来自业务流程「{0}」的流转动作。', [flowName]),
        })
      }
      await refreshKnowledgeTree()
      message.success(t('已沉淀 {0} 条关系', [plan.length]))
    },
  })
}

async function sedimentFlowStates(action = {}) {
  const asset = action.asset || {}
  const flowName = asset.name || asset.flow_name || t('业务流程')
  const nodes = Array.isArray(asset.nodes) ? asset.nodes : []
  const states = nodes.filter(node => (
    typeof node === 'object' && String(node?.kind || '').trim().toLowerCase() === 'state'
  ))
  if (!states.length) {
    message.info(t('该流程没有状态节点（kind=state）。状态节点应命名为“对象+状态”，例如“订单.已支付”，并由 AI 补全或手动编辑维护。'))
    return
  }
  const objects = knowledgeAssets.value.objects || []
  const objectByName = new Map(objects.map(item => [
    String(item.displayName || item.display_name || item.canonicalName || item.canonical_name || item.name || '').trim(),
    item,
  ]))
  const plan = states
    .map(state => {
      const name = String(state?.name || '').trim()
      // 状态节点命名为“对象+状态”（如“订单.已支付”），归属对象从名称前缀解析，其次回退 actor
      const nameOwner = name.split(/[.·：:：]/)[0]?.trim() || ''
      const owner = objectByName.get(nameOwner) || objectByName.get(String(state?.actor || '').trim()) || null
      return { state, name, object: owner }
    })
    .filter(item => item.name && item.object)
  if (!plan.length) {
    message.info(t('状态节点的归属对象还未沉淀为对象，请先使用“沉淀对象”。'))
    return
  }
  Modal.confirm({
    title: t('沉淀状态属性'),
    content: t('将把 {0} 个状态写入对应对象的状态属性（状态与类型分离：只作属性与值域，不建子类）。', [plan.length]),
    okText: t('沉淀'),
    cancelText: t('取消'),
    async onOk() {
      for (const item of plan) {
        await api.knowledge.createAttribute(projectId.value, item.object.id, {
          name: item.name,
          display_name: item.name,
          data_type: 'string',
          definition: t('状态值域（来自业务流程「{0}」）。', [flowName]),
          is_identifier: false,
          is_required: false,
        })
      }
      await refreshKnowledgeTree()
      message.success(t('已沉淀 {0} 个状态属性', [plan.length]))
    },
  })
}

// 组装流程补全用的知识摘要：把项目内已有知识资产（业务对象/术语/规则/关系/流程）作为 AI 补全的事实源
function buildKnowledgeDigestForFlow(assets = {}) {
  const names = (list = [], pick = ['name', 'display_name', 'term', 'title'], limit = 20) => (list || [])
    .slice(0, limit)
    .map(item => (typeof item === 'string' ? item : (pick.map(key => item?.[key]).find(Boolean) || '')))
    .filter(Boolean)
  return {
    objects: names(assets.objects),
    terms: names(assets.terms),
    rules: names(assets.rules),
    relations: names((assets.relations || []).map(item => ({ name: item?.predicate || item?.name }))),
    flows: names(assets.flows),
    counts: {
      objects: (assets.objects || []).length,
      terms: (assets.terms || []).length,
      rules: (assets.rules || []).length,
      relations: (assets.relations || []).length,
      flows: (assets.flows || []).length,
    },
  }
}

function handleAiCompleteFlow(payload = {}) {
  if (!projectId.value || !payload.flowId) {
    message.warning(t('缺少流程信息，无法启动 AI 补全'))
    return
  }
  openAiConversationPanel()
  const flowName = payload.flowName || t('该流程')
  // 基于知识本身的补全：项目内已有知识资产是唯一事实源，AI 只在其上做补全，不凭空生成
  const digest = buildKnowledgeDigestForFlow(knowledgeAssets.value || {})
  const digestLines = [
    t('业务对象：{0}', [digest.objects.join('、') || t('（暂无）')]),
    t('术语：{0}', [digest.terms.join('、') || t('（暂无）')]),
    t('规则：{0}', [digest.rules.join('、') || t('（暂无）')]),
    t('关系：{0}', [digest.relations.join('、') || t('（暂无）')]),
    t('其他业务流程：{0}', [digest.flows.join('、') || t('（暂无）')]),
  ].join('\n')
  // 与其他 AI 对话框入口一致：只预填提示词到对话框，由用户二次确认后发送；
  // 补全口径（gateway 分支、单一开始/结束、业务颗粒度、泳道复用）由 knowledge_extraction Skill 承载，不在此写长篇指令
  aiRuntimeStore.prefillWorkbenchInput(
    [
      t('请基于项目内已有的知识资产，补全业务流程「{0}」缺失的节点、状态、流转与参与者（泳道）。', [flowName]),
      t('项目知识资产摘要（补全的唯一事实源，需要时可用工具读取完整内容）：\n{0}', [digestLines]),
      t('只依据这些知识资产与该流程的依据补全，不得编造节点、流转或参与者；补全结果保存回该流程。'),
    ].join('\n'),
    {
      module: 'project_workbench',
      source: 'project_workbench.knowledge_flow_complete',
      action: 'complete_knowledge_flow',
      skill_key: 'knowledge_extraction',
      action_label: t('AI 补全业务流程'),
      project_id: projectId.value,
      knowledge_flow_id: payload.flowId,
      knowledge_flow_name: flowName,
      // 知识摘要随执行上下文带给 AI 运行时，作为上下文装配之外的显式事实源
      knowledge_digest: digest,
    },
  )
  message.success(t('已填入 AI 对话框，请确认后发送'))
}

async function mergeSelectedChangesWithAi(changeIds = null) {
  if (!projectId.value) {
    message.warning(t('请先进入项目工作台'))
    return
  }
  const node = resolveTreeSlotNode(selectedNode.value || selectedTreeNode.value)
    || selectedNode.value || selectedTreeNode.value || {}
  // 显式传入变更 ID（变更待办中心）时按 ID 从项目变更队列解析，
  // 不再依赖当前选中节点，避免打开中心后仍融合“上次点中的对象”的变更
  const changes = Array.isArray(changeIds)
    ? workbenchChanges.value.filter(change => changeIds.map(String).includes(String(change.id)))
    : resolveChangesForNode(node)
  const schemaChanges = changes.filter(change => {
    const rawType = String(change.raw?.change_type || change.raw?.kind || '').toLowerCase()
    const isBatch = rawType === 'data_batch' || String(change.id || '').startsWith('batch:')
    const terminal = ['applied', 'ignored', 'superseded'].includes(change.statusKey)
    const inScope = !Array.isArray(changeIds) || changeIds.map(String).includes(String(change.id))
    return !isBatch && !terminal && inScope
  })
  if (!schemaChanges.length) {
    message.warning(Array.isArray(changeIds)
      ? t('所选变更当前不可融合（可能已处理或不是结构变更）')
      : t('当前资源没有待融合的结构变更（数据批次不属于结构融合），请先扫描数据来源结构'))
    return
  }
  const changeRefs = schemaChanges.map(change => ({
    id: change.id,
    change_type: String(change.raw?.change_type || change.raw?.type || '').trim(),
    datasource_id: change.datasourceId || null,
    table_name: change.tableName || '',
    column_name: change.fieldName || '',
    status: change.statusKey || '',
  }))
  const datasourceIds = [...new Set(schemaChanges.map(change => change.datasourceId).filter(Boolean))]
  const instruction = [
    t('请融合以下 {0} 条数据来源结构变更提案。', [schemaChanges.length]),
    t('先回读这些变更的最新状态与前后快照，再完成本体与字段映射融合：新增字段补充属性与映射、删除字段隐藏或移除、字段重命名优先采用已确认的重命名绑定、类型变化修正属性类型与映射转换类型。'),
    t('只有依据充分、校验通过时才写入；最后逐条说明每条变更的处理结果。'),
  ].join('\n')
  openAiConversationPanel()
  try {
    await aiRuntimeStore.triggerExecution({
      projectId: projectId.value,
      conversationId: activeConversationId.value,
      routeName: currentRouteName.value,
      routePath: currentRoutePath.value,
      module: 'ontology_modeling',
      source: 'project_workbench.change_merge',
      action: 'merge_schema_changes',
      skillKey: 'ontology_object_modeling',
      actionLabel: t('AI 融合选中变更'),
      instruction,
      params: {
        project_id: projectId.value,
        ontology_id: currentOntologyId.value || undefined,
        change_refs: changeRefs,
        change_count: changeRefs.length,
        datasource_ids: datasourceIds,
      },
      executionContext: {
        source: 'project_workbench.change_merge',
        module: 'ontology_modeling',
        action: 'merge_schema_changes',
        skill_key: 'ontology_object_modeling',
        project_id: projectId.value,
        ontology_id: currentOntologyId.value || undefined,
        change_refs: changeRefs,
        change_count: changeRefs.length,
        datasource_ids: datasourceIds,
      },
    })
    message.success(t('结构变更融合已在 AI 工作台启动'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('AI 融合启动失败'))
  }
}

async function startKnowledgeModelingWithAi(action = {}) {
  const asset = action.asset || selectedNode.value?.payload || selectedTreeNode.value?.payload || {}
  const assetType = action.assetType || resolveKnowledgeAssetTypeFromNode(selectedNode.value || selectedTreeNode.value || {}) || asset.assetType || 'asset'
  if (!projectId.value || !asset?.id) {
    message.warning(t('请先选择一条可处理的知识资产'))
    return
  }
  openAiConversationPanel()
  const actionLabelMap = {
    model_with_knowledge_asset: t('AI 基于知识资产建模'),
    resolve_knowledge_conflict: t('AI 处理依据冲突'),
  }
  try {
    await aiRuntimeStore.triggerExecution({
      projectId: projectId.value,
      conversationId: activeConversationId.value,
      routeName: currentRouteName.value,
      routePath: currentRoutePath.value,
      module: 'project_workbench',
      source: 'project_workbench.knowledge_modeling',
      action: 'model_with_knowledge_asset',
      skillKey: 'ontology_modeling',
      actionLabel: actionLabelMap[action.key] || t('AI 处理知识资产'),
      instruction: buildKnowledgeModelingInstruction(action.key, assetType, asset),
      executionContext: {
        action: 'model_with_knowledge_asset',
        source: 'project_workbench.knowledge_modeling',
        skill_key: 'ontology_modeling',
        project_id: projectId.value,
        ontology_id: currentOntologyId.value || undefined,
        knowledge_asset_type: assetType,
        knowledge_asset_id: asset.id,
        knowledge_asset_name: resolveKnowledgeAssetDisplayName(asset, assetType),
        modeling_intent: action.key,
      },
    })
    message.success(t('知识处理已在 AI 工作台启动'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('知识处理启动失败'))
  }
}

const knowledgeAssetTypeLabels = {
  object: '对象',
  term: t('术语'),
  rule: t('规则'),
  relation: '关系',
  flow: t('业务流程'),
}

const editableKnowledgeAssetTypes = new Set(Object.keys(knowledgeAssetTypeLabels))

const knowledgeAssetModalTitle = computed(() => {
  if (knowledgeAssetModalMode.value === 'rename') return t('重命名流程')
  const label = knowledgeAssetTypeLabels[editingKnowledgeAssetType.value] || t('知识资产')
  return t('{0}{1}', [knowledgeAssetModalMode.value === 'create' ? t('新增') : t('编辑'), label])
})

function resolveKnowledgeAssetTypeFromNode(node = {}) {
  const data = resolveTreeSlotNode(node)
  return data.knowledgeAssetType || data.payload?.assetType || data.assetType || ''
}

function resetKnowledgeAssetForm(assetType = 'object', asset = {}) {
  knowledgeAssetForm.name = asset.name || asset.display_name || asset.displayName || asset.term || asset.predicate || ''
  knowledgeAssetForm.domain = asset.domain || ''
  knowledgeAssetForm.definition = asset.definition || asset.description || ''
  knowledgeAssetForm.subject_object_id = normalizeKnowledgeObjectId(asset.subject_object_id ?? asset.subjectObjectId)
  knowledgeAssetForm.predicate = asset.predicate || asset.name || ''
  knowledgeAssetForm.object_object_id = normalizeKnowledgeObjectId(asset.object_object_id ?? asset.objectObjectId)
  knowledgeAssetForm.relation_type = asset.relation_type || asset.relationType || ''
  knowledgeAssetForm.flow_type = asset.flow_type || asset.flowType || 'business_process'
  knowledgeAssetForm.participants = Array.isArray(asset.participants) ? asset.participants.join('，') : String(asset.participants || '')
  knowledgeAssetForm.description = asset.description || asset.definition || ''
  // 对象属性编辑行：补齐类型/主键/必填/备注等结构信息
  knowledgeAssetForm.attributes = (Array.isArray(asset.attributes) ? asset.attributes : []).map(attr => ({
    id: attr.id ?? attr.attribute_id ?? null,
    name: attr.name || attr.field_name || '',
    display_name: attr.display_name || attr.displayName || attr.name || '',
    data_type: attr.data_type || attr.dataType || attr.type || 'string',
    definition: attr.definition || attr.description || '',
    is_identifier: Boolean(attr.is_identifier || attr.is_pk),
    is_required: Boolean(attr.is_required || attr.required),
    _removed: false,
  }))
  editingKnowledgeAssetType.value = assetType
}

function addKnowledgeAttributeRow() {
  knowledgeAssetForm.attributes.push({
    id: null,
    name: '',
    display_name: '',
    data_type: 'string',
    definition: '',
    is_identifier: false,
    is_required: false,
    _removed: false,
  })
}

function removeKnowledgeAttributeRow(index) {
  const row = knowledgeAssetForm.attributes[index]
  if (!row) return
  if (row.id) row._removed = true
  else knowledgeAssetForm.attributes.splice(index, 1)
}

function normalizeKnowledgeAttributeRows() {
  return knowledgeAssetForm.attributes
    .filter(row => !row._removed)
    .map(row => ({
      ...(row.id ? { id: row.id } : {}),
      name: (row.name || '').trim(),
      display_name: (row.display_name || '').trim() || (row.name || '').trim(),
      data_type: (row.data_type || 'string').trim(),
      definition: (row.definition || '').trim(),
      is_identifier: Boolean(row.is_identifier),
      is_required: Boolean(row.is_required),
    }))
    .filter(row => row.display_name || row.name)
}

function openKnowledgeAssetCreateModal(assetType = 'object') {
  if (!editableKnowledgeAssetTypes.has(assetType)) {
    message.info(t('该知识类型暂不支持手动新增'))
    return
  }
  knowledgeAssetModalProjectId.value = projectId.value
  knowledgeAssetModalMode.value = 'create'
  editingKnowledgeAsset.value = null
  resetKnowledgeAssetForm(assetType, {})
  showKnowledgeAssetModal.value = true
}

function openKnowledgeFlowCanvas(id) {
  workbenchLayoutStore.openPanel('ontology.knowledge')
  openKnowledgeGraphRail()
  resourcePanelOpen.value = false
  flowOpenRequest.value = { projectId: projectId.value, id }
}

function acknowledgeFlowOpened(request) {
  if (flowOpenRequest.value === request) flowOpenRequest.value = null
}

function openKnowledgeAssetEditModal(node = {}, mode = 'edit') {
  const data = resolveTreeSlotNode(node)
  const assetType = resolveKnowledgeAssetTypeFromNode(data)
  const asset = data.payload || {}
  if (!editableKnowledgeAssetTypes.has(assetType) || !asset?.id) {
    message.info(t('该知识类型暂不支持编辑'))
    return
  }
  knowledgeAssetModalProjectId.value = projectId.value
  knowledgeAssetModalMode.value = mode
  editingKnowledgeAsset.value = asset
  resetKnowledgeAssetForm(assetType, asset)
  showKnowledgeAssetModal.value = true
}

function normalizeDelimitedList(value = '') {
  return String(value || '').split(/[，,;；\n]/).map(item => item.trim()).filter(Boolean)
}

function buildKnowledgeAssetPayload() {
  const assetType = editingKnowledgeAssetType.value
  const baseName = knowledgeAssetForm.name.trim()
  if (assetType === 'object') {
    if (!baseName) throw new Error(t('请填写名称'))
    return {
      name: baseName,
      definition: knowledgeAssetForm.definition.trim() || null,
      attributes: normalizeKnowledgeAttributeRows(),
    }
  }
  if (assetType === 'term') {
    if (!baseName) throw new Error(t('请填写名称'))
    return {
      name: baseName,
      definition: knowledgeAssetForm.definition.trim() || null,
    }
  }
  if (assetType === 'rule') {
    if (!baseName) throw new Error(t('请填写名称'))
    return {
      name: baseName,
      description: knowledgeAssetForm.description.trim() || knowledgeAssetForm.definition.trim() || null,
    }
  }
  if (assetType === 'relation') {
    const subjectId = Number(knowledgeAssetForm.subject_object_id)
    const objectId = Number(knowledgeAssetForm.object_object_id)
    if (!subjectId) throw new Error(t('请选择起点对象'))
    if (!objectId) throw new Error(t('请选择终点对象'))
    const predicate = knowledgeAssetForm.predicate.trim()
    if (!predicate) throw new Error(t('请填写关系描述'))
    return {
      subject_object_id: subjectId,
      predicate,
      object_object_id: objectId,
      relation_type: knowledgeAssetForm.relation_type.trim() || null,
      description: knowledgeAssetForm.description.trim() || knowledgeAssetForm.definition.trim() || null,
    }
  }
  if (assetType === 'flow') {
    if (!baseName) throw new Error(t('请填写名称'))
    if (knowledgeAssetModalMode.value === 'rename') return { name: baseName }
    return {
      name: baseName,
      flow_type: knowledgeAssetForm.flow_type || null,
      description: knowledgeAssetForm.description.trim() || knowledgeAssetForm.definition.trim() || null,
      // 参与者（泳道）不再手工填写：新建流程时为空，进入画布后从项目共享参与者中选择或随节点生成；
      // 编辑已有流程时不提交该字段（后端跳过更新，避免误清空画布维护的参与者）
      ...(knowledgeAssetModalMode.value === 'create' ? { participants: [] } : {}),
    }
  }
  return { name: baseName }
}

async function saveKnowledgeAssetModal() {
  let payload
  try {
    payload = buildKnowledgeAssetPayload()
  } catch (error) {
    message.warning(error.message)
    return
  }
  const assetType = editingKnowledgeAssetType.value
  const assetId = editingKnowledgeAsset.value?.id
  const savedName = (payload.name || editingKnowledgeAsset.value?.name || '').toString()
  const pid = knowledgeAssetModalProjectId.value
  if (!pid || pid !== projectId.value) {
    message.warning(t('当前项目已切换，请重新打开表单'))
    return
  }
  const mode = knowledgeAssetModalMode.value
  savingKnowledgeAsset.value = true
  let savedObjectId = assetId
  let createdFlowId = null
  try {
    if (mode === 'create') {
      if (assetType === 'object') {
        const created = await api.knowledge.createObject(projectId.value, payload)
        savedObjectId = created?.id ?? created?.data?.id ?? null
      }
      else if (assetType === 'term') await api.knowledge.createTerm(projectId.value, payload)
      else if (assetType === 'rule') await api.knowledge.createRule(projectId.value, payload)
      else if (assetType === 'relation') await api.knowledge.createRelation(projectId.value, payload)
      else if (assetType === 'flow') {
        const created = await api.knowledge.createFlow(pid, payload)
        createdFlowId = created?.id ?? created?.data?.id ?? null
      }
    } else if (assetType === 'object') {
      // 对象编辑：名称/定义走对象更新，属性按行差异走属性 CRUD，保证类型/主键/必填/备注可维护
      await api.knowledge.updateObject(projectId.value, assetId, {
        name: payload.name,
        definition: payload.definition,
      })
      await syncKnowledgeObjectAttributes(assetId)
    }
    else if (assetType === 'term') await api.knowledge.updateTerm(projectId.value, assetId, payload)
    else if (assetType === 'rule') await api.knowledge.updateRule(projectId.value, assetId, payload)
    else if (assetType === 'relation') await api.knowledge.updateRelation(projectId.value, assetId, payload)
    else if (assetType === 'flow') await api.knowledge.updateFlow(pid, assetId, payload)
    if (projectId.value !== pid) return
    showKnowledgeAssetModal.value = false
    if (createdFlowId) openKnowledgeFlowCanvas(createdFlowId)
    await refreshKnowledgeTree()
    if (projectId.value !== pid) return
    activeRailTab.value = 'knowledge'
    // 保存后回选中刚保存的对象，让右侧详情浮框直接展示最新属性
    const savedNode = findKnowledgeAssetTreeNode('object', savedObjectId, savedName)
    if (assetType === 'object' && savedNode) {
      selectedWorkbenchResource.value = null
      selectTreeNode(savedNode)
    } else if (assetType !== 'flow') {
      openRightContextPanel('detail')
    }
    message.success(t('{0}已保存', [knowledgeAssetTypeLabels[assetType] || t('知识')]))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('保存知识失败'))
  } finally {
    savingKnowledgeAsset.value = false
  }
}

async function syncKnowledgeObjectAttributes(objectId) {
  if (!objectId) return
  const rows = normalizeKnowledgeAttributeRows()
  const original = Array.isArray(editingKnowledgeAsset.value?.attributes)
    ? editingKnowledgeAsset.value.attributes
    : []
  const originalById = new Map(original.filter(attr => attr?.id).map(attr => [String(attr.id), attr]))
  for (const row of rows) {
    if (row.id) {
      const prev = originalById.get(String(row.id))
      const changed = !prev
        || (prev.display_name || prev.name || '') !== (row.display_name || '')
        || (prev.data_type || '') !== row.data_type
        || (prev.definition || '') !== row.definition
        || Boolean(prev.is_identifier) !== row.is_identifier
        || Boolean(prev.is_required) !== row.is_required
      if (!changed) continue
      const updatePayload = {
        display_name: row.display_name,
        data_type: row.data_type,
        definition: row.definition,
        is_identifier: row.is_identifier,
        is_required: row.is_required,
      }
      if (row.name) updatePayload.name = row.name
      await api.knowledge.updateAttribute(projectId.value, objectId, row.id, updatePayload)
    } else {
      await api.knowledge.createAttribute(projectId.value, objectId, {
        name: row.name || row.display_name,
        display_name: row.display_name,
        data_type: row.data_type,
        definition: row.definition,
        is_identifier: row.is_identifier,
        is_required: row.is_required,
      })
    }
  }
  for (const row of knowledgeAssetForm.attributes) {
    if (row._removed && row.id) {
      await api.knowledge.deleteAttribute(projectId.value, objectId, row.id)
    }
  }
}

function findKnowledgeAssetTreeNode(assetType = 'object', assetId = null, title = '') {
  const groups = Array.isArray(treeGroups.knowledge) ? treeGroups.knowledge : []
  for (const group of groups) {
    for (const child of Array.isArray(group.children) ? group.children : []) {
      if (child.nodeType !== 'knowledge-asset') continue
      if (child.knowledgeAssetType !== assetType) continue
      const payload = child.payload || {}
      if (assetId && (payload.id === assetId || child.key === `knowledge-objects-${assetId}`)) return child
      if (title && child.title === title) return child
    }
  }
  return null
}

function confirmDeleteKnowledgeAsset(node = {}) {
  const data = resolveTreeSlotNode(node)
  const assetType = resolveKnowledgeAssetTypeFromNode(data)
  const asset = data.payload || {}
  if (!editableKnowledgeAssetTypes.has(assetType) || !asset?.id) {
    message.info(t('该知识类型暂不支持删除'))
    return
  }
  const label = knowledgeAssetTypeLabels[assetType] || t('知识')
  const name = data.title || asset.name || asset.term || t('未命名知识')
  const targetProjectId = projectId.value
  if (!targetProjectId) return
  const isFlow = assetType === 'flow'
  Modal.confirm({
    title: isFlow ? t('删除业务流程') : t('删除{0}', [label]),
    content: isFlow
      ? t('确定删除「{0}」吗？流程、画布节点和连线及该流程的依据记录将一并删除，无法恢复。原始资料、共享泳道和已沉淀的知识素材将保留。', [name])
      : t('确定删除「{0}」吗？删除后左侧知识树和右侧详情会同步刷新。', [name]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      if (projectId.value !== targetProjectId) {
        message.warning(t('当前项目已切换，请重新选择要删除的知识资产'))
        return
      }
      if (assetType === 'object') await api.knowledge.deleteObject(targetProjectId, asset.id)
      else if (assetType === 'term') await api.knowledge.deleteTerm(targetProjectId, asset.id)
      else if (assetType === 'rule') await api.knowledge.deleteRule(targetProjectId, asset.id)
      else if (assetType === 'relation') await api.knowledge.deleteRelation(targetProjectId, asset.id)
      else if (isFlow) await api.knowledge.deleteFlow(targetProjectId, asset.id)
      if (projectId.value !== targetProjectId) return
      if (isFlow) {
        knowledgeAssets.value = {
          ...knowledgeAssets.value,
          flows: knowledgeAssets.value.flows.filter(flow => String(flow.id) !== String(asset.id)),
        }
      }
      await refreshKnowledgeTree()
      if (projectId.value !== targetProjectId) return
      selectedWorkbenchResource.value = null
      selectedTreeNode.value = null
      selectedTreeKey.value = ''
      message.success(t('{0}已删除', [label]))
    },
  })
}

function handleKnowledgeRowAction(action, node = {}) {
  const data = resolveTreeSlotNode(node)
  if (action === 'create_knowledge_asset') {
    openKnowledgeAssetCreateModal(resolveKnowledgeAssetTypeFromNode(data))
    return
  }
  if (action === 'edit_knowledge_asset' || action === 'rename_knowledge_flow') {
    openKnowledgeAssetEditModal(data, action === 'rename_knowledge_flow' ? 'rename' : 'edit')
    return
  }
  if (action === 'delete_knowledge_asset') {
    confirmDeleteKnowledgeAsset(data)
  }
}

/**
 * 人工维护知识资产状态：只允许「候选 / 已废弃」。
 * 「已采纳」是平台按本体落点判定的事实，这里不提供入口，避免状态与落点两份真相打架。
 */
async function updateKnowledgeAssetStatus(assetType, asset = {}, statusValue = '') {
  const assetId = asset.id
  const status = String(statusValue || '').trim().toLowerCase()
  if (!assetId || !['candidate', 'deprecated'].includes(status)) return
  try {
    if (assetType === 'object') await api.knowledge.updateObject(projectId.value, assetId, { status })
    else if (assetType === 'term') await api.knowledge.updateTerm(projectId.value, assetId, { status })
    else if (assetType === 'rule') await api.knowledge.updateRule(projectId.value, assetId, { status })
    else if (assetType === 'relation') await api.knowledge.updateRelation(projectId.value, assetId, { status })
    else if (assetType === 'flow') await api.knowledge.updateFlow(projectId.value, assetId, { status })
    else return
    await refreshKnowledgeTree()
    message.success(status === 'deprecated' ? t('已标记为废弃：它仍保留依据，但不再作为建模推荐') : t('已恢复为候选'))
  } catch (error) {
    message.error(error?.message || t('知识状态更新失败'))
  }
}

const analyticsSemanticModalTitle = computed(() => (
  t('{0}问数语义', [analyticsSemanticModalMode.value === 'create' ? t('新增') : t('编辑')])
))

function resetAnalyticsSemanticForm(asset = {}) {
  const metadata = asset.metadata || asset.metadata_json || {}
  const smartqa = metadata.smartqa || {}
  const metric = metadata.metric || {}
  const freshness = metadata.freshness || {}
  const conditions = Array.isArray(asset.conditions) ? asset.conditions : []
  analyticsSemanticForm.asset_type = asset.assetType || asset.asset_type || 'term'
  analyticsSemanticForm.name = asset.name || ''
  analyticsSemanticForm.description = asset.description || ''
  analyticsSemanticForm.aliases = Array.isArray(asset.aliases) ? asset.aliases.join('，') : ''
  analyticsSemanticForm.term_example = smartqa.termExample || smartqa.term_example || ''
  analyticsSemanticForm.knowledge_tags = Array.isArray(smartqa.knowledgeTags || smartqa.knowledge_tags || metadata.tags)
    ? (smartqa.knowledgeTags || smartqa.knowledge_tags || metadata.tags).join('，')
    : ''
  analyticsSemanticForm.expression = asset.expression || ''
  analyticsSemanticForm.aggregation = ['count', 'sum', 'avg', 'min', 'max', 'custom'].includes(metric.aggregation) ? metric.aggregation : 'count'
  analyticsSemanticForm.dimensions = conditions
    .filter(item => item?.kind === 'dimension')
    .map(item => String(item?.value || '').trim())
    .filter(Boolean)
    .join('，')
  analyticsSemanticForm.filters = conditions
    .filter(item => item?.kind === 'filter')
    .map(item => String(item?.value || '').trim())
    .filter(Boolean)
    .join('，')
  analyticsSemanticForm.refresh_mode = freshness.mode === 'scheduled' ? 'scheduled' : 'runtime'
  analyticsSemanticForm.cron_expression = freshness.cron_expression || ''
}

function openCreateAnalyticsSemanticModal(assetType = 'term') {
  analyticsSemanticModalMode.value = 'create'
  editingAnalyticsSemanticAsset.value = null
  resetAnalyticsSemanticForm({ asset_type: assetType || 'term' })
  showAnalyticsSemanticModal.value = true
}

function openEditAnalyticsSemanticModal(asset = {}) {
  const payload = asset.payload || asset
  if (!payload?.id) {
    message.info(t('请选择一条可编辑的问数语义'))
    return
  }
  analyticsSemanticModalMode.value = 'edit'
  editingAnalyticsSemanticAsset.value = payload
  resetAnalyticsSemanticForm(payload)
  showAnalyticsSemanticModal.value = true
}

function buildAnalyticsSemanticPayload() {
  const name = analyticsSemanticForm.name.trim()
  if (!name) throw new Error(t('请填写名称'))
  const metadata = { ...(editingAnalyticsSemanticAsset.value?.metadata || {}) }
  const smartqa = { ...(metadata.smartqa || {}) }
  if (analyticsSemanticForm.asset_type === 'term') {
    smartqa.termExample = analyticsSemanticForm.term_example.trim()
    delete smartqa.knowledgeTags
    delete metadata.tags
  } else if (analyticsSemanticForm.asset_type === 'rule') {
    const tags = normalizeDelimitedList(analyticsSemanticForm.knowledge_tags)
    smartqa.knowledgeTags = tags
    metadata.tags = tags
    delete smartqa.termExample
  } else {
    if (!analyticsSemanticForm.expression.trim()) throw new Error(t('请填写指标卡片的计算口径'))
    metadata.metric = { aggregation: analyticsSemanticForm.aggregation }
    if (analyticsSemanticForm.refresh_mode === 'scheduled') {
      const cron = analyticsSemanticForm.cron_expression.trim()
      metadata.freshness = { mode: 'scheduled', ...(cron ? { cron_expression: cron } : {}) }
    } else {
      metadata.freshness = { mode: 'runtime' }
    }
    delete smartqa.termExample
    delete smartqa.knowledgeTags
    delete metadata.tags
  }
  metadata.smartqa = smartqa
  const metricConditions = analyticsSemanticForm.asset_type === 'metric'
    ? [
      ...normalizeDelimitedList(analyticsSemanticForm.dimensions).map(value => ({ kind: 'dimension', value })),
      ...normalizeDelimitedList(analyticsSemanticForm.filters).map(value => ({ kind: 'filter', value })),
    ]
    : []
  return {
    project_id: projectId.value,
    asset_type: analyticsSemanticForm.asset_type,
    name,
    description: analyticsSemanticForm.description.trim(),
    aliases: analyticsSemanticForm.asset_type === 'term' ? normalizeDelimitedList(analyticsSemanticForm.aliases) : [],
    expression: analyticsSemanticForm.asset_type === 'metric' ? analyticsSemanticForm.expression.trim() : '',
    conditions: metricConditions,
    status: 'confirmed',
    confidence: Number(editingAnalyticsSemanticAsset.value?.confidence || 0),
    ontology_refs: editingAnalyticsSemanticAsset.value?.ontologyRefs || editingAnalyticsSemanticAsset.value?.ontology_refs || [],
    field_refs: editingAnalyticsSemanticAsset.value?.fieldRefs || editingAnalyticsSemanticAsset.value?.field_refs || [],
    question_refs: editingAnalyticsSemanticAsset.value?.questionRefs || editingAnalyticsSemanticAsset.value?.question_refs || [],
    evidence_refs: editingAnalyticsSemanticAsset.value?.evidenceRefs || editingAnalyticsSemanticAsset.value?.evidence_refs || [],
    metadata,
  }
}

async function refreshAnalyticsSemanticTree(selectAssetId = null) {
  if (!projectId.value) return
  const nextTree = await buildAnalyticsSemanticTree(projectId.value)
  replaceTreeGroup('analyticsSemantics', nextTree)
  analyticsSemanticAssets.value = nextTree.flatMap(group => group.payload?.rows || [])
  if (selectAssetId) {
    const target = treeGroups.analyticsSemantics
      .flatMap(group => group.children || [])
      .find(node => String(node.payload?.id || '') === String(selectAssetId))
    if (target) {
      selectedTreeKey.value = target.key
      selectedTreeNode.value = target
      selectedWorkbenchResource.value = target
    }
  }
}

async function saveAnalyticsSemanticModal() {
  let payload
  try {
    payload = buildAnalyticsSemanticPayload()
  } catch (error) {
    message.warning(error.message)
    return
  }
  savingAnalyticsSemantic.value = true
  try {
    const response = analyticsSemanticModalMode.value === 'create'
      ? await api.analyticsSemantics.create(payload)
      : await api.analyticsSemantics.update(editingAnalyticsSemanticAsset.value.id, payload)
    const savedAsset = response?.data?.asset || response?.asset || {}
    showAnalyticsSemanticModal.value = false
    activeRailTab.value = 'analyticsSemantics'
    activeWorkbenchGraphView.value = 'analytics-semantics'
    await refreshAnalyticsSemanticTree(savedAsset.id)
    openRightContextPanel('detail')
    message.success(t('问数语义已保存'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.response?.data?.message || error.message || t('保存问数语义失败'))
  } finally {
    savingAnalyticsSemantic.value = false
  }
}

function confirmDeleteAnalyticsSemantic(asset = {}) {
  const payload = asset.payload || asset
  if (!payload?.id) {
    message.info(t('请选择一条可删除的问数语义'))
    return
  }
  Modal.confirm({
    title: t('删除问数语义'),
    content: t('确定删除「{0}」吗？', [payload.name || t('未命名语义')]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      await api.analyticsSemantics.delete(payload.id, projectId.value)
      await refreshAnalyticsSemanticTree()
      selectedWorkbenchResource.value = null
      selectedTreeNode.value = null
      selectedTreeKey.value = ''
      message.success(t('问数语义已删除'))
    },
  })
}

function resolveAnalyticsSemanticTypeFromNode(node = {}) {
  const data = resolveTreeSlotNode(node)
  return data.analyticsSemanticType
    || data.payload?.assetType
    || data.payload?.asset_type
    || data.assetType
    || ''
}

function resolveAnalyticsSemanticAssetFromNode(node = {}) {
  const data = resolveTreeSlotNode(node)
  return data.payload || data
}

function handleAnalyticsSemanticAction(action, node = {}) {
  if (action === 'extract') extractProjectAnalyticsSemantics()
  if (action === 'create') openCreateAnalyticsSemanticModal(resolveAnalyticsSemanticTypeFromNode(node) || 'term')
  if (action === 'edit') openEditAnalyticsSemanticModal(resolveAnalyticsSemanticAssetFromNode(node))
  if (action === 'delete') confirmDeleteAnalyticsSemantic(resolveAnalyticsSemanticAssetFromNode(node))
}

async function retryKnowledgeFlows() {
  knowledgeAssets.value = { ...knowledgeAssets.value, flowsFailed: undefined }
  await refreshKnowledgeTree()
}

async function refreshKnowledgeTree() {
  const pid = projectId.value
  if (!pid) return
  const isCurrentProject = () => projectId.value === pid
  const nodes = await buildKnowledgeTree(pid, currentOntologyId.value, { isCurrent: isCurrentProject })
  if (isCurrentProject()) replaceTreeGroup('knowledge', nodes)
}

async function handleKnowledgeExtractionStarted(payload = {}) {
  const data = payload?.data || payload || {}
  const jobId = Number(data?.job_id ?? data?.id) || null
  const isDocumentPipeline = String(data?.source_type || data?.source_kind || '') === 'document'
  // 触发 Harness 运行不能把异常抛给事件总线：入口弹框此时已经关闭，
  // 抛出去就只剩一个静默失败的入口，用户什么提示都看不到。
  const startRun = async () => {
    try {
      return await handleKnowledgeExtractionWorkbenchStart(payload, {
        aiRuntime: aiRuntimeStore,
        projectId: Number(projectId.value),
      })
    } catch (error) {
      console.error('Failed to trigger knowledge extraction run:', error)
      return false
    }
  }
  // 入口不再预建 job，文档任务只靠桥接会话判断（jobId 现在恒为空）
  if (isDocumentPipeline) {
    // 文档任务：把入口给出的「提取请求」作为会话首条消息发给 Harness。
    // 只切会话不发消息的话，会话永远是空会话——既不会有 Agent 干活，也会被
    // 会话列表过滤掉（列表只列有消息的会话），用户刷新后就找不到了。
    activeRailTab.value = 'knowledge'
    openAiConversationPanel()
    const started = await startRun()
    if (!started) {
      // 兜底：拿不到 triggerExecution 能力时至少切到桥接会话
      const conversationId = String(data?.conversation_id || '')
      if (conversationId) {
        try {
          await switchConversation(conversationId)
        } catch (error) {
          console.error('Failed to switch to knowledge extraction conversation:', error)
          createConversation()
        }
      } else {
        createConversation()
      }
      // 触发能力不可用时会话停在「没有消息」状态（会话列表里看不见），
      // 这里必须如实告知，不能报成功，否则又是一次「提示成功但刷新就没有」。
      message.warning(t('AI 对话未能启动，请手动在对话框中发送提取请求'))
    }
    // 成功路径不弹提示：triggerExecution 内部会 await 整轮流（sendWorkbenchMessage →
    // await streamConversationTurn），所以「已交给 AI 对话处理」这类提示实际是在整轮
    // 提取跑完之后才出现——用户看到的是一件已经做完的事，属滞后且有误导性的噪音
    // （现场反馈）。提取进度与结果都在 AI 对话里可见，不再重复提示。
    return
  }
  // 数据来源任务：与文档任务一样，把「提取请求」作为会话首条消息发给 Harness（自动发送）。
  // 用户拍板（2026-09-13）：不再停在「已填入对话框，请确认后发送」——只预填不发送同样是
  // 一条没有消息的桥接会话，而列表只列有消息的会话，用户没点发送就刷新，会话照样「消失」。
  activeRailTab.value = 'knowledge'
  openAiConversationPanel()
  const started = await startRun()
  if (!started) {
    // 兜底：拿不到 triggerExecution 能力时退回「切到桥接会话 + 预填」，由用户手动发送
    const conversationId = String(
      data?.conversation_id || data?.workbench_target?.conversation_id || ''
    )
    const executionContext = data?.execution_context || data?.workbench_target?.execution_context || {}
    if (conversationId) {
      try {
        await switchConversation(conversationId)
      } catch (error) {
        console.error('Failed to switch to knowledge extraction conversation:', error)
        createConversation()
      }
    } else {
      createConversation()
    }
    prefillDatasourceKnowledgeExtraction({
      datasourceId: Number(data?.datasource_id) || null,
      jobId,
      executionContext,
    })
    message.success(t('已填入 AI 对话框，请确认后发送'))
  }
  // 成功路径同样不弹提示：理由见上方文档任务分支（整轮跑完才提示＝滞后噪音）。
  await refreshKnowledgeTree()
}

function prefillDatasourceKnowledgeExtraction({ datasourceId = null, jobId = null, executionContext = {} } = {}) {
  const instruction = t('请从该数据来源提取知识：业务对象、关系、术语、规则与流程，并提取依据中明确表达的业务问题。')
  aiRuntimeStore.prefillWorkbenchInput(instruction, {
    ...executionContext,
    source: 'project_workbench.knowledge_extraction',
    module: 'knowledge_extraction',
    action: 'extract_knowledge',
    action_label: t('提取知识'),
    project_id: Number(projectId.value),
    datasource_id: Number(datasourceId) || null,
    job_id: Number(jobId) || null,
    params: {
      project_id: Number(projectId.value),
      datasource_id: Number(datasourceId) || null,
      job_id: Number(jobId) || null,
      ...(executionContext?.params || {}),
    },
  })
}

async function startKnowledgeExtractionFromDatasource(node = {}) {
  const data = resolveTreeSlotNode(node)
  const datasourceId = data.datasourceId || data.rawSource?.id || data.payload?.id
  if (!projectId.value || !datasourceId) {
    message.warning(t('请先选择可提取知识的数据来源'))
    return
  }
  try {
    const response = await api.knowledge.createExtractionJob({
      project_id: projectId.value,
      source_kind: 'datasource',
      datasource_id: datasourceId,
    })
    // 数据来源树行入口与「知识提取」入口弹框共用同一个处理器，保证同源入口行为一致
    // （都自动发送到 AI 对话）；各写一份实现必然漂移。
    await handleKnowledgeExtractionStarted(response)
  } catch (error) {
    console.error('Failed to start datasource knowledge extraction:', error)
    message.error(error?.message || t('启动知识提取失败'))
  }
}

function handleWorkbenchDatasourceRowAction(actionKey, node, action = {}) {
  const data = resolveTreeSlotNode(node)
  if (!data || action.disabled) return
  selectedWorkbenchResource.value = null
  selectedTreeKey.value = data.key
  selectedTreeNode.value = data
  handleDrawerAction({
    ...action,
    key: actionKey,
    sourceId: action.sourceId || data.datasourceId || data.rawSource?.id || data.payload?.id,
    sourceNode: data,
  })
}


function handleStructureMappingDraft(payload) {
  sourceFieldDropPayload.value = payload
  const draftTarget = {
    key: `mapping-draft-${Date.now()}`,
    type: 'field-mapping-draft',
    title: t('新建字段映射'),
    kind: '数据映射',
    summary: payload?.targetAttribute
      ? `${payload.sourceField?.tableName}.${payload.sourceField?.fieldName} -> ${payload.targetClass}.${payload.targetAttribute}`
      : `${payload.sourceField?.tableName}.${payload.sourceField?.fieldName} -> ${payload.targetClass}`,
    defaultDrawerTab: 'detail',
    payload,
  }
  editingWorkbenchTarget.value = draftTarget
  setWorkbenchResource(draftTarget)
  editDrawerOpen.value = true
}

function closeEditDrawer() {
  editDrawerOpen.value = false
  editingWorkbenchTarget.value = null
  attributeAiSuggestion.value = null
  attributeAiError.value = ''
}

function closeAttributeEditModal() {
  attributeEditModalOpen.value = false
  editingWorkbenchTarget.value = null
  attributeAiSuggestion.value = null
  attributeAiError.value = ''
}

function requestAttributeTypeChange(payload = {}) {
  const nextType = String(payload.toType || '').trim()
  if (!nextType || nextType === editAttributeForm.type) return
  const applyTypeChange = () => {
    editAttributeForm.type = nextType
    Object.assign(editAttributeContractForm, clearIncompatibleConstraints(editAttributeContractForm, nextType))
  }
  if (!payload.incompatibleFields?.length) {
    applyTypeChange()
    return
  }
  Modal.confirm({
    title: t('调整属性类型'),
    content: t('切换类型会清除 {0} 等不兼容约束。是否继续？', [payload.incompatibleFields.join('、')]),
    okText: t('继续切换'),
    cancelText: t('保留原类型'),
    onOk: applyTypeChange,
  })
}

async function requestAttributeAiSuggestion() {
  const target = editingWorkbenchTarget.value
  if (!target?.objectName || !target?.attributeName || !currentOntologyId.value) {
    message.warning(t('缺少本体属性上下文，无法请求 AI 建议'))
    return
  }
  const currentContract = buildAttributeContractPayload(editAttributeContractForm, editAttributeForm.type)
  const dataType = canonicalAttributeDataType(editAttributeForm.type)
  const startIndex = workbenchSectionItemCount(aiRuntimeStore.workbenchTurnSections)
  attributeAiSuggestion.value = null
  attributeAiError.value = ''
  attributeAiLoading.value = true
  openAiConversationPanel()
  try {
    const execution = await aiRuntimeStore.triggerExecution({
      projectId: projectId.value,
      conversationId: activeConversationId.value,
      module: 'project_workbench',
      source: 'project_workbench.ontology_attribute_contract',
      action: 'ontology_attribute_contract_suggestion',
      actionLabel: t('生成属性约束建议'),
      instruction: [
        t('请为本体属性“{0}”提出约束与样例生成策略建议。', [`${target.objectName}.${target.attributeName}`]),
        t('只返回有依据支持的建议，必须逐项说明当前值、建议值、依据和待确认原因；不得直接修改本体事实。'),
        t('不得臆造阈值、枚举或正则；依据不足的字段保持未建议。'),
      ].join('\n'),
      params: {
        project_id: projectId.value,
        ontology_id: currentOntologyId.value,
        entity_key: target.objectName,
        attribute_key: target.attributeName,
        data_type: dataType,
        required: currentContract.required,
        constraint_spec: currentContract.constraint_spec,
        generation_spec: currentContract.generation_spec,
        current_contract: currentContract,
        evidence_refs: target.payload?.source_field_refs || {},
      },
      executionContext: buildProjectWideAiExecutionContext(activeWorkbenchPageContext.value, {
        source: 'project_workbench.ontology_attribute_contract',
        module: 'project_workbench',
        action: 'ontology_attribute_contract_suggestion',
        project_id: projectId.value,
        ontology_id: currentOntologyId.value,
        ontology_entity_key: target.objectName,
        ontology_attribute_key: target.attributeName,
        ontology_attribute_data_type: dataType,
        evidence_refs: target.payload?.source_field_refs || {},
      }),
    })
    const sourceMessageId = String(execution?.message?.message_id || '').trim()
    const conversationId = String(execution?.conversation?.conversation_id || '').trim()
    let replayed = null
    if (sourceMessageId && conversationId) {
      replayed = await aiRuntimeStore.replayWorkbenchRuntimeEvents(
        conversationId,
        0,
        sourceMessageId,
        { replaceExisting: true },
      ).catch(() => null)
    }
    await nextTick()
    const result = sourceMessageId
      ? extractHarnessToolResultForMessage(replayed?.items || [], 'validate_ontology_attribute_contract', sourceMessageId)
        || await waitForHarnessToolResult(
          () => aiRuntimeStore.workbenchTurnSections,
          'validate_ontology_attribute_contract',
          sourceMessageId,
        )
      : extractHarnessToolResult(
        aiRuntimeStore.workbenchTurnSections,
        'validate_ontology_attribute_contract',
        startIndex,
      )
    if (!result) throw new Error(t('AI 未返回可用的属性设置建议'))
    attributeAiSuggestion.value = normalizeAttributeContractSuggestionResult(result, {
      ontologyId: currentOntologyId.value,
      entityKey: target.objectName,
      attributeKey: target.attributeName,
      dataType,
    })
    attributeAiError.value = ''
    message.success(t('AI 属性设置建议已生成，可确认后保存属性'))
  } catch (error) {
    attributeAiError.value = error?.response?.data?.detail || error?.message || t('暂时无法生成设置建议，请稍后重试')
    message.error(t('AI 属性设置建议生成失败：{0}', [attributeAiError.value]))
  } finally {
    attributeAiLoading.value = false
  }
}

function applyAttributeAiSuggestion(value = {}) {
  Object.assign(editAttributeContractForm, value)
  attributeAiSuggestion.value = null
  attributeAiError.value = ''
}

async function saveEditDrawer() {
  const target = editingWorkbenchTarget.value
  if (target?.type === 'field-mapping-draft') {
    if (!projectId.value || !currentOntologyId.value) {
      message.warning(t('缺少项目或本体模型，无法保存字段映射'))
      return
    }
    try {
      await saveManualFieldMappingDraft({
        projectId: projectId.value,
        ontologyId: currentOntologyId.value,
        draft: sourceFieldDropPayload.value || target.payload || {},
        existingMappings: fieldMappingDefinitions.value,
        saveMappingDefinitions: api.ontology.saveMappingDefinitions,
        loadMappingDefinitions: loadFieldMappingDefinitions,
      })
      editDrawerOpen.value = false
      editingWorkbenchTarget.value = null
      sourceFieldDropPayload.value = null
      message.success(t('字段映射已保存'))
    } catch (error) {
      console.error('Failed to save manual field mapping draft:', error)
      const detail = error?.response?.data?.detail
      const errorText = typeof detail === 'object'
        ? detail.message
        : (detail || error?.response?.data?.message || error?.message)
      message.error(errorText || t('字段映射保存失败'))
    }
    return
  }
  if (target?.type === 'ontology-attribute') {
    const success = await persistAttributeEdit(target)
    if (success) {
      editDrawerOpen.value = false
      editingWorkbenchTarget.value = null
    }
    return
  }
  editDrawerOpen.value = false
  editingWorkbenchTarget.value = null
}

/**
 * 属性弹框里改过的**对象身份**先落库（A 案第 2 步）。
 *
 * 为什么必须单独一步：身份属于对象，走 `PUT /classes/{class_name}`；属性走 `PUT .../attributes/{name}`。
 * 两个接口，所以"保存"是一次串行两次提交 —— 身份失败就**不要再动属性**（否则用户以为存了、其实身份丢了），
 * 返回 false 让调用方保持弹框打开、改动留在界面上。
 *
 * 幂等：只有身份真的改过才写（`attributeIdentityBaseline` 是装载时记的快照），避免"只改中文名"也白写一次对象。
 * 后端 PUT 是整段覆盖 ⇒ payload 由 `buildClassUpdatePayloadOf` 统一拼（把对象原有别名/描述一起带上）。
 */
async function persistAttributeIdentity(target = {}) {
  if (!attributeIdentityBaseline.value) return true
  if (attributeIdentitySnapshot() === attributeIdentityBaseline.value) return true
  const pid = Number(projectId.value)
  const oid = Number(currentOntologyId.value)
  const className = String(target.objectName || attributeIdentityForm.class_name || '').trim()
  if (!pid || !oid || !className) return true
  const cls = (ontologyClasses.value || []).find(item => ontologyClassMatches(item, className)) || {}
  try {
    // silentError：这一步的报错在下面自己说（要说清"属性未改动"），别再叠一条同样的提示
    await api.ontology.updateClass(pid, oid, className, buildClassUpdatePayloadOf(cls, attributeIdentityForm), { silentError: true })
    attributeIdentityBaseline.value = attributeIdentitySnapshot()
    return true
  } catch (error) {
    if (error?.code === 'identity_edit_cancelled') return false
    const detail = error?.response?.data?.detail
    message.error(detail?.message || detail || error?.message || t('对象身份保存失败，属性未改动'))
    return false
  }
}

async function persistAttributeEdit(target = {}) {
  const contractErrors = validateAttributeContractForm(editAttributeContractForm, editAttributeForm.type)
  if (contractErrors.length) {
    message.error(contractErrors.join('；'))
    return false
  }
  const attributePayload = buildWorkbenchAttributePayload(editAttributeForm, editAttributeContractForm)
  if (target.create) {
    const success = await createAttribute(target.objectName, attributePayload)
    if (success) {
      await loadWorkbenchResources()
    }
    return success
  }
  // 先身份（对象接口）、再属性（属性接口）；身份没落库就停在这里，不静默丢改动
  const identitySaved = await persistAttributeIdentity(target)
  if (!identitySaved) return false
  const result = await updateAttribute(target.objectName, target.attributeName, attributePayload)
  if (result) {
    await loadWorkbenchResources()
    const invalidated = Number(result.invalidatedRuleVersions || 0)
    const autoMapped = Number(result.autoMappingCount || 0)
    if (invalidated > 0) {
      // 有真实影响（类型变更使映射规则失效）→ 弹「局部更新」确认框，让用户决定是否立即让 AI 重生成
      offerAttributeRuleRegeneration(target.objectName, target.attributeName, invalidated)
    } else if (autoMapped > 0) {
      message.success(t('属性已保存，已自动更新 {0} 条字段映射', [autoMapped]))
    } else {
      message.success(t('属性已保存'))
    }
  }
  return Boolean(result)
}

/**
 * 属性类型变更使映射规则失效后的「局部更新」确认框：有真实影响才弹。
 * 用户确认后走 Harness（mapping_rule_design + bulk_generate_mapping_rules）定向重生成，
 * 不做全量重跑；稍后处理则这些失效规则仍留在治理待办里可随时处理。
 */
function offerAttributeRuleRegeneration(objectName = '', attributeName = '', invalidatedCount = 0) {
  if (!objectName || !attributeName || invalidatedCount <= 0) return
  const target = `${objectName}.${attributeName}`
  Modal.confirm({
    title: t('映射规则需要更新'),
    content: t('「{0}」的类型已变更，{1} 条映射规则已失效（目标类型漂移）。是否立即让 AI 重新生成这些规则？', [target, invalidatedCount]),
    okText: t('立即让 AI 处理'),
    cancelText: t('稍后去治理待办'),
    onOk() {
      handleOntologyIssueAiHandle([{
        issueKey: `attribute_type_change:${target}`,
        issueKind: 'mapping_ir_target_type_stale',
        category: '映射规则',
        tone: 'error',
        title: t('「{0}」类型变更导致映射规则失效', [target]),
        problem: t('本体属性「{0}」的类型已变更，{1} 条映射规则已失效，需要重新生成并通过样例试跑。', [target, invalidatedCount]),
        action: `重新生成「${target}」的映射规则并完成样例试跑。`,
        location: target,
      }])
    },
  })
}

// 属性弹框的「字段映射」区没有独立保存按钮：属性保存成功后，把该区暂存的映射定义一并提交。
// 走的是与手动建模工作台相同的接口（后端保存后自动编译规则 +样例试跑）。
async function saveStagedAttributeFieldMappings(definitions = []) {
  const rows = Array.isArray(definitions) ? definitions.filter(Boolean) : []
  const pid = projectId.value
  const oid = currentOntologyId.value
  if (!rows.length || !pid || !oid) return false
  try {
    await api.ontology.saveMappingDefinitions(pid, oid, { mapping_definitions: rows })
    message.success(t('已保存 {0} 条字段映射，规则已自动编译', [rows.length]))
    await handleAttributeFieldMappingSaved()
    return true
  } catch (error) {
    const detail = error?.response?.data?.detail
    message.error(detail?.message || detail || error?.message || t('字段映射保存失败'))
    return false
  }
}

/**
 * 属性弹框的「对象身份」页点「校验身份样本」：走与对象弹框同一条对象身份校验接口，
 * 结果回填 `identity_validation`（面板据此显示唯一率/空值率/问题）。校验只是依据，不阻断保存。
 */
async function handleAttributeIdentityValidate(payload = {}) {
  const className = String(editingWorkbenchTarget.value?.objectName || attributeIdentityForm.class_name || '').trim()
  const pid = Number(projectId.value)
  const oid = Number(currentOntologyId.value)
  if (!pid || !oid || !className) return
  try {
    const response = await api.ontology.validateClassIdentityRule(pid, oid, className, payload, { silentError: true })
    const body = response?.data || response || {}
    attributeIdentityForm.identity_validation = body
    if (body?.identity_rule && typeof body.identity_rule === 'object') {
      attributeIdentityForm.identity_rule = body.identity_rule
    }
    if (body?.passed === false) {
      // 问题**全文**常驻在面板右侧说明列里（用户 2026-10-14：这种长提示放 toast 看不清也留不住），
      // 这里只留一句指路，别把 200 多字塞进 toast
      message.warning(t('身份样本校验未通过：看右侧说明'))
    } else {
      message.success(t('身份样本校验通过'))
    }
  } catch (error) {
    const text = error?.response?.data?.detail?.message
      || error?.response?.data?.detail
      || error?.message
      || t('身份样本校验失败')
    attributeIdentityForm.identity_validation = { status: 'unavailable', issues: [{ message: text }] }
    message.error(text)
  }
}

function removeConflictingIdentityMapping(mappingKey) {
  const key = String(mappingKey || '').trim()
  if (!key) return
  Modal.confirm({
    title: t('移除系统唯一标识的冲突映射'),
    content: t('只删除这条手工映射及其执行规则，不删除属性、对象或业务数据。系统唯一标识仍由对象身份规则生成；原始业务编号可映射到独立业务属性。'),
    okText: t('移除冲突映射'), cancelText: t('取消'),
    onOk: async () => {
      await api.ontology.deleteMappingDefinition(projectId.value, currentOntologyId.value, key, { reason: '人工解除系统唯一标识的竞争写入' })
      await handleAttributeFieldMappingSaved()
      await loadWorkbenchResources()
      message.success(t('冲突映射已移除；请在对象的数据来源与身份中确认配置'))
    },
  })
}

async function saveAttributeEditModal(payload = {}) {
  const target = editingWorkbenchTarget.value
  if (target?.type !== 'ontology-attribute') {
    closeAttributeEditModal()
    return
  }
  // ⚠️ 记下"这次是新增"：新增成功后**不关弹框**，而是切到刚建好的那条（见下）——
  // 用户 2026-10-13："新建属性点击后，是否应该仍然显示新增属性按钮？否则岂不是成了一次性功能？"
  const wasCreating = Boolean(target.create)
  const createdName = String(editAttributeForm.name || '').trim()
  const success = await persistAttributeEdit(target)
  if (success) {
    if (attributeEditorWritePolicy(target.payload || {}).allowFieldMapping) {
      await saveStagedAttributeFieldMappings(payload?.fieldMappingDefinitions)
    }
    if (!wasCreating) {
      closeAttributeEditModal()
      return
    }
    // 新增成功：留在弹框里、切到刚建好的属性 ⇒ 可以接着加下一个（不用关掉再从头找入口）
    const created = attributeNavRowsOf(target.objectName || '')
      .find(item => String(item.key) === createdName)
    if (created) {
      message.success(t('已新增属性「{0}」；可以接着加下一个', [created.label || createdName]))
      openAttributeEditorForNav(target.objectName || '', created.key)
      return
    }
    closeAttributeEditModal()
  }
}

// 属性弹框里保存字段映射后：重新拉映射定义，让属性列表 / 左侧对象树同一时间刷新
async function handleAttributeFieldMappingSaved() {
  const pid = projectId.value
  const oid = currentOntologyId.value
  if (!pid || !oid) return
  await loadFieldMappingDefinitions(pid, oid)
  await loadGovernanceTodos({ force: true }).catch(() => null)
}

function toggleIconButton(panel) {
  if (panel === 'right') {
    aiCollapsed.value = !aiCollapsed.value
  }
}

function toggleAiPanelPosition() {
  aiPanelPosition.value = aiPanelPosition.value === 'right' ? 'left' : 'right'
}

function updateLeftPanelState(action) {
  Object.assign(leftPanelState, transitionLeftPanelState(leftPanelState, action))
}

function toggleLeftResourcePane() {
  updateLeftPanelState('toggle-resource-pane')
}

function openRightContextPanel(tab = 'detail') {
  // 知识资产分类详情没有实际内容，任何入口都不再弹出该右侧浮框
  if (selectedNodeType.value === 'knowledge-group') {
    resourcePanelOpen.value = false
    return
  }
  const keys = effectiveInspectorTabKeys.value
  inspectorTab.value = keys.includes(tab) ? tab : (keys[0] || 'detail')
  resourcePanelOpen.value = true
}

function openRightPanelTab(mode) {
  if (mode === 'inspector') {
    openRightContextPanel(inspectorTab.value)
    return
  }
  rightPanelMode.value = mode
  aiCollapsed.value = false
}

function closeResourceDetailPanel() {
  resourcePanelOpen.value = false
}

function openAiConversationPanel() {
  // 图谱占满页面时左侧会话被壳层隐藏；只改历史面板 ref 不会让预填消息可见。
  if (workbenchLayoutStore.rightMaximized) workbenchLayoutStore.toggleRightMaximized(false)
  resourcePanelOpen.value = false
  rightPanelMode.value = 'ai'
  aiCollapsed.value = false
}

// ── 流程画布编辑模式：进入时收起左右侧栏给画布留空间，退出时还原 ──
// 只保存进入编辑前的一次快照；编辑期间用户手动展开的面板在退出时仍还原到进入前的状态
const flowEditSidebarSnapshot = ref(null)

function handleFlowEditModeChange(editing) {
  if (editing) {
    if (!flowEditSidebarSnapshot.value) {
      flowEditSidebarSnapshot.value = {
        aiCollapsed: aiCollapsed.value,
        resourcePanelOpen: resourcePanelOpen.value,
        navigationCompact: leftPanelState.navigationCompact,
        resourcePaneVisible: leftPanelState.resourcePaneVisible,
      }
    }
    aiCollapsed.value = true
    resourcePanelOpen.value = false
    leftPanelState.navigationCompact = true
    leftPanelState.resourcePaneVisible = false
    return
  }
  const snapshot = flowEditSidebarSnapshot.value
  flowEditSidebarSnapshot.value = null
  if (!snapshot) return
  aiCollapsed.value = snapshot.aiCollapsed
  resourcePanelOpen.value = snapshot.resourcePanelOpen
  leftPanelState.navigationCompact = snapshot.navigationCompact
  leftPanelState.resourcePaneVisible = snapshot.resourcePaneVisible
}

function buildRelationAnalysisInstruction(payload = {}) {
  const fromClass = String(payload.from_class || t('源对象')).trim()
  const toClass = String(payload.to_class || t('目标对象')).trim()
  const alias = String(payload.edge_alias || '').trim()
  const rule = payload.relationship_rule && typeof payload.relationship_rule === 'object' ? payload.relationship_rule : {}
  const rows = Array.isArray(rule.join_rows) ? rule.join_rows : []
  const joinText = rows
    .filter(row => row?.from_table && row?.from_field && row?.to_table && row?.to_field)
    .map(row => `${row.from_table}.${row.from_field} = ${row.to_table}.${row.to_field}`)
    .join(' AND ')
  const parts = [
    t('请评估这条本体关系：{0} → {1}{2}。', [fromClass, toClass, alias ? `（${alias}）` : '']),
    t('请检查语义是否成立、方向与谓词是否自然、基数是否合理、是否存在弱语义或重复路径，'),
    t('并核对来源数据生成规则与依据缺口。先做只读评估并给出修改建议，不要直接写入模型。'),
  ]
  const definition = payload.relationship_definition
  if (definition?.version === 'object-relationship/v1') {
    parts.push(t('当前对象关系定义：{0}。', [JSON.stringify(definition)]))
  } else if (joinText) parts.push(t('当前连接条件：{0}。', [joinText]))
  return parts.join('')
}

function handleRelationAnalyzeAi(payload = {}) {
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(buildRelationAnalysisInstruction(payload), {
    source: 'project_workbench.relation_modal',
    module: 'ontology_modeling',
    action: 'relationship_modeling',
    modeling_focus: 'relationship_modeling',
    evaluation_target: 'formal_ontology_relationship',
    entry_event: 'relation_modal.analyze_relation',
    relation_context: payload && typeof payload === 'object' ? payload : {},
    project_id: projectId.value,
    ontology_id: currentOntologyId.value,
  })
}

function handleInspectorTabUpdate(value) {
  inspectorTab.value = effectiveInspectorTabKeys.value.includes(value)
    ? value
    : (effectiveInspectorTabKeys.value[0] || 'detail')
}

async function openGovernanceModal(tabKey = 'versions') {
  if (tabKey === 'questions') {
    switchRailTab('questions')
    return
  }
  const normalizedTab = ['working', 'candidates', 'published', 'decision-trace'].includes(tabKey) ? tabKey : 'working'
  // 打开弹框（而非切 TAB）时清空会话级缓存：工作台初始化预加载（后台任务里的
  // fetchWorkbenchVersionHistoryCached）已把缓存置为「已加载」，若打开时不清，
  // 发布/撤回等写操作之后打开弹框会命中旧缓存，导致「待提交版本」看不到最新候选。
  // 用户 2026-10-10：判据从「版本弹框是否开着」改成「宿主弹框是否开着」——现在版本是它的一个 TAB。
  if (!governanceTodoCenterOpen.value) {
    workbenchVersionHistoryCacheKey = ''
    workbenchVersionHistoryInflight = null
    workbenchChangesCacheKey = ''
    workbenchChangesInflight = null
  }
  governanceTab.value = normalizedTab
  // 打开宿主并落到「版本与发布」TAB（这就是原来那个独立弹框的位置）
  governanceTopTab.value = 'version'
  governanceTodoCenterOpen.value = true
  // 2026-11-06：版本 TAB 里的「发布检查」与顶部 TAB 共用同一份数据，打开时就确保已加载；
  // 失败不阻塞版本历史展示（列表内会显示 loading/错误，可手动刷新）。
  void loadGovernanceTodos().catch(() => null)
  try {
    if (normalizedTab === 'decision-trace') {
      await loadModelingDecisionTrace()
      return
    }
    // 同一弹框会话内版本历史只加载一次，切 TAB 走缓存即时展示
    await fetchWorkbenchVersionHistoryCached()
  } catch {
    // The modal renders the lifecycle error and keeps its retry action available.
  }
}

/** 用户 2026-10-10：顶级 TAB 切换（宿主内「发布检查 / 版本与发布」）。
 *  切到版本 TAB 时复用 openGovernanceModal 的加载与缓存口径（弹框已开着 → 不清缓存）。 */
function handleGovernanceTopTabChange(tab) {
  const next = tab === 'version' ? 'version' : 'check'
  if (next === governanceTopTab.value) return
  if (next === 'check') {
    governanceTopTab.value = 'check'
    return
  }
  void openGovernanceModal(governanceTab.value || 'working')
}

async function loadModelingDecisionTrace() {
  const pid = Number(projectId.value || 0)
  const ontologyId = Number(currentOntologyId.value || 0)
  if (!pid || !ontologyId) {
    modelingDecisionTrace.value = null
    modelingDecisionTraceError.value = t('当前项目还没有可用本体。')
    return
  }
  modelingDecisionTraceLoading.value = true
  modelingDecisionTraceError.value = ''
  try {
    const response = await api.ontology.getModelingDecisionTrace(ontologyId, pid)
    modelingDecisionTrace.value = response?.data || response || null
  } catch (error) {
    console.error('Failed to load modeling decision trace:', error)
    modelingDecisionTraceError.value = error?.message || t('建模决策留痕加载失败')
  } finally {
    modelingDecisionTraceLoading.value = false
  }
}

function findWorkbenchReleaseCandidate(candidateId) {
  const id = Number(candidateId || 0)
  return (workbenchReleaseCandidates.value || []).find(item => Number(item?.id) === id) || null
}

async function retryGovernanceModal() {
  try {
    if (governanceTab.value === 'decision-trace') {
      await loadModelingDecisionTrace()
      return
    }
    await fetchWorkbenchVersionHistoryCached({ force: true })
  } catch {
    // The modal keeps the latest error visible.
  }
}

async function resolveCandidateValidationBinding(candidate) {
  const target = candidate?.id ? candidate : findWorkbenchReleaseCandidate(candidate)
  if (!target?.id) throw new Error(t('未找到待提交版本'))
  if (target.validation_status !== 'completed') throw new Error(t('发布检查尚未完成'))
  let snapshot = Number(workbenchActiveValidationSnapshot.value?.id) === Number(target.active_validation_snapshot_id)
    ? workbenchActiveValidationSnapshot.value
    : null
  if (!snapshot) {
    await loadWorkbenchValidationReport(target.id, target)
    snapshot = workbenchActiveValidationSnapshot.value
  }
  const snapshotId = Number(snapshot?.id || 0)
  const snapshotHash = String(snapshot?.snapshot_hash || '').trim()
  if (snapshot?.status !== 'completed' || snapshotId !== Number(target.active_validation_snapshot_id)) {
    throw new Error(t('当前版本缺少已完成的检查结果，请刷新版本后重试'))
  }
  if (!snapshotId || !snapshotHash) throw new Error(t('当前待提交版本缺少可用检查结果，请先重新执行检查'))
  return {
    validation_snapshot_id: snapshotId,
    validation_snapshot_hash: snapshotHash,
    ...(target.waiver_decision_id ? { waiver_decision_id: Number(target.waiver_decision_id) } : {}),
  }
}

async function openReleaseWaiverModal({ candidate = null } = {}) {
  const target = candidate?.id ? candidate : selectedValidationCandidate.value || findWorkbenchReleaseCandidate(candidate)
  if (!target?.id) {
    message.warning(t('未找到待提交版本，无法记录风险豁免'))
    return
  }
  selectedValidationCandidate.value = target
  if (Number(workbenchActiveValidationSnapshot.value?.id) !== Number(target.active_validation_snapshot_id)) {
    await loadWorkbenchValidationReport(target.id, target)
  }
  if (
    Number(workbenchActiveValidationSnapshot.value?.id) !== Number(target.active_validation_snapshot_id)
    || !String(workbenchActiveValidationSnapshot.value?.snapshot_hash || '').trim()
  ) {
    message.error(workbenchValidationError.value || t('检查结果读取失败，请重新执行发布检查后再记录'))
    return
  }
  waiverModalOpen.value = true
}

async function handleValidationWaiverSubmit(payload = {}) {
  const candidate = selectedValidationCandidate.value
  if (!candidate?.id || validationWaiverSubmitting.value) return
  validationWaiverSubmitting.value = true
  try {
    await createWorkbenchReleaseWaiver(candidate.id, payload)
    message.success(t('风险豁免已记录'))
    waiverModalOpen.value = false
    await fetchWorkbenchVersionHistory().catch(() => null)
  } catch (error) {
    message.error(error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('风险豁免记录失败'))
  } finally {
    validationWaiverSubmitting.value = false
  }
}

function handleValidationFindingLocate(finding = {}) {
  // 没有可用页面定位信息的问题不再提供“定位”按钮；这里保留守卫避免程序化调用误触发
  if (!hasLocatableValidationFindingTarget(finding)) {
    message.info(t('当前问题没有可用的页面定位信息，请按处理建议修复后重新检查'))
    return
  }
  const target = {
    ...(finding.target_ref && typeof finding.target_ref === 'object' ? finding.target_ref : {}),
    ...(finding.action_payload && typeof finding.action_payload === 'object' ? finding.action_payload : {}),
  }
  const actionKey = String(finding.action_key || '').toLowerCase()
  const targetType = String(target.target_type || target.targetType || '').toLowerCase()
  const className = target.class_name || target.className || target.entity_key || target.entityKey || ''
  const attributeName = target.attribute_name || target.attributeName || target.attr_key || ''
  governanceTodoCenterOpen.value = false
  if (actionKey.includes('target') || actionKey.includes('sync') || actionKey.includes('publication') || targetType === 'target') {
    openDataSyncPluginPage()
    return
  }
  if (actionKey.includes('preview') || actionKey.includes('sample') || targetType === 'preview' || targetType === 'sample') {
    openOntologyDataPreview()
    return
  }
  if (actionKey.includes('mapping') || actionKey.includes('rule') || targetType === 'mapping' || targetType === 'mapping_rule') {
    // 映射规则画布已删除（用户 2026-11-25）：定位到对应本体属性并打开详情浮框。
    const node = className && attributeName ? findOntologyAttributeTreeNode(className, attributeName) : null
    if (node) {
      selectTreeNode(node)
      return
    }
    message.info(t('该问题没有可直接定位的本体属性，请按处理建议修复'))
    return
  }
  if (['object', 'attribute', 'relation', 'relationship'].includes(targetType)) {
    handleOpenKnowledgeOntologyTarget({
      targetType,
      targetKey: attributeName ? `${className}.${attributeName}` : className || target.target_key || target.key || '',
      className,
      attributeName,
    })
    return
  }
  if (className) {
    handleOpenKnowledgeOntologyTarget({
      targetType: attributeName ? 'attribute' : 'object',
      targetKey: attributeName ? `${className}.${attributeName}` : className,
      className,
      attributeName,
    })
  }
}

async function handleValidationFindingAi(finding = {}) {
  const presentation = finding && typeof finding === 'object' ? finding : {}
  const title = String(presentation.title || finding.check_key || t('发布检查问题'))
  const fact = String(presentation.fact || presentation.detail || finding.message || '')
  const recommendation = String(presentation.recommendation || finding.recommendation || '')
  const instruction = [
    finding.candidate_id ? t('请处理候选版本 {0} 的检查项，完成后重新检查该候选。', [finding.candidate_id]) : '',
    t('发布检查发现一个问题：{0}。', [title]),
    fact ? t('问题事实：{0}', [fact]) : '',
    recommendation ? t('平台建议：{0}', [recommendation]) : '',
    t('请分析成因并给出可执行的处理方案；能用现有工具直接修复的请执行，需要我先确认的业务取舍请明确列出。'),
  ].filter(Boolean).join('\n')
  const params = {
    action_label: t('处理发布检查问题'),
    ontology_id: currentOntologyId.value,
    candidate_id: finding.candidate_id,
    validation_snapshot_id: finding.snapshot_id,
    finding: {
      check_key: finding.check_key || '',
      action_key: finding.action_key || '',
      title,
      fact,
      recommendation,
      target_ref: finding.target_ref && typeof finding.target_ref === 'object' ? finding.target_ref : {},
    },
  }
  await aiRuntimeStore.triggerExecution({
    module: 'ontology_modeling',
    action: 'review_release_finding',
    actionLabel: t('处理发布检查问题'),
    instruction,
    params,
    executionContext: {
      source: 'project_workbench.release_validation',
      module: 'ontology_modeling',
      action: 'review_release_finding',
      action_label: t('处理发布检查问题'),
      project_id: projectId.value,
      ontology_id: currentOntologyId.value,
      params,
    },
    projectId: projectId.value,
    autoOpen: true,
  })
}

const createVersionDialog = ref({
  visible: false,
  version: '',
  description: '',
  submitting: false,
})

async function createReleaseCandidateFromWorkingCopy() {
  if (!governancePermissions.value.canEdit) {
    message.warning(t('当前账号没有创建待提交版本的权限'))
    return
  }
  createVersionDialog.value = {
    visible: true,
    version: suggestedNextVersion(),
    description: '',
    submitting: false,
  }
}

// 版本号规则的唯一事实源在后端（`lifecycle-summary.suggested_next_version`）：页面不再自己
// 算一套，避免两处漂移；拿不到时留空，由创建接口在服务端补算。
function suggestedNextVersion() {
  return String(workbenchLifecycleSummary.value?.suggested_next_version || '').trim()
}

async function confirmCreateReleaseCandidate() {
  const { version, description } = createVersionDialog.value
  createVersionDialog.value.submitting = true
  try {
    const trimmed = String(description || '').trim()
    const success = await createWorkbenchReleaseCandidate({
      version,
      description: trimmed || undefined,
    })
    if (!success) return
    createVersionDialog.value.visible = false
    governanceTab.value = 'candidates'
    await fetchWorkbenchVersionHistory()
  } finally {
    createVersionDialog.value.submitting = false
  }
}

// ── 首个正式版本：发布就绪且从未发布过 → 主动弹一次轻量发布弹框 ──────────────
// 口径：本体治理待办进入「可发布」（无阻断且规则/编译产物齐全）且项目还没有任何
// 已发布版本时，主动请用户发布；确认即一次完成「创建待提交版本 → 确认 → 发布」，
// 不再让用户回到待提交版本列表点第二次。弹过一次（发布或稍后）就不再打扰，
// 后续发布入口仍在「本体治理待办 → 发布本体版本」/项目产物版本治理。
const firstPublishModalOpen = ref(false)
const firstPublishVersion = ref('')
const firstPublishSubmitting = ref(false)
const firstPublishPreparing = ref(false)
const firstPublishPrepareError = ref('')
let firstPublishPrepareRequest = 0
const firstPublishPublishedVersion = ref('')
const publishedDelivery = ref(null)

async function loadPublishedDestinations(pid, candidate) {
  if (!candidate?.identity_generation) return
  const delivery = { id: candidate.id, items: [], loading: true }
  publishedDelivery.value = delivery
  try {
    const result = await api.ontology.getReleaseDestinations(pid, candidate.id)
    if (pid === projectId.value && publishedDelivery.value?.id === candidate.id) {
      publishedDelivery.value = { ...delivery, loading: false, items: (result?.data || result)?.items || [] }
    }
  } catch (error) {
    if (pid === projectId.value && publishedDelivery.value?.id === candidate.id) {
      publishedDelivery.value = { ...delivery, loading: false, error: error?.message || '目标状态读取失败' }
    }
  }
}

async function initializePublishedTarget(item) {
  const candidate = publishedDelivery.value?.id
  if (!candidate || item.loading) return
  item.loading = true
  try {
    const response = await api.ontology.initializeReleaseDestination(projectId.value, candidate, item.target_id, item.fingerprint)
    item.batchId = (response?.data || response).batch_id
  } catch (error) {
    message.error(error?.message || '目标初始化提交失败')
  } finally { item.loading = false }
}

const firstPublishBlockedHint = ref('')
// 'waiver'（可豁免，去版本治理记录豁免）| 'fix'（必须修复，去本体治理待办处理问题）
const firstPublishBlockedKind = ref('waiver')
// 直接复用的待提交版本（已通过检查或已记录豁免）
const firstPublishRequest = ref(null)

// 「可一键发布」的待提交版本：待确认/已确认且检查通过（含已记录豁免）。
// 存在它时不该再新建候选，也不该把用户挡回「版本与变更」里点第二次。
function readyPendingReleaseCandidate() {
  const item = pendingCandidate.value
  return item && ['pending_confirmation', 'approved'].includes(String(item.status || '').toLowerCase())
    && releaseCheckPhase(item) === 'passed' ? item : null
}

const pendingCandidateReady = computed(() => Boolean(readyPendingReleaseCandidate()))
// Poll only while a visible dialog is showing a genuinely running candidate; never publish in a poll.
watch(() => [projectId.value, currentOntologyId.value, pendingCandidate.value?.id, pendingCandidatePhase.value,
  governanceTodoCenterOpen.value],
  ([pid, oid, id, phase, visible], _, onCleanup) => {
    if (!visible || !id || !pid || !oid || phase !== 'running') return
    let disposed = false, timer
    const refresh = async () => {
      await refreshWorkbenchCandidates().catch(() => null)
      if (!disposed) timer = setTimeout(refresh, 8000)
    }
    timer = setTimeout(refresh, 8000)
    onCleanup(() => { disposed = true; clearTimeout(timer) })
  })
function closeFirstPublishModal(open) {
  if (firstPublishSubmitting.value) return
  const wasOpen = firstPublishModalOpen.value
  firstPublishModalOpen.value = Boolean(open)
  if (!open) {
    firstPublishPrepareRequest += 1
    firstPublishPreparing.value = false
    firstPublishPrepareError.value = ''
    // 只在用户确实关闭时记录“稍后发布”。程序化状态变化不能误写一次性标记，
    // 否则首次打开过程中的任何过渡都可能让入口看起来失效。
    if (wasOpen && !firstPublishPublishedVersion.value) {
      markFirstPublishPromptHandled(projectId.value, 'dismissed')
    }
  }
}

// 发布检查要求先记录风险豁免（可豁免缺陷）时的统一引导：豁免是治理决策，
// 不能替用户拍板；去版本治理处理完再回来一次点击发布。
// 注意区分「可豁免」与「必须修复」：后端 confirm 只报 waiver_required，而真正
// 不可豁免的问题去记录豁免会被拒（release_finding_not_waivable），引导必须分开。
function markFirstPublishBlocked(candidate, phase, findings = []) {
  const prefix = candidate?.id ? t('待提交版本 #{0}：', [candidate.id]) : ''
  const labels = mustFixFindings(findings).slice(0, 3)
    .map(item => item.actual_result?.message || item.recommendation || item.category).filter(Boolean)
  firstPublishBlockedKind.value = phase === 'blocked' ? 'fix' : phase === 'waiver' ? 'waiver' : 'inspect'
  firstPublishBlockedHint.value = `${prefix}${t(phaseLabels[phase] || phaseLabels.unknown)}${labels.join('；')}`
}

function goToGovernanceFromFirstPublish() {
  firstPublishModalOpen.value = false
  markFirstPublishPromptHandled(projectId.value, 'dismissed')
  if (firstPublishBlockedKind.value === 'fix') {
    openGovernanceTodoCenter()
    return
  }
  openGovernanceModal('candidates')
}

async function confirmFirstPublish({ description, saveForLater = false } = {}) {
  if (firstPublishPreparing.value || firstPublishPrepareError.value || firstPublishSubmitting.value) return
  const pid = projectId.value, oid = currentOntologyId.value
  const version = firstPublishVersion.value, notes = String(description || '').trim()
  if (!version || !notes) return
  if (!saveForLater && !(await confirmWhileProjectAiActive('publish'))) return
  if (!firstPublishModalOpen.value || firstPublishSubmitting.value || pid !== projectId.value || oid !== currentOntologyId.value) return
  firstPublishSubmitting.value = true
  firstPublishBlockedHint.value = ''
  try {
    if (saveForLater) {
      await api.ontology.createReleaseCandidate(pid, oid, { version, description: notes })
    } else {
      if (firstPublishRequest.value?.description !== notes || firstPublishRequest.value?.version !== version) {
        firstPublishRequest.value = { version, description: notes, request_id: createUuid() }
      }
      const response = await api.ontology.publishWorkingCopy(pid, oid, firstPublishRequest.value)
      if (pid === projectId.value && oid === currentOntologyId.value) {
        void loadPublishedDestinations(pid, response?.data || response)
      }
    }
    if (pid !== projectId.value || oid !== currentOntologyId.value) return
    if (saveForLater) {
      firstPublishModalOpen.value = false
      markFirstPublishPromptHandled(pid, 'dismissed')
      message.success(t('已保存待提交版本 {0}', [version]))
    } else {
      firstPublishPublishedVersion.value = version
      markFirstPublishPromptHandled(pid, 'published')
      message.success(t('{0} 已发布', [version]))
    }
    await Promise.allSettled([fetchWorkbenchVersionHistory(), loadGovernanceTodos({ force: true }),
      ontologyStore.fetchModel(String(pid), String(oid))])
  } catch (error) {
    if (pid !== projectId.value || oid !== currentOntologyId.value) return
    const detail = error?.response?.data?.detail
    if (detail?.candidate_id) {
      await refreshWorkbenchCandidates().catch(() => null)
      markFirstPublishBlocked({ id: detail.candidate_id }, detail.code === 'release_waiver_required' ? 'waiver' : 'blocked', detail.findings || [])
    } else {
      message.error(detail?.message || (typeof detail === 'string' ? detail : error?.message) || t('发布失败'))
    }
  } finally {
    firstPublishSubmitting.value = false
  }
}

function goToDataSyncFromFirstPublish() {
  firstPublishModalOpen.value = false
  openDataSyncPluginPage()
}

function openOntologyIssuesModal() {
  ontologyIssuesModalOpen.value = true
  void loadGovernanceTodos({ details: true })
}

/**
 * 用户 2026-10-14：「字段覆盖、映射率的这两个单独的弹框也没有什么意义了，也都去掉吧，
 * 都打开本体发布检查弹框就行了」。
 *
 * ⇒ 两个弹框（`WorkbenchCoverageModal` / `WorkbenchMappingCoverageModal`）**整体删除**，
 * 这两个函数名保留（很多地方在调它们，包括关系图谱左下角那排按钮与画布引导条），
 * 里面改成**直接送用户去「本体发布」弹框的发布检查** —— 那里有"逐条处理 + 编辑对象"的动手入口，
 * 而这边的覆盖统计与问题清单本来就是同一份（2026-09-30 已把字段覆盖的问题清单收敛到发布检查）。
 */
function openCoverageModal() {
  openGovernanceTodoCenter()
}

function openMappingCoverageModal() {
  openGovernanceTodoCenter()
}

// ── 本体治理待办中心：项目级聚合待办与逐条直达（状态与加载器来自共享模块，
//    供项目顶部栏入口徽标复用同一份缓存数据）───────────────────────────────

// governanceTodoCenterOpen / governanceTopTab 已上提到文件前部（与治理弹框缓存 watch 同处），这里不再重复声明。
const governanceTodoInitialKind = ref('')

async function loadGovernanceTodos(options = {}) {
  const pid = Number(projectId.value || 0)
  let oid = Number(currentOntologyId.value || (Number(governanceTodoSummary.value.projectId) === pid ? governanceTodoSummary.value.ontologyId : 0) || 0)
  if (pid && !oid && (options.manual || options.force)) {
    const response = await api.ontology.listModels(pid)
    if (Number(projectId.value) !== pid) return
    const data = response?.data || response || []
    const latest = selectLatestOntologyModel(Array.isArray(data) ? data : data.items || [])
    oid = Number(latest?.id || latest?.ontology_id || 0)
    if (!oid) { message.warning(t('当前项目没有可检查的本体')); return }
  }
  await loadGovernanceTodosShared(pid, oid, {
    details: governanceTodoCenterOpen.value || ontologyIssuesModalOpen.value,
    ...options,
  })
}

async function confirmWhileProjectAiActive(action, force = false) {
  if (!force && !projectPublishCheckBusy.value) return true
  const pid = projectId.value
  const oid = currentOntologyId.value
  const publishing = action === 'publish'
  return new Promise(resolve => {
    Modal.confirm({
      title: t('项目内可能仍有 AI 在建模'),
      zIndex: 2500,
      content: publishing
        ? t('当前本体可能尚未建完。是否继续发布已选版本？')
        : t('当前本体可能尚未建完。是否继续检查当前工作稿？'),
      okText: publishing ? t('继续发布') : t('继续检查'),
      cancelText: t('稍后再试'),
      onOk: () => {
        // 首次打开时本体 ID 可能还在加载。已有本体时仍防止确认落到其他本体。
        const sameProject = projectId.value === pid
        const sameOntology = !oid || currentOntologyId.value === oid
        resolve(sameProject && sameOntology)
      },
      onCancel: () => resolve(false),
    })
  })
}

async function triggerPublishCheck({ dispositionScopeIsCurrent } = {}) {
  const options = { manual: true, details: true }
  const active = projectPublishCheckBusy.value
  if (active && !(await confirmWhileProjectAiActive('check'))) {
    // 处置已落库，取消重跑后仍须回读快照时效。
    if (dispositionScopeIsCurrent?.()) await loadGovernanceTodos({ force: true, details: true })
    return
  }
  if (dispositionScopeIsCurrent && !dispositionScopeIsCurrent()) return
  try {
    await loadGovernanceTodos({ ...options, acknowledgeActiveAi: active })
  } catch (error) {
    if (dispositionScopeIsCurrent && !dispositionScopeIsCurrent()) return
    const detail = error?.response?.data?.detail
    if (!active && detail?.code === 'workbench_check_active_ai') {
      if (!(await confirmWhileProjectAiActive('check', true))) return
      if (dispositionScopeIsCurrent && !dispositionScopeIsCurrent()) return
      try {
        await loadGovernanceTodos({ ...options, acknowledgeActiveAi: true })
      } catch (retryError) {
        message.error(retryError.message)
      }
      return
    }
    message.error(error.message)
  }
}

function openGovernanceTodoCenter(initialKind = '') {
  // 数据来源画布统计栏点击时按类别预筛（数据质量发现）
  governanceTodoInitialKind.value = String(initialKind || '')
  // 用户 2026-10-10：从任何入口打开都先落「发布检查」TAB（要看版本有专门入口/TAB）。
  governanceTopTab.value = 'check'
  governanceTodoCenterOpen.value = true
  // 映射率读取当前工作稿，问题清单读取上次结果。检查由用户单独发起。
  if (currentOntologyId.value) void loadWorkbenchCoverageSummary()
  void loadGovernanceTodos()
  void refreshWorkbenchCandidates().catch(() => null)
}

async function refreshWorkbenchDerivedStats() {
  await Promise.allSettled([
    loadWorkbenchCoverageSummary(projectId.value, currentOntologyId.value),
    loadFieldMappingDefinitions(projectId.value, currentOntologyId.value),
    loadWorkbenchQualitySummary(),
    loadGovernanceTodos({ force: true }),
  ])
}

// 对象/属性/关系保存或物化校验成功后立即强制刷新治理待办、质量摘要、字段覆盖率与映射定义：
// 画布左下角的字段覆盖率/字段映射率必须跟画布结构、映射事实同步更新，
// 不能等下一次手动刷新或重开页面（用户反馈：画布已出现 914 属性，状态栏仍是 0%）。
function handleOntologyStructureUpdated() {
  void refreshWorkbenchDerivedStats().catch(() => null)
}

// 变更待办中心：数据来源的结构变更提案与数据批次统一入口
const changeTodoCenterOpen = ref(false)
const changeTodoInitialTab = ref('pending')
const changeTodoScopeIds = ref([])

function openTreeStructureChanges(changes) {
  if (changes.length === 1) {
    openSourceChangeDetail(changes[0])
    return
  }
  openChangeTodoCenter(changes.map(change => String(change.id)))
}

function locateSourceStructureChange(change) {
  if (!sourceTreeChangeProjection.value.paths.has(String(change.id))) return
  switchRailTab('data')
  changeTodoCenterOpen.value = false
  const path = sourceTreeChangeProjection.value.paths.get(String(change.id))
  if (!path) return
  handleTreeExpand([...new Set([...(expandedKeysByTab.value.data || []), ...path.slice(0, -1)])])
  sourceTreeChangeFocus.value = { key: path.at(-1) }
}

function openChangeTodoCenter(scopeIds = [], tab = 'pending') {
  changeTodoInitialTab.value = tab
  changeTodoScopeIds.value = Array.isArray(scopeIds) ? scopeIds : []
  changeTodoCenterOpen.value = true
  void ensureWorkbenchRailTabLoaded('data').catch(() => null)
  void loadWorkbenchChangesCached({ force: true }).catch(() => null)
}

function refreshChangeTodoCenter() {
  void loadWorkbenchChangesCached({ force: true })
}

// 变更待办中心的 AI 融合入口：融合当前列表中的结构变更提案
function handleChangeCenterAiMerge(changeIds = []) {
  const ids = (changeIds || []).map(String).filter(Boolean)
  if (!ids.length) {
    message.warning(t('当前列表没有可融合的结构变更提案'))
    return
  }
  changeTodoCenterOpen.value = false
  void mergeSelectedChangesWithAi(ids)
}

// ── 项目级数据质量中心：各数据来源评分/问题徽标/明细/处置的统一收口 ─────────

const qualityCenterOpen = ref(false)
const qualityCenterInitialDatasourceId = ref('')
// 处置标记保存后自增，质量中心据此重载选中数据来源的问题明细
const qualityCenterFindingsRevision = ref(0)

// 按数据来源统计“未处理质量问题”：改用项目级共享计数（findingsSummary 按数据来源返回），
// 未建模项目（无本体）也能在质量中心左侧列表/数据来源树展示「N 问题」徽标。
// （保留本注释以说明来源切换：之前读 governanceTodoSummary.qualityFindingItems，需本体模型。）

const qualityCenterDatasources = computed(() => {
  const counts = qualityFindingCountsByDatasource.value
  return collectDataSources(treeGroups.data || [])
    .map(node => {
      const report = node.qualityReport || node.detail?.qualityReport || {}
      const summary = node.qualitySummary || node.detail?.qualitySummary || {}
      const count = counts[Number(node.datasourceId || 0)] || { open: 0, blocking: 0 }
      return {
        id: Number(node.datasourceId || 0),
        key: node.key || '',
        name: node.title || '',
        typeLabel: node.subtitle || node.kind || '',
        sourceKind: String(node.rawSource?.type || ''),
        isFileKind: ['excel', 'csv', 'json', 'parquet', 'tsv', 'file'].includes(String(node.rawSource?.type || '').toLowerCase()),
        tableCount: Number(node.tableCount || node.children?.length || 0),
        hasReport: Boolean(report.hasReport),
        score: report.score ?? null,
        level: report.level || 'unknown',
        levelLabel: report.levelLabel || '',
        authoritativeDimensionCount: Number(report.authoritativeDimensionCount || 0),
        dimensions: Array.isArray(report.dimensions) ? report.dimensions : [],
        reportIssueCount: Number(summary.issueCount || 0),
        reportBlockingCount: Number(summary.blockingIssues || 0),
        completedAt: report.completedAt || '',
        qualityRunId: String(report.qualityRunId || '').trim(),
        openFindingCount: count.open,
        blockingFindingCount: count.blocking,
      }
    })
    .filter(item => item.id)
})

function openQualityCenter(datasourceId = '') {
  if (!DATA_QUALITY_ASSESSMENT_ENABLED) {
    message.warning(DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE)
    return
  }
  qualityCenterInitialDatasourceId.value = String(datasourceId || '')
  qualityCenterOpen.value = true
  // 打开时刷新待办计数与项目级质量计数（含按数据来源），保证徽标与明细一致
  void loadGovernanceTodos({ force: true })
  void refreshQualityFindingBadge(projectId.value)
}

async function handleQualityCenterRefresh() {
  await Promise.all([
    loadGovernanceTodos({ force: true }),
    refreshQualityFindingBadge(projectId.value),
    loadWorkbenchQualitySummary(),
  ])
}

function handleQualityCenterLocate(finding = {}) {
  qualityCenterOpen.value = false
  // 带物理行索引的定位直接打开源数据预览；无依据时回退到来源表/字段节点定位。
  if (Number.isInteger(Number(finding.rowIndex)) && Number(finding.rowIndex) >= 0) {
    void handleQualityFindingPreview({
      datasourceId: finding.datasourceId,
      tableName: finding.tableName || '',
      rowIndex: finding.rowIndex,
      rowNumber: finding.rowNumber,
    })
    return
  }
  handleQualityFindingLocate({
    datasourceId: finding.datasourceId,
    tableName: finding.tableName || '',
    fieldName: finding.fieldName || '',
  })
}

async function handleQualityCenterPreview(finding = {}) {
  qualityCenterOpen.value = false
  await handleQualityFindingPreview({
    datasourceId: finding.datasourceId,
    tableName: finding.tableName || '',
    rowIndex: finding.rowIndex,
    rowNumber: finding.rowNumber || 0,
  })
}

function handleQualityCenterExclude(finding = {}) {
  qualityCenterOpen.value = false
  handleQualityFindingExclude({
    datasourceId: finding.datasourceId,
    tableName: finding.tableName || '',
    fieldName: finding.fieldName || '',
  })
}

async function handleQualityCenterAiHandle(findings = []) {
  qualityCenterOpen.value = false
  await handleQualityFindingAiHandle({ findings })
}

async function handleQualityCenterMarkStatus({ findings = [], status = 'acknowledged' } = {}) {
  await handleQualityFindingMarkStatus({ findings, status })
  // 状态已更新：让质量中心重载该数据来源的问题明细与徽标计数
  qualityCenterFindingsRevision.value += 1
  await loadGovernanceTodos({ force: true })
}

function handleQualityCenterAssess(datasource = {}) {
  if (!DATA_QUALITY_ASSESSMENT_ENABLED) {
    message.warning(DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE)
    return
  }
  if (!datasource?.id) {
    message.warning(t('缺少数据来源信息，无法开始质量评估'))
    return
  }
  void openQualityRunModal(datasource.id, { start: true })
}

// ── 文件接入确定性流水线：仅「模板接入」入口会新建 job（其余为历史 job 的进度/决策确认） ──
const fileOnboardingOpen = ref(false)
const fileOnboardingJobId = ref('')
const fileOnboardingDatasourceName = ref('')
const fileOnboardingDatasourceId = ref(null)

// 模板化接入：打开文件接入分步进度弹框展示后台导入 job
function openTemplateIngestProgress(jobId, datasourceId, datasourceName = '') {
  fileOnboardingJobId.value = String(jobId || '')
  fileOnboardingDatasourceId.value = datasourceId != null ? Number(datasourceId) : null
  fileOnboardingDatasourceName.value = String(datasourceName || '')
  fileOnboardingOpen.value = true
}

// 已移除 startFileOnboardingForDatasource / startFileOnboardingForUploadedResults：
// 它们唯一的用途是调 api.fileOnboarding.startJob（AI 辅助接入模式 ai_assisted），
// 但 createWorkbenchDatasourceActions 已不再注入 startFileOnboarding，结构化文件上传
// 走 startUploadedFilesHarnessAnalysis（Harness 对话），模板导入走 templateIngest，
// 这两个函数已无任何调用点；后端 POST /file-onboarding/jobs 仅保留服务端/脚本调用。

function handleFileOnboardingFinish() {
  fileOnboardingOpen.value = false
  fileOnboardingJobId.value = ''
  fileOnboardingDatasourceId.value = null
  // 接入完成：刷新数据来源树/结构与质量徽标计数
  void loadWorkbenchResources()
  void loadGovernanceTodos({ force: true })
}

// 顶栏「后台任务」区块 → 工作台弹框的共享状态（跨路由打开/回看）
watch(() => pendingOnboardingTask.value.token, () => {
  const payload = consumeOnboardingTask()
  if (!payload?.jobId) return
  fileOnboardingJobId.value = payload.jobId
  fileOnboardingDatasourceId.value = null
  fileOnboardingDatasourceName.value = payload.datasourceName || ''
  fileOnboardingOpen.value = true
}, { immediate: true })

// 上传结果入口：文档上传后把「提取请求」作为会话首条消息发给 Harness
async function startKnowledgeExtractionPipelineForUploads(documentResults = []) {
  const first = (documentResults || [])[0]
  if (!first) return
  const conversationId = String(first?.knowledge_conversation_id || '')
  if (!conversationId) {
    // 会话 id 由上传响应桥接、经上传结果归一化透传；缺失说明中间层把它吃掉了。
    // 这里显式留痕，避免再次退化成「上传后静默不建会话、只剩一个后台任务」。
    console.warn(
      'Uploaded document has no bridged AI conversation id; knowledge extraction session not opened',
      first?.knowledge_job_id,
    )
    return
  }
  const executionContext = first?.knowledge_execution_context || {}
  activeRailTab.value = 'knowledge'
  openAiConversationPanel()
  // 只切会话不发消息的话，会话永远是空会话：Agent 不会开工，而且会被会话列表
  // 过滤掉（列表只列有消息的会话），用户刷新后就找不到了。
  const started = await handleKnowledgeExtractionWorkbenchStart({
    conversation_id: conversationId,
    execution_context: executionContext,
    workbench_target: {
      module: 'knowledge_extraction',
      project_id: Number(projectId.value),
      conversation_id: conversationId,
      execution_context: executionContext,
    },
  }, {
    aiRuntime: aiRuntimeStore,
    projectId: Number(projectId.value),
  })
  if (!started) {
    // 兜底：拿不到 triggerExecution 能力时至少切到桥接会话
    try {
      await switchConversation(conversationId)
    } catch (error) {
      console.error('Failed to switch to knowledge extraction conversation:', error)
    }
  }
  void loadWorkbenchResources()
}

// P2：批量评估——一次提交多个数据来源的后台质量评估任务，不逐个弹评估弹框
const qualityCenterBatchAssessing = ref(false)

async function handleQualityCenterBatchAssess(datasources = []) {
  if (!DATA_QUALITY_ASSESSMENT_ENABLED) {
    message.warning(DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE)
    return
  }
  const targets = (datasources || []).filter(item => item?.id)
  if (!targets.length) {
    message.warning(t('请先勾选要评估的数据来源'))
    return
  }
  qualityCenterBatchAssessing.value = true
  let submitted = 0
  try {
    for (const item of targets) {
      try {
        await api.quality.startRun({
          project_id: projectId.value,
          datasource_id: item.id,
          scan_scope: 'full',
          check_keys: [],
          enable_ai_summary: true,
        })
        submitted += 1
      } catch (error) {
        message.error(t('数据来源「{0}」评估任务提交失败：{1}', [item.name, error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('未知错误')]))
      }
    }
    if (submitted) {
      message.success(t('已提交 {0} 个数据来源的质量评估任务，将在后台执行；完成后回到质量中心刷新即可查看结果', [submitted]))
      qualityCenterFindingsRevision.value += 1
      void loadGovernanceTodos({ force: true })
    }
  } finally {
    qualityCenterBatchAssessing.value = false
  }
}

// 待办中心的“涉及明细”用可读的关系名替换技术关系标识，
// 例如“4 条来源关系未验证”直接列出 中文关系名（英文关系名）。
const RELATION_MATERIALIZATION_STATUS_LABELS = {
  pending: t('待校验'),
  blocked: t('被阻断'),
  stale: t('需复核'),
  validated: t('受控样本中已观察到连接实例'),
  not_required: t('无需校验'),
}
const governanceTodoDisplayItems = computed(() => {
  const names = new Map()
  for (const cls of ontologyClasses.value || []) {
    for (const key of [cls.entity_key, cls.class_name, cls.name_en, cls.name_zh]) {
      if (key) names.set(key, cls.class_alias || cls.name_zh || cls.class_name || key)
    }
  }
  function relationLabel(rel, fallback) {
    if (!rel) return fallback
    const source = rel.from_class || rel.source_class
    const target = rel.to_class || rel.target_class
    const predicate = rel.edge_alias || rel.predicate_zh || rel.edge_name || fallback
    return `${names.get(source) || source || t('起点未配置')} → ${predicate} → ${names.get(target) || target || t('终点未配置')}`
  }
  const relationsByKey = new Map()
  for (const rel of ontologyRelationships.value || []) {
    const key = String(rel.relationship_key || rel.relation_key || '').trim()
    if (key) relationsByKey.set(key, rel)
  }
  return (governanceTodoSummary.value.items || []).map(item => {
    const targets = Array.isArray(item.targets) ? item.targets : []
    // 建模范围冲突归一化待办：明细是「本体定义/映射 × 被排除来源」的行（不是关系行），
    // 原样透传（它自带 key/label/actions），走关系行重映射会把整列明细滤空。
    const isScopeReferenceTodo = String(item.issue_kind || '').trim() === 'excluded_source_reference'
    // 每条关系单独携带标识与状态，右侧栏据此逐条渲染「编辑关系」入口
    let targetDetails = Array.isArray(item.target_details) ? item.target_details : []
    if (!isScopeReferenceTodo && item.kind !== 'quality_finding') {
      targetDetails = targetDetails
        .map(detail => {
          const key = String(detail?.relationship_key || '').trim()
          const rel = relationsByKey.get(key)
          const status = String(detail?.materialization_status || 'pending').trim()
          return {
            key,
            label: relationLabel(rel, detail.label || detail.predicate_zh || key),
            predicate_zh: String(detail?.predicate_zh || '').trim(),
            status,
            statusLabel: RELATION_MATERIALIZATION_STATUS_LABELS[status] || status || t('待校验'),
          }
        })
        .filter(detail => detail.key)
    }
    return {
      ...item,
      // 保留原始技术标识，供「手动处理」按关系/对象定位；targets 用可读名称展示
      rawTargets: targets,
      targets: targets.map(target => {
        const rel = relationsByKey.get(String(target || '').trim())
        if (!rel) return target
        return relationLabel(rel, target)
      }),
      detail_rows: item.detail_rows?.map(row => row.target_type === 'relationship'
        ? { ...row, label: relationLabel(relationsByKey.get(row.target_key), row.label) } : row),
      target_details: targetDetails,
    }
  // 待办中心只保留与本体直接相关的待办：普通数据质量发现走集中质量中心，
  // 仅当质量发现达到阻断级（会导致校验/发布不通过）时才在这里出现
  }).filter(item => item.kind !== 'pending_change' && (item.kind !== 'quality_finding' || item.blocking))
})

async function confirmIdentityRebuild(candidateId = null) {
  const pid = projectId.value, oid = currentOntologyId.value
  const isCurrent = () => pid === projectId.value && oid === currentOntologyId.value
  try {
    const scope = await api.ontology.previewIdentityRebuild(pid, oid, candidateId)
    if (!isCurrent()) return
    Modal.confirm({ title: t('接受全量重建？'), okText: t('接受全量重建'), cancelText: t('取消'),
      content: t('与 {0} 比较，本次身份变更涉及：{1}。下一次同步需要在新的独立目标空间全量生成本体的对象和关系，不沿用旧 ID。旧空间不删除，外部引用不会自动改写。确认只记录处理方式，不立即发布或写数据。', [scope.version, scope.entities.join('、')]),
      async onOk() {
        if (!isCurrent()) return
        try {
          const result = await api.ontology.acceptIdentityRebuild(pid, oid, { baseline_id: scope.baseline_id,
            revision_hash: scope.revision_hash, candidate_id: candidateId, confirmed: true })
          if (!isCurrent()) return
          Modal.success({ title: t('已接受全量重建'), content: t('可使用对应的已发布版本，选择新的目标空间 {0} 执行全量同步。成功后再切换使用。', [result.report.namespace]) })
          await triggerPublishCheck()
        } catch (err) { message.error(err?.message || t('全量重建确认失败')); throw err }
      },
    })
  } catch (err) { message.error(err?.message || t('无法读取重建范围')) }
}

async function handleGovernanceTodoAction({ item = {}, action = 'locate', targetKey = '', attributeKey = '', detailAction = '', sourceLocator = null } = {}) {
  if (action === 'validate-source-relations') {
    const keys = (item?.relationships || item?.details?.relationships || []).map(row => row.relationship_key).filter(Boolean)
    return handleBatchValidateRelationshipConnections(keys, true)
  }
  // 2026-10-15 真机（项目 507）：「去数据来源确认」点了没反应 —— 发射端传了 item: null，而解构默认值只对
  // undefined 生效，item.locator 直接抛 TypeError、在 action 分支之前中断；这里统一把非对象归一为空对象。
  const row = item && typeof item === 'object' ? item : {}
  const locator = row.locator && typeof row.locator === 'object' ? row.locator : {}
  // 2026-10-15（用户："需要列出具体是哪个字段，并且每行有操作按钮"）：
  // 「源字段尚未全部完成建模」逐字段行的动作 —— 关掉发布检查、把左栏切到「数据来源」，
  // 用户在那里能看到这张表的字段并把它建成本体属性（与「去数据来源确认」同一路径，已验证可用）。
  if (action === 'accept-identity-rebuild') {
    await confirmIdentityRebuild()
    return
  }
  if (action === 'review-identity-migration') {
    const current = pendingCandidate.value
    if (current?.id && (current.risk_summary?.collection_issues || []).some(issue => issue.code === 'identity_contract_changed')) {
      identityReviewCandidate.value = Number(current.id)
      identityReviewOpen.value = true
    } else {
      await openGovernanceModal(current?.id ? 'candidates' : 'working')
    }
    return
  }
  if (action === 'open-source-tables') {
    governanceTodoCenterOpen.value = false
    switchRailTab('data')
    await ensureWorkbenchRailTabLoaded('data')
    const source = sourceLocator || { ...locator, table_name: targetKey || locator.table_name }
    if (source.datasource_id && source.table_name) handleOntologyIssueLocate(source)
    return
  }
  // 归一化后的建模范围冲突：右侧逐条明细的行级动作（AI 处理 / 移除属性 / 移除关系 / 定位）
  if (action === 'detail') {
    await handleGovernanceTodoScopeDetail({ item, targetKey, detailAction })
    return
  }
  // 对象类待办的逐条处理：按行里的 entity_key 打开该对象编辑弹框
  // （用户 2026-10-12：聚合问题要逐行给出「编辑对象」，各点各的对象）。
  if (action === 'repair-identity-writer' && targetKey) {
    await runDeterministicBatchCompile({ generationScope: 'attribute', targetMappingDefinitionId: targetKey, regenerate: true })
    return
  }
  if (action === 'edit-object') {
    const className = String(targetKey || locator.ontology_object_key || '').trim()
    if (!className) {
      message.warning(t('该问题没有可定位的对象，无法打开对象编辑'))
      return
    }
    const cls = (ontologyClasses.value || []).find(item => ontologyClassMatches(item, className))
    if (!cls) {
      message.warning(t('未找到对象「{0}」，可能已被删除或重命名', [className]))
      return
    }
    governanceTodoCenterOpen.value = false
    graphCanvasRef.value?.openEditObject?.(cls)
    return
  }
  // 源字段级待办的「查看字段覆盖」按钮：原来打开「字段覆盖」面板，该面板 2026-10-14 已按用户要求删除
  // ⇒ 现在的清单页就是发布检查本身，所以**留在本弹框**（不"关掉再打开"，避免闪一下）。
  if (action === 'open-field-coverage') {
    return
  }
  // 左栏「源侧未定唯一标识」的入口（用户 2026-10-14）：关掉发布检查、把左栏切到「数据来源」——
  // 那里能逐张确认唯一标识，或在数据来源行点「全部采纳（N）」。
  if (action === 'open-source-identity') {
    governanceTodoCenterOpen.value = false
    switchRailTab('data')
    return
  }
  // 属性类待办的逐条处理：打开该属性的编辑弹框（绑定来源字段），不走映射画布
  if (action === 'edit-attribute') {
    const className = String(targetKey || locator.ontology_object_key || '').trim()
    const attributeName = String(attributeKey || locator.attribute_key || '').trim()
    const node = findOntologyAttributeTreeNode(className, attributeName)
    if (!node) {
      message.warning(t('当前属性不在本体树中，无法打开属性编辑'))
      return
    }
    governanceTodoCenterOpen.value = false
    openWorkbenchAttributeEditor(node, { objectName: className })
    return
  }
  if (action === 'locate') {
    if (locator.type === 'ontology_issue') {
      handleOntologyIssueLocate(locator)
      return
    }
    if (locator.type === 'quality_finding') {
      await handleQualityFindingOpenDetail({
        findingId: locator.finding_id || '',
        qualityRunId: locator.quality_run_id || '',
        datasourceId: locator.datasource_id,
        tableName: locator.table_name || '',
        fieldName: locator.field_name || '',
      })
      return
    }
    if (locator.type === 'scope_conflict') {
      if (locator.scope_conflict_kind === 'excluded_source_reference') {
        // 归一化待办的「打开建模范围」：直接开范围抽屉，让用户把来源重新纳入或确认排除
        governanceTodoCenterOpen.value = false
        await openRelationshipModelingScope(locator)
        return
      }
      await handleModelingScopeLocateMapping({
        mapping_id: locator.mapping_id,
        table_name: locator.table_name,
        field_name: locator.field_name,
      })
      return
    }
    return
  }
  if (action === 'handle') {
    await handleGovernanceTodoManual(item, locator, targetKey)
    return
  }
  if (action === 'preview') {
    await handleQualityFindingPreview({
      datasourceId: locator.datasource_id,
      tableName: locator.table_name || '',
      rowNumber: locator.row_number || 0,
    })
    return
  }
  if (action === 'ai') {
    if (item.finding_details?.length || item.group === 'mapping_rule') {
      // 聚合问题必须交接全部字段，不能继续只传首条 finding_id。
      handleGovernanceTodosBatchAi([item])
      return
    }
    if (locator.type === 'ontology_issue') {
      // 待办中心「AI 处理」不再自动发送：关闭弹框、打开 AI 面板并预填问题草稿，
      // 由用户确认后发送；逐条目标与平台建议随草稿一起带入
      handleGovernanceTodoAiDraft(item, locator)
      return
    }
    if (locator.type === 'quality_finding') {
      // 待办中心「数据质量」AI 处理与本体问题/范围冲突同口径：
      // 关闭弹框、预填草稿，由用户确认后发送（不自动发送）。
      handleQualityFindingAiDraft({
        findings: [{
          findingId: locator.finding_id || '',
          datasourceId: locator.datasource_id,
          tableName: locator.table_name,
          fieldName: locator.field_name,
          target: [locator.table_name, locator.field_name].filter(Boolean).join('.'),
          description: item.detail,
          recommendation: item.suggestion,
        }],
      })
      return
    }
    if (locator.type === 'scope_conflict') {
      // 归一化待办的逐行「AI 处理」：带该行的对象/属性/关系与被排除来源，让 AI 直接给处置方案
      const scopeRow = resolveGovernanceTodoScopeRow(item, targetKey)
      if (scopeRow) {
        handleGovernanceTodoScopeRowAiDraft(item, scopeRow)
        return
      }
      // mapping_rule_scope_stale：已就绪/已发布映射规则引用被排除来源，核心动作是「重新编译规则」，
      // 必须走 mapping_rule_design（本体建模模块不绑定映射规则写工具），不能走 ontology_modeling。
      if (Array.isArray(locator.mapping_keys) && locator.mapping_keys.length) {
        handleGovernanceTodoRecompileMappingRules(
          locator.mapping_keys,
          item.detail || item.title || '',
        )
        return
      }
      governanceTodoCenterOpen.value = false
      const conflictParams = {
        action_label: t('处理建模范围冲突'),
        ontology_id: currentOntologyId.value,
        mapping_id: locator.mapping_id,
        table_name: locator.table_name,
        field_name: locator.field_name,
      }
      openAiConversationPanel()
      aiRuntimeStore.prefillWorkbenchInput(
        t('建模范围冲突：{0}。来源字段被标记为不参与建模但仍被映射使用，请分析并给出处理方案：保留参与例外、停用对应映射，或调整建模范围。', [item.detail || item.title]),
        {
          source: 'project_workbench.governance_todo',
          module: 'ontology_modeling',
          action: 'review_scope_conflict',
          action_label: t('处理建模范围冲突'),
          project_id: projectId.value,
          ontology_id: currentOntologyId.value,
          params: conflictParams,
        },
      )
      message.success(t('已打开 AI 工作台并填入范围冲突问题，确认后可发送处理'))
      return
    }
    return
  }
  if (action === 'ignore' || action === 'reopen') {
    await handleWorkbenchTodoDisposition(locator, row, action === 'ignore' ? 'ignored' : 'reopen')
    return
  }
  if (action === 'mark') {
    if (locator.type === 'quality_finding') {
      await handleQualityFindingMarkStatus({
        findings: governanceTodoFindingTargets(item, locator).map(findingId => ({ findingId })),
        status: 'acknowledged',
      })
      await loadGovernanceTodos({ force: true })
      return
    }
  }
}

/**
 * 「重新编译映射规则」：范围冲突里 ready/published 规则引用了被排除来源时必须走
 * mapping_rule_design（本体建模模块不绑定映射规则写工具）。行级明细与旧聚合入口共用这一份。
 */
function handleGovernanceTodoRecompileMappingRules(rawKeys = [], contextText = '') {
  const mappingKeys = (Array.isArray(rawKeys) ? rawKeys : []).map(key => String(key || '').trim()).filter(Boolean)
  if (!mappingKeys.length) {
    message.warning(t('这条明细没有可重新编译的规则标识'))
    return
  }
  governanceTodoCenterOpen.value = false
  const recompileParams = {
    action_label: t('重新编译映射规则'),
    ontology_id: currentOntologyId.value,
    mapping_keys: mappingKeys,
  }
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(
    [
      t('建模范围冲突：{0}', [contextText]),
      t('请重新编译这些受影响的映射规则；如果某些来源其实应保留参与建模，请先调整建模范围再处理。'),
      t('涉及规则：{0}{1}。', [
        mappingKeys.slice(0, 20).join('、'),
        mappingKeys.length > 20 ? t(' 等 {0} 条', [mappingKeys.length]) : '',
      ]),
    ].join('\n'),
    {
      source: 'project_workbench.governance_todo',
      module: 'mapping_rule_design',
      action: 'bulk_generate_mapping_rules',
      requested_capability: 'bulk_generate_mapping_rules',
      action_label: t('重新编译映射规则'),
      project_id: projectId.value,
      ontology_id: currentOntologyId.value,
      generation_scope: 'ontology',
      mapping_keys: mappingKeys,
      params: recompileParams,
    },
  )
  message.success(t('已打开 AI 工作台并填入映射规则重新编译请求，确认后可发送处理'))
}

/**
 * 归一化的「建模范围冲突」逐条明细（后端 `_build_scope_reference_rows` 同字段）：
 * 左侧一条待办，右侧每行可 AI 处理 / 移除该属性 / 移除该关系 / 定位。
 */
function governanceTodoScopeRows(item = {}) {
  const details = Array.isArray(item.target_details) ? item.target_details : []
  return details.filter(row => row && typeof row === 'object')
}

function resolveGovernanceTodoScopeRow(item = {}, targetKey = '') {
  const key = String(targetKey || '').trim()
  if (!key) return null
  return governanceTodoScopeRows(item).find(row => String(row.key || '').trim() === key) || null
}

function handleGovernanceTodoScopeRowAiDraft(item = {}, row = {}) {
  const ownerKind = String(row.owner_kind || '').trim()
  const ownerLabel = String(row.owner_label || row.owner_key || '').trim() || t('本体定义')
  const sourceLabel = String(row.source_label || '').trim() || t('已排除的来源字段')
  governanceTodoCenterOpen.value = false
  openAiConversationPanel()
  aiRuntimeStore.prefillWorkbenchInput(
    [
      t('建模范围冲突：{0} 的来源 {1} 已被排除出本体建模范围。', [ownerLabel, sourceLabel]),
      t('请判断这条本体定义是否还需要保留：'),
      t('- 若还要保留：把来源 {0} 重新纳入参与建模（或说明该来源的参与例外），并保留当前本体定义；', [sourceLabel]),
      t('- 若不需要保留：给出具体处置动作（移除对应本体属性/关系，或改建为不依赖该来源的映射）。'),
    ].join('\n'),
    {
      source: 'project_workbench.governance_todo',
      module: 'ontology_modeling',
      action: 'review_scope_conflict',
      action_label: t('处理建模范围冲突'),
      project_id: projectId.value,
      ontology_id: currentOntologyId.value,
      params: {
        action_label: t('处理建模范围冲突'),
        ontology_id: currentOntologyId.value,
        owner_kind: ownerKind,
        owner_key: row.owner_key || '',
        entity_key: row.entity_key || '',
        attribute_key: row.attribute_key || '',
        relationship_key: row.relationship_key || '',
        mapping_id: row.mapping_id || null,
        datasource_id: row.datasource_id || null,
        table_name: row.table_name || '',
        field_name: row.field_name || '',
        excluded_resource_key: row.source_resource_key || '',
      },
    },
  )
  message.success(t('已打开 AI 工作台并填入该条范围冲突，确认后可发送处理'))
}

function openRelationshipRemediation(payload = {}) {
  const key = String(payload.relationship_key || payload.target_key || payload.targetKey || '').trim()
  const relation = (ontologyRelationships.value || []).find(row => String(row.relationship_key || row.relation_key || '') === key)
  if (!relation) {
    message.warning(t('该关系已变化，请刷新发布检查后重试'))
    return
  }
  governanceTodoCenterOpen.value = false
  modelingScopeDrawerOpen.value = false
  graphCanvasRef.value?.openEditRelation?.(relation)
}

async function openRelationshipModelingScope(payload = {}) {
  await ensureWorkbenchRailTabLoaded('data')
  await loadModelingScope(projectId.value)
  const dependency = (payload.dependencies || []).find(item => item.code === 'scope_excluded') || payload
  const mapping = payload.relationship_mapping || {}
  const datasourceId = Number(dependency.datasource_id || payload.datasource_id || mapping.datasource_id || 0)
  const tableName = String(dependency.table_name || payload.table_name || mapping.table_name || '').trim()
  const fieldName = String(dependency.field_name || payload.field_name || '').trim()
  const resourceKey = String(dependency.resource_key || payload.source_resource_key || payload.resource_key || '').trim()
  const location = locateScopeConflictResource(treeGroups.data || [], {
    resource_key: resourceKey, datasource_id: datasourceId, table_name: tableName, field_name: fieldName,
  })
  governanceTodoCenterOpen.value = false
  openModelingScopeDrawer(location?.node || null)
}

async function handleGovernanceTodoScopeDetail({ item = {}, targetKey = '', detailAction = '' } = {}) {
  const row = resolveGovernanceTodoScopeRow(item, targetKey)
  if (!row) {
    message.warning(t('未找到这条明细，可能已被处理，请刷新待办后重试'))
    return
  }
  if (detailAction === 'ai') {
    handleGovernanceTodoScopeRowAiDraft(item, row)
    return
  }
  if (detailAction === 'edit_relationship') {
    openRelationshipRemediation(row)
    return
  }
  if (detailAction === 'adjust_scope') {
    openRelationshipModelingScope(row)
    return
  }
  if (detailAction === 'locate_object') {
    const className = String(row.entity_key || '').trim()
    if (!className) {
      message.warning(t('这条明细缺少对象标识，无法定位'))
      return
    }
    handleOpenKnowledgeOntologyTarget({ targetType: 'object', targetKey: className, className })
    governanceTodoCenterOpen.value = false
    return
  }
  if (detailAction === 'locate_mapping') {
    await handleModelingScopeLocateMapping({
      mapping_id: row.mapping_id,
      table_name: row.table_name,
      field_name: row.field_name,
    })
    return
  }
  if (detailAction === 'recompile_rules') {
    handleGovernanceTodoRecompileMappingRules(
      [row.mapping_key],
      t('{0} 引用了已排除的来源 {1}', [row.owner_label || row.owner_key, row.source_label || '']),
    )
    return
  }
  if (detailAction === 'remove_attribute') {
    const className = String(row.entity_key || '').trim()
    const attributeName = String(row.attribute_key || '').trim()
    if (!className || !attributeName) {
      message.warning(t('这条明细缺少对象/属性标识，无法移除属性'))
      return
    }
    const ontologyId = Number(currentOntologyId.value || 0)
    if (!ontologyId) {
      message.warning(t('缺少本体上下文，无法移除属性'))
      return
    }
    confirmOntologyDelete({
      kind: 'attribute',
      subject: t('本体属性「{0}」', [row.owner_label || `${className}.${attributeName}`]),
      extraImpacts: [t('它引用的来源字段 {0} 已不参与建模范围。', [row.source_label || ''])],
      onOk: async () => {
        try {
          await api.ontology.deleteAttribute(projectId.value, ontologyId, className, attributeName)
          message.success(t('已移除该本体属性（含其字段映射与规则）'))
          await handleDirectMappingCommitted()
        } catch (error) {
          message.error(error?.response?.data?.detail || error?.response?.data?.message || error?.message || t('移除属性失败'))
          throw error
        }
      },
    })
    return
  }
  if (detailAction === 'remove_relationship') {
    const relationshipKey = String(row.relationship_key || '').trim()
    if (!relationshipKey) {
      message.warning(t('这条明细缺少关系标识，无法移除关系'))
      return
    }
    const ontologyId = Number(currentOntologyId.value || 0)
    if (!ontologyId) {
      message.warning(t('缺少本体上下文，无法移除关系'))
      return
    }
    confirmOntologyDelete({
      kind: 'relationship',
      subject: t('本体关系「{0}」', [row.owner_label || relationshipKey]),
      extraImpacts: [t('它引用的来源字段 {0} 已不参与建模范围。', [row.source_label || ''])],
      onOk: async () => {
        try {
          await api.ontology.deleteRelation(projectId.value, ontologyId, relationshipKey)
          message.success(t('已移除该本体关系'))
          await handleDirectMappingCommitted()
        } catch (error) {
          message.error(error?.response?.data?.detail || error?.response?.data?.message || error?.message || t('移除关系失败'))
          throw error
        }
      },
    })
    return
  }
}

/**
 * 待办中心「手动处理」：按问题成因跳到真正可编辑的处理入口，
 * 与右侧「AI 处理」形成手动 + AI 两条处理路径。
 */
async function handleGovernanceTodoManual(item = {}, locator = {}, targetKey = '') {
  if (locator.type === 'quality_finding') {
    // 映射契约问题必须进入对应规则，不再只跳到数据预览或泛化的质量列表。
    if (!effectiveMappingDefinitions.value?.length && (locator.mapping_key || locator.attribute_key)) {
      await loadFieldMappingDefinitions(projectId.value, currentOntologyId.value)
    }
    const definitions = effectiveMappingDefinitions.value || []
    const matches = definitions.filter(def => {
      const raw = def.rawDefinition || def.raw || def
      const key = def.mapping_key || def.mappingKey || raw.mapping_key || raw.id || def.id
      if (locator.mapping_key) return String(key) === String(locator.mapping_key)
      const fields = raw.source_fields || def.sourceFields || [raw.source || {}]
      return fields.some(field => (
        Number(field.datasource_id || field.datasourceId || def.source?.datasource_id) === Number(locator.datasource_id)
        && String(field.table_name || field.tableName || '') === String(locator.table_name || '')
        && String(field.field_name || field.fieldName || '') === String(locator.field_name || '')
      ))
    })
    if (matches.length === 1) {
      const def = matches[0]
      const target = def.target || def.rawDefinition?.target || def.raw?.target || {}
      const node = findOntologyAttributeTreeNode(target.entity_key || target.class_name || def.targetClass, target.attribute_name || def.targetAttribute)
      if (node) {
        governanceTodoCenterOpen.value = false
        // 映射规则画布已删除（用户 2026-11-25）：定位到该属性并打开详情浮框。
        selectTreeNode(node)
        return
      }
    }
    governanceTodoCenterOpen.value = false
    if (locator.datasource_id && locator.table_name) {
      await handleQualityFindingOpenDetail({ findingId: locator.finding_id, qualityRunId: locator.quality_run_id,
        datasourceId: locator.datasource_id, tableName: locator.table_name, fieldName: locator.field_name })
    } else {
      handleQualityFindingAiDraft({ findings: [{ findingId: locator.finding_id, description: item.detail, recommendation: item.suggestion }] })
    }
    return
  }
  if (locator.type === 'ontology_issue') {
    const issueKind = String(item.issue_kind || '').toLowerCase()
    if (issueKind === 'attribute_mapping_missing' || issueKind === 'source_backed_attribute_without_field_mapping') {
      // 用户 2026-10-12：**不再打开映射画布**（用户不知道该怎么用），改成打开该属性的编辑弹框：
      // 「基本信息 → 字段映射」里选来源表/来源字段即可绑定，也能标记为不映射并写明理由。
      // targetKey / 第二个参数 attributeKey 由右侧「逐条处理」按行传入，保证多个属性各点各的。
      const className = String(targetKey || locator.ontology_object_key || '').trim()
      const attributeName = String(locator.attribute_key || '').trim()
      const node = findOntologyAttributeTreeNode(className, attributeName)
      if (!node) {
        message.warning(t('当前属性不在本体树中，无法打开属性编辑'))
        return
      }
      governanceTodoCenterOpen.value = false
      openWorkbenchAttributeEditor(node, { objectName: className })
      return
    }
    if (issueKind.includes('relationship') || issueKind === 'same_table_split_strategy_required' || locator.relationship_key || locator.relationship_name) {
      // 关系类问题 → 打开指定关系的编辑弹框，修正后可直接「校验物化规则」。
      // 除了 issue_kind 含 relationship / same_table_split 的关系问题，还要覆盖
      // 关系级但 issue_kind 无 relationship 字样的问题（如 semantic_only_evidence_missing），
      // 靠 locator 的关系键识别，避免落到兜底只「定位」却打不开关系编辑弹框。
      // targetKey 由右侧栏逐条处理按钮传入，保证多条关系各点各的
      const relationKey = String(targetKey || locator.relationship_key || '').trim()
        || String(item.rawTargets?.[0] || '').trim()
      const relation = relationKey
        ? (ontologyRelationships.value || []).find(rel => (
          String(rel.relationship_key || rel.relation_key || '').trim() === relationKey
        ))
        : null
      if (!relation) {
        message.warning(relationKey ? t('未找到关系「{0}」，可能已被删除或重命名', [relationKey]) : t('该问题没有可定位的关系，请通过 AI 处理或标记忽略'))
        return
      }
      governanceTodoCenterOpen.value = false
      const check = issueKind === 'relationship_definition_binding_pending'
        ? item.relationships?.find(row => String(row.relationship_key || '') === relationKey)
        : null
      graphCanvasRef.value?.openEditRelation?.(check ? {
        ...relation,
        relationship_compilation: { status: 'pending', dependencies: check.dependencies || [] },
      } : relation)
      return
    }
    if (issueKind.includes('identity')) {
      // 身份/唯一标识类问题 → 打开对象编辑弹框配置唯一标识字段；
      // identity_conflict 等源数据冲突没有本体对象，只定位来源字段。
      // targetKey 由右侧「逐条处理」逐对象传进来（一条待办聚合了多个对象时各点各的）。
      const className = String(targetKey || locator.ontology_object_key || locator.ontology_object_name || '').trim()
      if (className) {
        const cls = (ontologyClasses.value || []).find(item => ontologyClassMatches(item, className))
        if (cls) {
          governanceTodoCenterOpen.value = false
          graphCanvasRef.value?.openEditObject?.(cls)
          return
        }
      }
      governanceTodoCenterOpen.value = false
      handleOntologyIssueLocate(locator)
      return
    }
    if (issueKind === 'source_field_semantic_exception' || issueKind === 'source_field_coverage_incomplete') {
      // 字段覆盖弹框已合并到当前检查页，继续打开它会原地循环；进入数据来源处理来源字段。
      governanceTodoCenterOpen.value = false
      switchRailTab('data')
      await ensureWorkbenchRailTabLoaded('data')
      handleOntologyIssueLocate(locator)
      return
    }
    if (issueKind === 'source_schema_recognition_incomplete') {
      // 结构识别不完整是数据来源级问题：预填 AI 结构识别请求（用户确认后发送）
      const datasourceId = Number(locator.datasource_id || 0)
      if (!datasourceId) {
        message.warning(t('缺少数据来源信息，无法发起结构识别'))
        return
      }
      governanceTodoCenterOpen.value = false
      openAiConversationPanel()
      aiRuntimeStore.prefillWorkbenchInput(
        t('该数据来源尚未完成全量结构识别，请读取并识别其表结构与字段语义，完成结构识别后刷新工作台。'),
        {
          source: 'project_workbench.governance_todo',
          module: 'data_access',
          action: 'ai_recognize_schema',
          action_label: t('AI 识别数据来源结构'),
          requested_capability: 'recognize_datasource_schema',
          project_id: Number(projectId.value),
          ontology_id: currentOntologyId.value,
          datasource_id: datasourceId,
        },
      )
      message.success(t('已打开 AI 工作台并填入结构识别请求，确认后可发送处理'))
      return
    }
    if (issueKind === 'llm_structuring_candidate_unresolved') {
      // 已采纳的文本语义还没有形成可同步属性：预填 AI 承接请求（用户确认后发送）
      governanceTodoCenterOpen.value = false
      openAiConversationPanel()
      aiRuntimeStore.prefillWorkbenchInput(
        t('本体治理待办：{0}。请为已采纳的文本结构化字段创建稳定输出属性，并为每个输出补智能结构化映射；依据不足的改为暂缓/拒绝并写明理由。', [item.detail || item.title]),
        {
          source: 'project_workbench.governance_todo',
          module: 'ontology_modeling',
          action: 'resolve_llm_structuring_candidates',
          action_label: t('承接文本结构化输出'),
          project_id: Number(projectId.value),
          ontology_id: currentOntologyId.value,
        },
      )
      message.success(t('已打开 AI 工作台并填入文本结构化承接请求，确认后可发送处理'))
      return
    }
    if (issueKind === 'text_original_direct_mapping_missing') {
      // 文本字段决定「保留原文」，但原文属性或原文 direct 映射没落地：预填承接请求
      governanceTodoCenterOpen.value = false
      openAiConversationPanel()
      aiRuntimeStore.prefillWorkbenchInput(
        t('本体治理待办：{0}。请在对应对象上创建承载原文的本体属性，并为该源字段保存一条指向该属性的 direct 字段映射；不要用智能结构化派生映射代替原文直连映射。', [item.detail || item.title]),
        {
          source: 'project_workbench.governance_todo',
          module: 'ontology_modeling',
          action: 'resolve_original_direct_text_field',
          action_label: t('补齐原文直连映射'),
          project_id: Number(projectId.value),
          ontology_id: currentOntologyId.value,
        },
      )
      message.success(t('已打开 AI 工作台并填入原文直连承接请求，确认后可发送处理'))
      return
    }
    governanceTodoCenterOpen.value = false
    handleOntologyIssueLocate(locator)
    return
  }
  if (locator.type === 'scope_conflict') {
    await openRelationshipModelingScope(locator)
    return
  }
}

/**
 * 「生成并编译全部规则」的入口（原来在「映射率明细」弹框右上角；该弹框 2026-10-14 删除后保留函数本身，
 * 供需要它的地方直接调用）：确定性批量编译映射规则，直接调 batch_compile 接口（无 LLM、不经 Harness）。
 * 规则生成 100% 确定性覆盖所有映射类型（simple + 结构化复杂 + llm_structuring）；
 * 缺结构化参数进 rejected_items 是上游字段映射未落盘意向的数据缺口（在字段映射阶段补齐，不是规则生成阶段调 LLM）。
 */
function handleMappingCoveragePrimaryAction() {
  runDeterministicBatchCompile({ generationScope: 'ontology' })
}

async function runDeterministicBatchCompile(options = {}) {
  const pid = Number(projectId.value || 0)
  const oid = Number(currentOntologyId.value || 0)
  if (!pid || !oid) {
    message.warning(t('缺少项目或本体模型，无法生成映射规则'))
    return
  }
  const hide = message.loading(t('正在批量编译映射规则…'), 0)
  try {
    const res = await api.ontology.batchCompileMappingRules(pid, oid, {
      generation_scope: options.generationScope || 'ontology',
      target_entity_key: options.targetEntityKey || undefined,
      target_mapping_definition_id: options.targetMappingDefinitionId || undefined,
      ...(options.regenerate ? { mapping_types: ['identity'] } : {}),
      needs_rule_generation_only: !options.regenerate,
    })
    const data = res?.data || res || {}
    const generated = Number(data.generated_count ?? 0)
    const unchanged = Number(data.unchanged_count ?? 0)
    const rejected = Number(data.rejected_count ?? 0)
    const validation = data.validation || {}
    const failed = Array.isArray(validation.failed_mapping_definition_ids) ? validation.failed_mapping_definition_ids.length : 0
    hide()
    if (generated + unchanged === 0 && rejected === 0) {
      message.info(t('没有可编译的映射规则（可能已全部编译或缺少来源字段）'))
      return
    }
    const parts = []
    if (generated) parts.push(t('编译 {0} 条规则', [generated]))
    if (unchanged) parts.push(t('{0} 条复用已有规则', [unchanged]))
    if (rejected) parts.push(t('{0} 条未生成（缺结构化意向或已有自定义规则）', [rejected]))
    if (failed) parts.push(t('{0} 条新规则用样例试跑时未通过', [failed]))
    if (rejected || failed) {
      message.warning(t('{0}。去「发布检查」逐条处理，或在属性详情里补齐字段映射与转换规则。', [parts.join('，')]), 8)
    } else {
      message.success(parts.join('，'), 5)
    }
    // 刷新映射定义与工作台资源，并立即刷新右上角治理待办——规则编译产物会改变
    // 可执行规则/字段覆盖等发布门禁条目，不能让待办停在旧值；与较重的资源重载并行。
    await loadFieldMappingDefinitions(pid, oid)
    await Promise.all([
      loadWorkbenchResources({ refreshOntology: false }),
      loadGovernanceTodos({ force: true }).catch(() => null),
    ])
  } catch (error) {
    hide()
    const detail = error?.response?.data?.detail || error?.data?.detail
    const msg = (detail && typeof detail === 'object') ? (detail.message || t('批量编译失败')) : (detail || error?.message || t('批量编译失败'))
    message.error(msg)
  }
}

// 原来只挂在「字段覆盖」弹框上；弹框 2026-10-14 删除后，这类动作用户直接在发布检查里点（保留函数以防其它入口调用）。
async function handleCoverageModalAction(action) {
  if (action.key === 'open_batch_field_mapping') {
    openManualModelingWorkbenchAtFieldMapping(null)
    return
  }
  await handleDrawerAction(action)
}

// 用户 2026-09-30：字段覆盖弹框里的问题清单已收敛到「发布检查」；
// 2026-10-14 弹框本身也删了 —— 这个入口仍然有用（纯跳发布检查）。
function handleCoverageOpenGovernance() {
  openGovernanceTodoCenter()
}

async function openTableDataPreview(node, event) {
  event?.stopPropagation?.()
  const tableNode = resolveTreeSlotNode(node)
  if (!tableNode || (tableNode.nodeType || resolveNodeType(tableNode)) !== 'table') return
  selectedWorkbenchResource.value = null
  selectedTreeKey.value = tableNode.key
  selectedTreeNode.value = tableNode
  sourceDataPreviewRowIndex.value = -1
  sourceDataPreviewOpen.value = true
}

function openSourceChangeDetail(change = null) {
  if (!change || !change.id) return
  selectedSourceChange.value = change
  sourceChangeDetailOpen.value = true
}

async function handleChangeListBatch({ action = '', rows = [] } = {}) {
  const ids = (rows || []).map(row => Number(row.id)).filter(Boolean)
  if (!ids.length) return
  if (action === 'ignore') {
    const confirmed = await new Promise(resolve => {
      Modal.confirm({
        title: t('批量忽略 {0} 条变更？', [ids.length]),
        content: t('忽略后这些变更不再参与本体融合与发布检查，之后可以在变更详情里重新打开。'),
        okText: t('批量忽略'),
        cancelText: t('取消'),
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      })
    })
    if (!confirmed) return
    try {
      await Promise.all(ids.map(id => api.dataAccess.handleChange(id, projectId.value, 'ignore')))
      message.success(t('已忽略 {0} 条变更', [ids.length]))
      await loadWorkbenchChanges(projectId.value)
      await loadWorkbenchResources()
    } catch (error) {
      message.error(error?.response?.data?.detail?.message || error?.response?.data?.detail || error?.message || t('批量忽略失败'))
    }
    return
  }
  if (action === 'ai') {
    await mergeSelectedChangesWithAi(ids)
  }
}

async function handleSourceChangeDetailChanged() {
  await loadWorkbenchChanges(projectId.value)
  await loadWorkbenchResources()
}

async function switchConversation(conversationId) {
  if (!conversationId) {
    aiRuntimeStore.workbenchConversationId = null
    await router.replace({
      query: { ...route.query, conversation_id: undefined },
    })
    return
  }
  try {
    await aiRuntimeStore.switchWorkbenchConversation(conversationId)
    // 用户 2026-10-19（真机竞态）：等待期间项目范围可能已切换（activeId 被 resetConversationScope 复位），
    // 此时不能再把旧会话写回**新路由**（会变成 /start?conversation_id=... 或写到下一个项目上）。
    if (String(aiRuntimeStore.workbenchConversationId || '') !== String(conversationId)) return
    await router.replace({
      query: { ...route.query, conversation_id: conversationId },
    })
  } catch (error) {
    console.error('Failed to switch conversation:', error)
    message.error(aiRuntimeStore.error || t('切换会话失败'))
  }
}

function createConversation() {
  return aiRuntimeStore.createNewWorkbenchConversation({
    projectId: projectId.value || undefined,
    projectName: projectStore.currentProject?.name,
    routeName: String(route.name || ''),
    routePath: route.fullPath,
    module: 'ontology_modeling',
  })
}

function openScheduledTaskEditor(payload = {}) {
  scheduledTaskPrefill.value = {
    ...payload,
    name: payload.name || '项目定时 AI 任务',
    template_key: payload.template_key || 'custom_instruction',
    instruction: payload.instruction || '',
    resource_refs: [],
    entry_context: payload.entry_context || {},
    authorized_capabilities: [],
    max_retries: 1,
    enabled: true,
  }
  scheduledTaskEditorOpen.value = true
}

function openScheduledTaskManager() {
  if (typeof openProjectTaskCenter === 'function') openProjectTaskCenter('scheduled')
}

async function handleScheduledTaskSaved() {
  closeScheduledTaskEditor()
  await nextTick()
  openScheduledTaskManager()
}

function closeScheduledTaskEditor() {
  scheduledTaskEditorOpen.value = false
  scheduledTaskPrefill.value = {}
}

function switchWorkbenchModule(view) {
  const nextView = normalizeWorkbenchModule(view)
  if (String(route.query.view || '') === nextView) return
  router.replace({
    name: 'project-workbench',
    params: route.params,
    query: { ...route.query, view: nextView },
  })
}

async function bootstrapWorkbench() {
  const pid = Number(projectId.value || 0)
  if (!pid || !localStorage.getItem('accessToken')) {
    workbenchLoadCoordinator.invalidate()
    workbenchInitialLoading.value = false
    projectStore.finishProjectSwitch(pid)
    return
  }
  if (isWorkbenchCanvasModule.value) workbenchInitialLoading.value = true
  return workbenchLoadCoordinator.run(`project:${pid}`, async (lifecycle) => {
    const isCurrent = () => isWorkbenchProjectCurrent(pid, lifecycle)
    if (!isCurrent()) return
    projectStore.setCurrentProject(pid)
    resetWorkbenchProjectScopedState()
    const shellPromise = aiRuntimeStore.loadWorkbenchShell({ projectId: pid }).catch((error) => {
      if (isCurrent()) console.error('Failed to load workbench conversations:', error)
      return null
    })
    const requestedConversationId = requestedConversationIdFromRoute()
    // 会话正文和持久化 Agent 状态独立于画布首屏资源；Shell 列表返回后
    // 立即加载路由指定会话，避免本体请求变慢时遮住询问卡或执行计划。
    const requestedConversationPromise = shellPromise.then(async () => {
      if (
        !isCurrent()
        || !requestedConversationId
        || requestedConversationId.startsWith('draft_')
        || requestedConversationId !== requestedConversationIdFromRoute()
      ) return null
      try {
        return await aiRuntimeStore.switchWorkbenchConversation(requestedConversationId)
      } catch (error) {
        if (isCurrent()) console.error('Failed to open requested conversation:', error)
        return null
      }
    })
    try {
      await loadWorkbenchFirstPaintResources(pid, lifecycle)
      if (isCurrent()) {
        await applyOntologyEntryContext(pid, lifecycle)
      }
      /**
       * 用户 2026-09-29：本体对象树是从模型**派生**的，必须在这里显式重建一次。
       * 原因：本函数开头的 resetWorkbenchProjectScopedState() 会把所有树分组清空；
       * 而同一项目二次加载时模型对象引用未变，`watch(ontologyModelJson)` 不会再触发，
       * objects 分组就永久留空（真机复现：.tree-node-name 计数 0，数据来源页同结构树却正常）。
       */
      if (isCurrent() && ontologyClasses.value.length) replaceOntologyDerivedTreeGroups()
    } finally {
      if (isCurrent()) {
        workbenchInitialLoading.value = false
        projectStore.finishProjectSwitch(pid)
      }
    }
    if (!isCurrent()) return
    void hydrateWorkbenchBackgroundResources(pid, lifecycle)
    await requestedConversationPromise
  })
}

let conversationRouteRequestVersion = 0

function requestedConversationIdFromRoute() {
  return String(
    Array.isArray(route.query.conversation_id)
      ? route.query.conversation_id[0]
      : route.query.conversation_id || '',
  ).trim()
}

async function syncRequestedConversationFromRoute() {
  const requestVersion = ++conversationRouteRequestVersion
  const requestedConversationId = requestedConversationIdFromRoute()
  const targetProjectId = Number(projectId.value || 0)
  if (!targetProjectId) return
  if (!requestedConversationId || requestedConversationId.startsWith('draft_')) return
  if (requestedConversationId === String(aiRuntimeStore.workbenchConversationId || '').trim()) return
  try {
    // 列表里已有这条会话就不必再拉一次列表（用户 2026-09-25：点开会话不该刷新左侧列表）；
    // 只有深链指向一条本地列表里没有的会话时，才需要先取列表把它找出来。
    const knownLocally = (aiRuntimeStore.workbenchConversationList || [])
      .some((item) => String(item?.conversation_id || '') === requestedConversationId)
    if (!knownLocally) {
      await aiRuntimeStore.fetchWorkbenchConversationList({ projectId: targetProjectId })
    }
    if (
      requestVersion !== conversationRouteRequestVersion
      || targetProjectId !== Number(projectId.value || 0)
      || requestedConversationIdFromRoute() !== requestedConversationId
    ) return
    await aiRuntimeStore.switchWorkbenchConversation(requestedConversationId)
  } catch (error) {
    if (requestVersion !== conversationRouteRequestVersion) return
    console.error('Failed to open requested conversation:', error)
    message.error(aiRuntimeStore.error || t('打开定时任务会话失败'))
  }
}

let appliedOntologyEntryContextId = ''
async function applyOntologyEntryContext(projectIdValue = projectId.value, lifecycle = null) {
  const pid = Number(projectIdValue || 0)
  const isCurrent = () => isWorkbenchProjectCurrent(pid, lifecycle)
  const contextId = normalizeEntryContextId(route.query.entry_context)
  if (!contextId || contextId === appliedOntologyEntryContextId || !pid || !isCurrent()) return
  try {
    const entryContext = await api.sso.getEntryContext(contextId)
    if (!isCurrent()) return
    const entryView = resolveOntologyEntryWorkbenchView(entryContext, pid)
    appliedOntologyEntryContextId = contextId
    if (!entryView) return
    activeRailTab.value = entryView.railTab
    activeWorkbenchGraphView.value = entryView.graphView
    lastKnownWorkbenchGraphView.value = entryView.graphView
    const className = resolveOntologyClassLocator(entryContext, pid)
    if (!className) return
    const ontologyTreeNode = findOntologyObjectTreeNode(className)
    if (ontologyTreeNode) {
      selectedTreeKey.value = ontologyTreeNode.key
      selectedTreeNode.value = ontologyTreeNode
      const nextFocus = buildStructureFocusFromTreeNode(ontologyTreeNode)
      structureFocus.value = { ...nextFocus, _focusRevision: ++structureFocusRevision.value }
      await nextTick()
      scrollTreeNodeIntoView(ontologyTreeNode.key)
      message.info(t('已定位问数对象：{0}', [className]))
      return
    }
    message.info(t('问数目标对象“{0}”尚未在当前本体中找到', [className]))
  } catch (error) {
    console.warn('Failed to resolve Wenshu ontology entry context:', error)
  }
}

function startResize(kind, event) {
  if (kind === 'left' && !leftResourcePaneVisible.value) return
  resizeState.value = {
    kind,
    startX: event.clientX,
    startY: event.clientY,
    leftWidth: leftWidth.value,
    aiWidth: aiWidth.value,
  }
  document.addEventListener('mousemove', onResize)
  document.addEventListener('mouseup', stopResize)
  event.preventDefault()
}

function onResize(event) {
  const state = resizeState.value
  if (!state) return
  const dx = event.clientX - state.startX
  if (state.kind === 'left' && leftResourcePaneVisible.value) leftWidth.value = clamp(state.leftWidth + dx, 240, 420)
  if (state.kind === 'ai') {
    // AI 面板在左时向右拖（dx>0）加宽，在右时向左拖（dx<0）加宽。
    aiWidth.value = clamp(state.aiWidth + (aiPanelPosition.value === 'left' ? dx : -dx), 380, 680)
  }
}

function stopResize() {
  resizeState.value = null
  document.removeEventListener('mousemove', onResize)
  document.removeEventListener('mouseup', stopResize)
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}

watch(projectId, () => {
  conversationRouteRequestVersion += 1
  appliedOntologyEntryContextId = ''
  void bootstrapWorkbench()
}, { immediate: true })

watch(() => route.query.conversation_id, () => {
  void syncRequestedConversationFromRoute()
})

// 通知/外部深链：?quality_run_id=xxx 自动打开对应质量评估结果
let observedQualityRunDeepLink = ''
watch(() => route.query.quality_run_id, (value) => {
  const runId = String(Array.isArray(value) ? value[0] : value || '').trim()
  if (!runId || runId === observedQualityRunDeepLink) return
  observedQualityRunDeepLink = runId
  void openQualityRunModalForRun(runId, {
    datasourceId: Number(
      Array.isArray(route.query.datasource_id) ? route.query.datasource_id[0] : route.query.datasource_id || 0,
    ) || null,
  })
}, { immediate: true })

watch(() => route.query.entry_context, () => {
  appliedOntologyEntryContextId = ''
  void applyOntologyEntryContext()
})

watch([manualCheckOpenRequest, projectId, () => route.name], () => {
  if (route.name !== 'project-workbench' || !consumeManualCheckOnOpen(projectId.value)) return
  openGovernanceTodoCenter('')
  void triggerPublishCheck()
}, { immediate: true })

// 深链只打开检查窗口，清理参数后不再重复打开。
watch(() => route.query.governance_todos, (value) => {
  const requested = String(Array.isArray(value) ? value[0] : value || '').trim()
  if (!requested) return
  openGovernanceTodoCenter('')
  router.replace({
    query: { ...route.query, governance_todos: undefined },
  }).catch(() => null)
}, { immediate: true })

watch([changeTodoOpenRequest, projectId, () => route.name], () => {
  if (route.name !== 'project-workbench' || !consumeChangeTodosOnOpen(projectId.value)) return
  openChangeTodoCenter()
}, { immediate: true })

// 分享链接仍支持打开变更待办，点击入口使用项目级意图。
watch(() => route.query.change_todos, (value) => {
  const requested = String(Array.isArray(value) ? value[0] : value || '').trim()
  if (!requested) return
  openChangeTodoCenter()
  router.replace({
    query: { ...route.query, change_todos: undefined },
  }).catch(() => null)
}, { immediate: true })

// 项目顶部栏「数据质量中心」入口深链：?quality_center=1 自动打开质量中心并清除参数
// 数据树是懒加载的（左侧栏默认在“知识”栏），必须先确保数据栏加载，再打开弹框，
// 否则弹框会拿到空的数据来源列表。
function openQualityCenterWhenReady() {
  if (qualityCenterDatasources.value.length) {
    openQualityCenter()
    return
  }
  const stop = watch(qualityCenterDatasources, (list) => {
    if (list.length) {
      stop()
      openQualityCenter()
    }
  })
  window.setTimeout(() => {
    stop()
    openQualityCenter()
  }, 10000)
}

watch(() => route.query.quality_center, (value) => {
  const requested = String(Array.isArray(value) ? value[0] : value || '').trim()
  if (!requested) return
  router.replace({
    query: { ...route.query, quality_center: undefined },
  }).catch(() => null)
  void ensureWorkbenchRailTabLoaded('data').then(() => openQualityCenterWhenReady())
}, { immediate: true })

// 用户 2026-10-19：项目列表每行「导出为本体行业模板」通过 `?export_industry_template=1` 深链进来。
// 发布模板需要工作台已加载本体（对象/关系清单），所以等本体就绪后再打开弹框；弹框内可选行业与范围。
watch(() => route.query.export_industry_template, (value) => {
  const requested = String(Array.isArray(value) ? value[0] : value || '').trim()
  if (!requested) return
  router.replace({
    query: { ...route.query, export_industry_template: undefined },
  }).catch(() => null)
  let attempts = 0
  const tryOpenWhenReady = () => {
    attempts += 1
    if (currentOntologyId.value && ontologyClasses.value.length) {
      openModelLibraryImportModal()
      return
    }
    // 本体加载有网络延迟：最多等 ~20s，等不到就让用户自己从工作台重试（不无限轮询）
    if (attempts <= 40) window.setTimeout(tryOpenWhenReady, 500)
  }
  window.setTimeout(tryOpenWhenReady, 300)
}, { immediate: true })

// Keep the persisted conversation in the URL even when a draft becomes a
// real conversation after the first message, so refresh restores the same
// transcript and Agent tabs.
watch(activeConversationId, (conversationId) => {
  /**
   * 用户 2026-10-19：**切项目范围时不能让这里回写 URL**。
   * 左栏「切项目 / 不选择项目」会先 `resetConversationScope()`（activeId→null）再 `router.push`，
   * 而本 watch 会在下个微任务 `router.replace` 去掉 `conversation_id` —— 这条 replace 会把
   * 还没走完守卫的 push 取消掉（真机：第一次点切项目 / 不选择项目页面毫无变化，再点一次才行）。
   * 目标路由自己带着正确的 query，这次同步没有意义，直接跳过。
   */
  if (aiRuntimeStore.isConversationScopeResetting()) return
  const normalized = String(conversationId || '').trim()
  const persistedConversationId = normalized && !normalized.startsWith('draft_')
    ? normalized
    : ''
  const currentConversationId = String(
    Array.isArray(route.query.conversation_id)
      ? route.query.conversation_id[0]
      : route.query.conversation_id || '',
  ).trim()
  if (currentConversationId === persistedConversationId) return
  void router.replace({
    query: {
      ...route.query,
      conversation_id: persistedConversationId || undefined,
    },
  }).catch(() => null)
})

watch([activeWorkbenchModule, () => route.query.canvas], ([module, canvas]) => {
  if (module !== 'ontology') return
  const requestedView = String(
    Array.isArray(route.query.view) ? route.query.view[0] : route.query.view || '',
  ).toLowerCase()
  if (requestedView === 'rules') {
    // 映射规则画布已删除（用户 2026-11-25）：老链接 ?view=rules 归到本体模型的关系图谱。
    void router.replace({
      query: {
        ...route.query,
        view: 'ontology',
        canvas: undefined,
      },
    }).catch(() => null)
    return
  }
  if (requestedView === 'todo' || requestedView === 'governance') {
    void router.replace({
      query: {
        ...route.query,
        view: 'ontology',
      },
    }).catch(() => null)
    openGovernanceTodoCenter()
    return
  }
  const requestedCanvas = String(Array.isArray(canvas) ? canvas[0] : canvas || '').toLowerCase()
  // 映射规则画布已删除（用户 2026-11-25）：历史 ?canvas=mapping 直接清掉参数，停在本体模型面板。
  if (requestedCanvas === 'mapping') {
    void router.replace({
      query: {
        ...route.query,
        canvas: undefined,
      },
    }).catch(() => null)
  }
}, { immediate: true })

watch(() => route.query.view, (view) => {
  const normalized = String(Array.isArray(view) ? view[0] : view || '').toLowerCase()
  if (normalized !== 'report') return
  activeRailTab.value = 'objects'
  // 用户 2026-09-30：建模报告弹框已并入「发布检查」（分数 + 同一份问题清单）。
  // 老链接 ?view=report 不再打开已移除的弹框，改为把用户送到发布检查，链接不失效。
  openGovernanceTodoCenter()
}, { immediate: true })

watch(governanceTab, (tab) => {
  // 版本历史与变更记录走弹框会话级缓存：openGovernanceModal 已负责首次拉取，这里只兜底其它入口，避免切 TAB 重复请求
  if (['working', 'candidates', 'published'].includes(tab)) void fetchWorkbenchVersionHistoryCached().catch(() => null)
  if (tab === 'working') void loadWorkbenchChangesCached().catch(() => null)
})

watch(rightPanelMode, mode => {
  if (mode !== 'inspector') return
  if (!effectiveInspectorTabKeys.value.includes(inspectorTab.value)) {
    inspectorTab.value = effectiveInspectorTabKeys.value[0] || 'detail'
  }
  resourcePanelOpen.value = true
  rightPanelMode.value = 'ai'
})

watch(selectedSourceFieldKey, key => {
  clearAllFieldAdvicePollTimers()
  // 不自动生成 AI 处理建议：只清理轮询，建议由用户在详情浮框中主动点击生成
  void key
})

/**
 * 本体树结构签名（用户 2026-10-21："页面很卡"）。
 *
 * 原来 `watch(ontologyModelJson, { deep: true })`：3261 属性的模型每次写入都会让 Vue
 * 深度遍历整个模型（属性 metadata/raw 全在内），单次成本极高。树重建只关心
 * "对象/属性数量/域/显示名"这些结构信息，这里只基于它们拼一个轻量签名；
 * 签名不变（例如只改描述、只写属性样例）就不重建树。
 */
const ontologyTreeSignature = computed(() => {
  const graph = ontologyModelJson.value || {}
  const classes = Array.isArray(graph.classes) ? graph.classes : []
  const classSignature = classes.map((item) => {
    const attributes = Array.isArray(item?.attributes) ? item.attributes.length : 0
    return [
      String(item?.class_name || ''),
      String(item?.display_name || item?.name_zh || item?.nickname || ''),
      String(item?.domain_key || item?.domain || ''),
      attributes,
    ].join(':')
  }).join('|')
  const relationships = Array.isArray(graph.relationships) ? graph.relationships.length : 0
  const domains = Array.isArray(graph.domains) ? graph.domains.length : 0
  return `${classSignature}#${relationships}#${domains}`
})
let ontologyTreeSyncTimer = 0
watch(ontologyTreeSignature, () => {
  if (ontologyTreeSyncTimer) window.clearTimeout(ontologyTreeSyncTimer)
  ontologyTreeSyncTimer = window.setTimeout(() => {
    ontologyTreeSyncTimer = 0
    replaceOntologyDerivedTreeGroups()
    ensureSelectedTreeKey()
  }, 120)
})

// ── 项目三栏壳桥接（方案 §10.8）──
// AI 会话面已搬到三栏壳的中栏，本工作台在右栏。原先把 AI 面板当子组件直接接线的
// 三类交互（建模动作 / 定时任务入口 / 建模计划上下文）改经壳提供的 bridge 转发，
// 保证搬家后功能不丢。壳不存在时（如单测直接挂载本组件）全部降级为 no-op。
const projectShellBridge = inject('projectShellBridge', null)
let unsubscribeShellBridge = null

watch(
  modelingPlanContext,
  (context) => {
    projectShellBridge?.setModelingPlanContext?.(context)
  },
  { immediate: true, deep: true },
)

// AI 会话面在中栏，但页面上下文由本工作台按当前选中资源算出来：
// 必须一起送进桥，否则中栏的 AI 会丢掉页面上下文（WorkbenchRightPanel 读 props.pageContext）。
watch(
  activeWorkbenchPageContext,
  (context) => {
    projectShellBridge?.setPageContext?.(context)
  },
  { immediate: true, deep: true },
)

// 能力位同步到三栏壳：左栏「数据来源」行的 ⋯ 菜单要按「管理建模范围」的同一口径显示/隐藏。
watch(
  modelingScopeCanEdit,
  (canEdit) => {
    projectShellBridge?.setCapabilities?.({ modelingScopeCanEdit: canEdit })
  },
  { immediate: true },
)

// 当前模块 tab 同步到三栏壳：标签栏右侧的「+」创建动作按模块取（深链 ?tab= 时面板标签可能不一致）。
watch(
  activeRailTab,
  (tab) => {
    projectShellBridge?.setCapabilities?.({ activeModuleTab: tab })
  },
  { immediate: true },
)

onMounted(() => {
  unsubscribeShellBridge = projectShellBridge?.registerWorkbenchHandlers?.({
    modelingAction: handleWorkbenchModelingAction,
    openScheduledTasks: openScheduledTaskManager,
    saveAsSchedule: openScheduledTaskEditor,
    // 「问题清单」入口从画布顶部的子视图条移到左栏菜单（用户 2026-09-25）
    openOntologyIssues: openOntologyIssuesView,
    // 面板级业务动作（用户 2026-09-25）：创建类动作从资源树顶部上提到右栏标签栏的 + 下拉，
    // 项目级配置（变更策略 / 建模范围）挂到左栏「数据来源」菜单行，两者都经这里回到工作台的既有处理器。
    panelAction: action => handleWorkbenchPrimaryAction(action),
    openModelingScope: () => openModelingScope(null),
  }) || null
})

onUnmounted(() => {
  if (typeof unsubscribeShellBridge === 'function') unsubscribeShellBridge()
  unsubscribeShellBridge = null
})

// 刷新/分享链接回到画布（P1-4）：URL 带 ?modeling=1 就自动打开。
// 用 watch(immediate) 而不是只在 onMounted 读一次 —— 挂载时 route.query 可能还没就绪，
// 实测那样会"链接里参数明明在、页面却不动"。
watch(() => route.query?.modeling, () => restoreCanvasFromUrl(), { immediate: true })

onMounted(() => {
  dataAccessStore.fetchConnectors(projectId.value)
  void authzStore.ensureLoaded()
  unsubscribeWorkbenchRefresh = workbenchRefreshOrchestrator.subscribe()
  // 用户 2026-10-19：跨面板变更（资料库上传/删除等）→ 按域刷新工作台资源树；
  // AI 业务刷新仍走上面的 orchestrator，两者按 origin 分开，不会重复刷。
  unsubscribeProjectDataRefresh = subscribeProjectDataRefresh(handleProjectDataRefresh)
})

onUnmounted(() => {
  lifecycleRefresh.invalidate()
  workbenchLoadCoordinator.invalidate()
  backgroundHydrationState = { key: '', promise: null }
  if (typeof unsubscribeWorkbenchRefresh === 'function') unsubscribeWorkbenchRefresh()
  unsubscribeWorkbenchRefresh = null
  if (typeof unsubscribeProjectDataRefresh === 'function') unsubscribeProjectDataRefresh()
  unsubscribeProjectDataRefresh = null
  clearAllFieldAdvicePollTimers()
  stopResize()
  stopQualityRunPolling()
})
</script>

<template>
  <div
    class="project-workbench"
    :class="workbenchRootClasses"
    :style="workbenchStyle"
  >
      <!-- 用户 2026-09-25：顶栏只服务画布列（项目级动作），因此不再是"跨满整行的一条"，
           而是搬进 grid 内、只占画布列的第一行；左树列跨两行 → 树通到顶部。 -->
      <div class="workbench-grid" :style="workbenchStyle">
      <!-- 用户 2026-09-30：**数据来源模块的两个 TAB**（数据来源树 / 数据来源画布）——
           占网格第 1 行整行；选中"树"时树占满中栏、选中"画布"时画布占满中栏。 -->
      <WorkbenchModuleToolbar
        v-if="workbenchModuleToolbarActions.length"
        :actions="workbenchModuleToolbarActions"
        :aria-label="$t('模块功能')"
        @run="handleWorkbenchModuleToolbarAction"
      />
      <WorkbenchSkeleton v-if="shouldShowWorkbenchSkeleton" />

      <WorkbenchResourceSidebar
      v-if="!workbenchModuleEmptyPage && !shouldShowWorkbenchSkeleton"
      :resource-tabs="resourceTabs"
      :resource-navigation-groups="sidebarNavigationGroups"
      :active-rail-tab="activeRailTab"
      :resource-pane-visible="leftResourcePaneVisible"
      :resource-loading="resourceLoading"
      :refreshing="resourceLoading"
      :active-tree-data="activeTreeData"
      :source-change-nodes="activeRailTab === 'data' ? sourceTreeChangeProjection.nodes : []"
      :source-change-focus="sourceTreeChangeFocus"
      @open-structure-changes="openTreeStructureChanges"
      :ontology-classes="ontologyClasses"
      :active-expanded-keys="activeExpandedKeys"
      :selected-keys-for-tree="selectedKeysForTree"
      :get-rail-tab-badge="getRailTabBadge"
      :render-rail-icon-key="renderRailIconKey"
      :get-tree-node-type="getTreeNodeType"
      :get-tree-node-domain-color="getTreeNodeDomainColor"
      :get-tree-node-icon-key="getTreeNodeIconKey"
      :get-tree-node-title="getTreeNodeTitle"
      :get-tree-node-meta-text="getTreeNodeMetaText"
      :get-tree-node-subtitle="getTreeNodeSubtitle"
      :compact-tree-subtitle="compactTreeSubtitle"
      :get-tree-mapping-chip-tooltip="getTreeMappingChipTooltip"
      :is-tree-field-mapped="isTreeFieldMapped"
      :is-tree-field-ignored="isTreeFieldIgnored"
      :should-show-tree-change-badge="shouldShowTreeChangeBadge"
      :get-tree-change-summary="getTreeChangeSummary"
      :get-tree-change-badge-title="getTreeChangeBadgeTitle"
      :get-tree-change-badge-label="getTreeChangeBadgeLabel"
      :get-tree-type-review-count="getTreeTypeReviewCount"
      :get-tree-type-review-badge-label="getTreeTypeReviewBadgeLabel"
      :get-tree-type-review-badge-tooltip="getTreeTypeReviewBadgeTooltip"
      :get-tree-identity-badges="getTreeIdentityBadges"
      :get-tree-readiness-badges="getTreeReadinessBadges"
      :get-tree-readiness-overflow-badges="getTreeReadinessOverflowBadges"
      :is-ontology-action-node="isOntologyActionNode"
      :ontology-locks="ontologyLocks"
      :attribute-source-focus="attributeSourceFocus"
      :modeling-scope-can-edit="modelingScopeCanEdit"
      :batch-validating-relations="batchValidatingRelations"
      :can-edit-ontology="governancePermissions.canEdit"
      @switch-rail-tab="switchRailTab"
      @toggle-resource-pane="toggleLeftResourcePane"
      @refresh="handleManualWorkbenchRefresh"
      @tree-action="handleTreeAction"
      @tree-expand="handleTreeExpand"
      @tree-select="handleTreeSelect"
      @tree-title-click="handleWorkbenchTreeTitleClick"
      @tree-node-drag-start="handleTreeNodeDragStart"
      @tree-mapping-chip-click="handleTreeMappingChipClick"
      @type-review-click="handleTreeTypeReviewClick"
      @identity-review-click="handleTreeIdentityClick"
      @identity-bulk-adopt="handleBulkAdoptIdentityCandidates"
      @datasource-row-action="handleWorkbenchDatasourceRowAction"
      @table-row-action="handleTableRowAction"
      :selected-source-table-keys="sourceTableSelectionKeys"
      :source-table-map-enabled="datasourceActionContext.canManage"
      @quick-map-source-tables="handleQuickMapSourceTables"
      @map-selected-source-tables="handleMapSelectedSourceTables"
      @clear-source-table-selection="clearSourceTableSelection"
      @open-excluded-tables="openExcludedTablesModal"
      @modeling-scope-action="openModelingScope"
      @manage-modeling-scope="() => openModelingScope(null)"
      @knowledge-action="handleKnowledgeAction"
      @knowledge-row-action="handleKnowledgeRowAction"
      @analytics-semantic-action="handleAnalyticsSemanticAction"
      @question-action="handleQuestionAction"
      @upload-file-datasource="openFileDatasourceUploadModal"
      @workbench-primary-action="handleWorkbenchPrimaryAction"
      @open-table-data-preview="openTableDataPreview"
      @ontology-tree-row-action="handleOntologyTreeRowAction"
      @ontology-lock-batch="handleOntologyLockBatch"
      @ontology-lock-manage="openOntologyLockManage"
      @source-focus-prev="switchAttributeSourceFocus(-1)"
      @source-focus-next="switchAttributeSourceFocus(1)"
      @module-action="handleWorkbenchModuleToolbarAction"
        @batch-delete="handleBatchDelete"
      @batch-delete-all="handleBatchDeleteAll"
      @batch-validate-relations="handleBatchValidateRelationshipConnections"
      @delete-ontology-model="handleDeleteOntologyModel"
    />

      <div
      class="panel-resize-handle left-panel-resize-handle"
      :class="{ disabled: !leftResourcePaneVisible }"
      @mousedown="startResize('left', $event)"
    />

      <main
        class="canvas-shell"
        :data-ai-guide="workbenchCanvasGuideKey"
        :style="{
          '--workbench-canvas-overlay-right': shouldShowResourceDetailPanel ? '432px' : '12px',
        }"
      >
        <!-- 资源栏收起/展开（用户 2026-09-25 恢复；所有模块统一）。
             按钮必须留在画布侧：资源栏收起时它自己是 display:none，展开入口不能放在里面。
             用户 2026-09-29：与左树同一判据 —— 没有左树（问数语义/知识资产/空数据来源等）就不显示这个按钮，
             免得出现"点了没反应"的按钮。 -->
        <a-tooltip
          v-if="!workbenchModuleEmptyPage && !shouldShowWorkbenchSkeleton"
          :title="leftResourcePaneVisible ? $t('收起资源列表') : $t('展开资源列表')"
        >
          <button
            type="button"
            class="resource-pane-toggle"
            :aria-label="leftResourcePaneVisible ? $t('收起资源列表') : $t('展开资源列表')"
            :aria-expanded="leftResourcePaneVisible ? 'true' : 'false'"
            @click="toggleLeftResourcePane"
          >
            <LeftOutlined v-if="leftResourcePaneVisible" />
            <RightOutlined v-else />
          </button>
        </a-tooltip>

        <!-- 子视图条已移除（用户 2026-09-25）：本体模型面板直接显示画布；
             问答验证走左侧资源树，问题清单走左栏菜单项。 -->
        <WorkbenchOntologyGraph
        v-if="!shouldShowWorkbenchSkeleton"
        ref="graphCanvasRef"
        @open-modeling-report="modelingReportModalOpen = true"
        :style="{ display: showIssuesPanel ? 'none' : '' }"
        :project-id="projectId"
        :graph-view="activeWorkbenchGraphView"
        :governance-issue-flags="governanceGraphFlags"
        :ontology-locks="ontologyLocks"
            :selected-source-field-key="selectedSourceFieldKey"
            :selected-source-table-key="selectedSourceTableKey"
            :highlighted-source-table-keys="highlightedSourceTableKeys"
            :highlighted-source-field-keys="highlightedSourceFieldKeys"
            :selected-ontology-object-name="selectedOntologyObjectName"
        :selected-ontology-relation-key="selectedOntologyRelationKey"
        :selected-ontology-relation-group-key="selectedOntologyRelationGroupKey"
        :relation-domain-filter="relationDomainFilter"
        :maximized="workbenchLayoutStore.rightMaximized"
        :mapping-definitions="effectiveMappingDefinitions"
         :relation-mapping-definitions="fieldMappingRawDefinitions"
        :source-schema-tables="sourceSchemaTables"
        :datasource-count="workbenchDatasourceCount"
        :knowledge-count="workbenchKnowledgeCount"
        :external-affected-class-names="graphAffectedClassNames"
        :focused-asset-type="focusedKnowledgeGraphAssetType"
        :focused-asset-key="focusedKnowledgeGraphAssetKey"
        :show-knowledge-graph-tab="showTransientKnowledgeGraphTab"
        :knowledge-assets="knowledgeAssets"
        :flow-open-request="flowOpenRequest"
        :analytics-semantic-assets="analyticsSemanticAssets"
        :selected-analytics-semantic-key="focusedAnalyticsSemanticAssetKey"
        :question-summary="questionWorkbenchSummary"
        :question-support-stats="questionSupportStats"
        :selected-question-tree-key="selectedTreeKey"
        :governance-state-label="ontologyDraftStateLabel"
        :governance-lifecycle-hint="ontologyVersionHint"
        :governance-lifecycle-tone="ontologyLifecycleTone"
        :field-coverage-rate="fieldCoverageRate"
        :mapping-rate="attributeMappingRate"
        :coverage-summary="workbenchCoverageSummary"
        :can-publish-ontology="todoCanPublish"
        :publish-disabled-reason="publishDisabledReason"
        :source-changes="workbenchChanges"
        :source-change-pending-count="changeWorkbenchStats.pending || 0"
        :source-quality-finding-count="governanceTodoSummary.counts?.quality_finding || 0"
        @open-business-questions="handleOpenBusinessQuestions"
        @update:graph-view="handleWorkbenchGraphViewChange"
        @open-detail="handleGraphDetail"
        @locate-source-table="handleLocateSourceTable"
        @open-editor="handleGraphEditor"
        @select-node="handleGraphDetail"
        @select-relation="handleGraphDetail"
        @select-attribute="handleGraphAttributeDetail"
        @edit-attribute="handleGraphEditAttribute"
        @create-attribute="handleGraphCreateAttribute"
        @structure-focus="handleGraphStructureFocus"
        @clear-attribute-source-focus="clearAttributeSourceFocus"
        @clear-selection="clearWorkbenchGraphSelection"
        @show-issues="openOntologyIssuesModal"
        @open-modeling-canvas="handleGraphOpenModelingCanvas"
         @open-modeling-scope="openRelationshipModelingScope"
        @request-source-schema="() => ensureWorkbenchRailTabLoaded('data')"
         @request-relation-mappings="() => loadFieldMappingDefinitions(Number(projectId), currentOntologyId).catch(() => null)"
        @toggle-maximize="toggleGraphMaximized"
        @open-governance-todos="openGovernanceTodoCenter"
        @open-change-todos="openChangeTodoCenter"
        @open-quality-center="openQualityCenter"
        @ontology-structure-updated="handleOntologyStructureUpdated"
        @mapping-draft="handleStructureMappingDraft"
        @open-relation-ai="handleRelationAnalyzeAi"
        @open-file-upload="openFileDatasourceUploadModal"
        @create-datasource="openCreateDatasourceModal"
        @upload-knowledge-document="() => handleKnowledgeAction('upload-document')"
        @knowledge-action="handleKnowledgeAction"
        @knowledge-row-action="handleKnowledgeRowAction"
        @question-action="handleQuestionAction"
        @source-relationships-changed="handleSourceRelationshipsChanged"
        @edit-source-table="openSourceTableEdit"
        @open-source-table-detail="handleOpenSourceTableDetail"
        @preview-source-table-data="handlePreviewSourceTableData"
        @quick-map-source-table="handleQuickMapSourceTableFromCanvas"
        @source-table-row-scope="handleSourceTableRowScopeFromCanvas"
        @remove-source-table="confirmRemoveSourceTable"
        @create-analytics-semantic="openCreateAnalyticsSemanticModal"
        @analytics-semantic-action="handleAnalyticsSemanticAction"
        @workbench-primary-action="handleWorkbenchPrimaryAction"
        @edit-analytics-semantic="openEditAnalyticsSemanticModal"
        @delete-analytics-semantic="confirmDeleteAnalyticsSemantic"
        @open-field-coverage="openCoverageModal"
        @open-mapping-coverage="openMappingCoverageModal"
        @open-version-history-drawer="openGovernanceModal('candidates')"
        @request-publish-version="openOntologyPublishModal"
        @external-ontology-sync="handleExternalOntologySync"
        @open-governance="openGovernanceModal"
        @open-data-preview="openOntologyDataPreview"
        @ontology-lock-selection="handleOntologyLockSelection"
        @flow-opened="acknowledgeFlowOpened"
         @retry-flows="retryKnowledgeFlows"
         @flow-saved="refreshKnowledgeTree"
        @create-flow="() => openKnowledgeAssetCreateModal('flow')"
        @create-extraction="() => handleKnowledgeAction('create-extraction')"
        @upload-document="() => handleKnowledgeAction('upload-document')"
        @start-interview="() => handleKnowledgeAction('start-interview')"
        @modeling-action="handleWorkbenchModelingAction"
        @open-ai-panel="openAiConversationPanel"
        @ai-complete-flow="handleAiCompleteFlow"
        @edit-mode-change="handleFlowEditModeChange"
      >
        <template #overlay>
          <WorkbenchResourceDetailPanel
            v-if="shouldShowResourceDetailPanel"
            :compact="activeRailTab === 'data' && activeWorkbenchGraphView === 'source'"
            :inspector-tabs="effectiveInspectorTabs"
            :selected-drawer-type-label="selectedDrawerTypeLabel"
            :selected-node-type="selectedNodeType"
            :inspector-tab="inspectorTab"
            :selected-node="selectedNode"
            :context-sections="contextSections"
            :hide-inspector-tabs="hideInspectorTabs"
            :get-inspector-tab-badge="getInspectorTabBadge"
            :resolve-datasource-action-tooltip="resolveDatasourceActionTooltip"
            @close="closeResourceDetailPanel"
            @update:inspector-tab="handleInspectorTabUpdate"
            @section-action="handleDrawerAction"
            @row-action="handleDrawerRowAction"
            @source-field-click="handleAttributeSourceFieldClick"
            @capability-changed="handleOntologyCapabilityChanged"
            @change-select="openSourceChangeDetail"
            @change-batch="handleChangeListBatch"
          />
        </template>
      </WorkbenchOntologyGraph>

      <!-- 「问题清单」子视图（方案 §10.6/§10.9 ⑥）：同一实例两种形态——
           inline=true 时在画布容器内内联渲染（画布让位），false 时仍是弹框。
           必须留在 main.canvas-shell 内部：内联形态会渲染成真实子元素，
           放到外层 workbench 网格里会多出第四条轨道、撑坏三轨布局。 -->
      <WorkbenchOntologyIssuesModal
        :inline="showIssuesPanel"
        v-model:open="ontologyIssuesModalOpen"
        :issues="workbenchQualitySummary.quality_issues || []"
        @locate="handleOntologyIssueLocate"
        @ai-handle="handleOntologyIssueAiHandle"
        @disposition="handleOntologyIssueDisposition"
      />
      </main>


      <!-- AI 会话面已上移到项目三栏壳的中栏（方案 §10.1）：这里不再渲染右栏 AI 面板，
           因此也不再需要「会话列分隔条」——原先它拖拽只改不再参与布局的 aiWidth，是死控件。
           原来依赖 AI 面板的交互（建模动作 / 定时任务）经 projectShellBridge 转发。 -->

      <WorkbenchEditDrawer
          :open="editDrawerOpen"
          :selected-node="editingWorkbenchTarget || selectedNode"
          :selected-node-summary="editingWorkbenchTarget?.summary || selectedNodeSummary"
          :source-field-drop-payload="sourceFieldDropPayload"
          :attribute-form="editAttributeForm"
          :attribute-contract-form="editAttributeContractForm"
          :attribute-ai-suggestion="attributeAiSuggestion"
          :attribute-ai-loading="attributeAiLoading"
          :attribute-ai-error="attributeAiError"
          @close="closeEditDrawer"
          @save="saveEditDrawer"
          @update:attribute-contract-form="updateEditAttributeContractForm"
          @request-attribute-type-change="requestAttributeTypeChange"
          @request-attribute-ai-suggestion="requestAttributeAiSuggestion"
          @apply-attribute-ai-suggestion="applyAttributeAiSuggestion"
      />

      <WorkbenchAttributeEditModal
          :open="attributeEditModalOpen"
          :selected-node="editingWorkbenchTarget || selectedNode"
          :is-creating="!!editingWorkbenchTarget?.create"
          :system-generated-identity="attributeEditorWritePolicy(editingWorkbenchTarget?.payload || {}).isSystemIdentity"
          :attribute-form="editAttributeForm"
          :attribute-contract-form="editAttributeContractForm"
          :attribute-ai-suggestion="attributeAiSuggestion"
          :attribute-ai-loading="attributeAiLoading"
          :attribute-ai-error="attributeAiError"
          :project-id="projectId"
          :ontology-id="currentOntologyId"
          :source-schema-tables="sourceSchemaTables"
          :attribute-mappings="attributeEditMappingDefinitions"
          :initial-tab="attributeEditInitialTab"
          :nav-objects="attributeNavObjects"
          :nav-attributes="attributeNavAttributes"
          :nav-active-object-key="attributeNavActiveObjectKey"
          :nav-active-attribute-key="attributeNavActiveAttributeKey"
          :attribute-identity-form="attributeIdentityForm"
          :can-open-object-editor="true"
          @close="closeAttributeEditModal"
          @open-object-editor="handleAttributeOpenObjectEditor"
          @edit-object-identity="handleAttributeOpenObjectEditor"
          @remove-conflicting-identity-mapping="removeConflictingIdentityMapping"
          @save="saveAttributeEditModal"
          @validate-identity="handleAttributeIdentityValidate"
          @select-object="handleAttributeNavSelectObject"
          @select-attribute="handleAttributeNavSelectAttribute"
          @create-attribute="handleAttributeNavCreate"
          @ready="handleAttributeEditReady"
          @field-mapping-saved="handleAttributeFieldMappingSaved"
          @update:attribute-contract-form="updateEditAttributeContractForm"
          @request-attribute-type-change="requestAttributeTypeChange"
          @request-attribute-ai-suggestion="requestAttributeAiSuggestion"
          @apply-attribute-ai-suggestion="applyAttributeAiSuggestion"
      />

      <WorkbenchModelingReportModal
        v-model:open="modelingReportModalOpen"
        :report="modelingReportPanelData"
        @report-action="handleDrawerAction"
      />

      <ScheduledTaskEditorDrawer
        :open="scheduledTaskEditorOpen"
        :project-id="projectId"
        :initial-value="scheduledTaskPrefill"
        @close="closeScheduledTaskEditor"
        @saved="handleScheduledTaskSaved"
      />

      <WorkbenchModelingScopeDrawer
        v-model:open="modelingScopeDrawerOpen"
        :tree-data="treeGroups.data"
        :scope="modelingScopePayload"
        :initial-node="modelingScopeTarget"
        :initial-keys="modelingScopeInitialKeys"
        :initial-impact="modelingScopeInitialImpact"
        :previewing="modelingScopePreviewing"
        :saving="modelingScopeSaving"
        @preview-impact="handleModelingScopePreview"
        @confirm-save="handleModelingScopeSave"
        @resolve-conflict="handleModelingScopeConflictResolve"
        @resolve-stale-rule="handleModelingScopeStaleRuleResolve"
        @refresh-scope="handleModelingScopeRefresh"
        @locate-mapping="handleModelingScopeLocateMapping"
         @edit-relationship="openRelationshipRemediation"
      />

      <WorkbenchModelingScopeQuickEdit
        v-model:open="modelingScopeQuickOpen"
        :anchor="modelingScopeQuickAnchor"
        :node="modelingScopeQuickTarget"
        :scope="modelingScopePayload"
        :previewing="modelingScopePreviewing"
        :saving="modelingScopeSaving"
        @preview-impact="handleModelingScopePreview"
        @confirm-save="handleModelingScopeSave"
        @review-reference="handleModelingScopeLocateMapping"
        @refresh-scope="handleModelingScopeRefresh"
      />

      <WorkbenchGovernanceTodoCenter
        v-model:open="governanceTodoCenterOpen"
        :active-top-tab="governanceTopTab"
        :items="governanceTodoDisplayItems"
        :blocking-count="governanceTodoSummary.blockingCount || 0"
        :ignored-count="governanceTodoSummary.ignoredCount || 0"
        :attribute-coverage="workbenchCoverageSummary?.attribute_coverage"
        :field-coverage-rate="fieldCoverageRate"
        :source-disposition-rate="sourceDispositionRate"
        :source-disposition-unhandled-count="sourceDispositionUnhandledCount"
        :attribute-mapping-rate="attributeMappingRate"
        :source-identity-pending-count="sourceIdentityPendingCount"
        :loading="governanceTodoSummary.loading || false"
        :check-state="governanceTodoSummary.checkState || null"
        :initial-kind="governanceTodoInitialKind"
        :stats="governanceTodoSummary.stats || null"
        :can-publish="todoCanPublish"
        :can-accept-rebuild="Boolean(governancePermissions?.canPublish)"
        :can-validate-relations="Boolean(governancePermissions?.canEdit)" :validating-relations="batchValidatingRelations"
        :publish-steps="governanceTodoSummary.publishSteps || []"
        :pending-candidate-version="pendingCandidateVersion"
        :pending-candidate-ready="pendingCandidateReady"
        :pending-candidate-phase="pendingCandidatePhase"
        @view-candidate="openGovernanceModal('candidates')"
        :latest-published-version="latestPublishedVersion"
        @update:active-top-tab="handleGovernanceTopTabChange"
        :active-ai="projectPublishCheckBusy"
        @refresh="triggerPublishCheck"
        @action="handleGovernanceTodoAction"
        @batch-ai="handleGovernanceTodosBatchAi"
        @publish="handleGovernanceTodoPublish"
      >
        <!-- 顶级 TAB 2「版本与发布」的内容：原「版本与发布」弹框以 embedded 方式嵌入（不再自带外壳）。
             用户 2026-10-10：两个弹框合并成一个宿主，入口不再分裂（详见 decisions.md 同日条目）。 -->
        <template #version-panel>
          <WorkbenchGovernanceModal
            embedded
            :project-id="projectId"
            :ontology-version-label="ontologyVersionLabel"
            :ontology-draft-state-label="ontologyDraftStateLabel"
            :ontology-version-hint="ontologyVersionHint"
            :tabs="governanceModalTabs"
            :active-tab="governanceTab"
            :sections="governanceSections"
            :get-tab-badge="getDrawerTabBadge"
            :loading="governanceTab === 'decision-trace' ? modelingDecisionTraceLoading : workbenchGovernanceLoading"
            :error="governanceTab === 'decision-trace' ? modelingDecisionTraceError : (workbenchLifecycleError || workbenchChangesError)"
            :publish-ready="todoCanPublish"
            :publish-blocking-count="governanceTodoSummary.blockingCount || 0"
            :publish-pending-version="pendingCandidateVersion"
            :publish-candidate-phase="pendingCandidatePhase"
            @open-tab="openGovernanceModal"
            @retry="() => { void retryGovernanceModal(); void loadWorkbenchChanges() }"
            @section-action="handleDrawerAction"
            @row-action="handleDrawerRowAction"
            @locate-finding="handleValidationFindingLocate"
            @view-candidate-check="id => loadWorkbenchCandidateFindings(findWorkbenchReleaseCandidate(id))"
            @ai-handle-finding="handleValidationFindingAi"
            @open-todos="openGovernanceTodoCenter"
            @go-to-publish-check="handleGovernanceTopTabChange('check')"
          />
        </template>
      </WorkbenchGovernanceTodoCenter>

      <WorkbenchFirstPublishModal
        :open="firstPublishModalOpen"
        :version="firstPublishVersion"
        :submitting="firstPublishSubmitting"
        :preparing="firstPublishPreparing"
        :prepare-error="firstPublishPrepareError"
        @retry="openOntologyPublishModal"
        :first-publish="!latestPublishedVersion"
        :published-version="firstPublishPublishedVersion"
        :delivery="publishedDelivery" @initialize-target="initializePublishedTarget"
        :blocked-hint="firstPublishBlockedHint"
        :blocked-kind="firstPublishBlockedKind"
        @update:open="closeFirstPublishModal"
        @confirm="confirmFirstPublish"
        @go-to-sync="goToDataSyncFromFirstPublish"
        @go-to-governance="goToGovernanceFromFirstPublish"
      />

      <WorkbenchChangeTodoCenter
        v-model:open="changeTodoCenterOpen"
        :initial-tab="changeTodoInitialTab"
        :changes="workbenchChanges"
        :project-id="projectId"
        :loading="workbenchChangesLoading"
        :scope-ids="changeTodoScopeIds"
        :source-paths="sourceTreeChangeProjection.paths"
        @clear-scope="changeTodoScopeIds = []"
        @locate-source="locateSourceStructureChange"
        :ontology-pending-change="ontologyPendingPublishTodo"
        @refresh="refreshChangeTodoCenter"
        @changed="refreshChangeTodoCenter"
        @ai-merge="handleChangeCenterAiMerge"
        @goto-publish="handleChangeCenterGotoPublish"
      />

      <WorkbenchQualityReportHistoryModal
        v-if="DATA_QUALITY_ASSESSMENT_ENABLED"
        v-model:open="qualityHistoryOpen"
        :items="qualityHistoryItems"
        :loading="qualityHistoryLoading"
        :datasource-name="qualityHistoryDatasourceName"
        @open-result="handleQualityHistoryOpenResult"
      />

      <!-- 字段覆盖 / 映射率两个明细弹框已于 2026-10-14 按用户要求整体删除（入口改跳发布检查），
           见 `openCoverageModal` / `openMappingCoverageModal` 的注释。 -->

      <!-- 质量评估与质量中心已合并：进度、AI 解读、执行明细都在数据质量中心内展示 -->
      <WorkbenchQualityCenterModal
        v-if="DATA_QUALITY_ASSESSMENT_ENABLED"
        v-model:open="qualityCenterOpen"
        :project-id="projectId"
        :datasources="qualityCenterDatasources"
        :initial-datasource-id="qualityCenterInitialDatasourceId"
        :findings-revision="qualityCenterFindingsRevision"
        :scope-can-edit="modelingScopePayload.loaded === true && modelingScopePayload.can_edit === true"
        :batch-assessing="qualityCenterBatchAssessing"
        @refresh="handleQualityCenterRefresh"
        @assess="handleQualityCenterAssess"
        @pause="pauseQualityRun"
        @resume="resumeQualityRun"
        @cancel="cancelQualityRun"
        @refresh-run="refreshQualityRunModal"
        @ai-review="openQualityRunAiReview"
        @batch-assess="handleQualityCenterBatchAssess"
        @locate="handleQualityCenterLocate"
        @preview="handleQualityCenterPreview"
        @exclude-modeling="handleQualityCenterExclude"
        @ai-handle="handleQualityCenterAiHandle"
        @ai-identify="handleQualityCenterAiIdentify"
        @mark-status="handleQualityCenterMarkStatus"
      />

      <WorkbenchFileOnboardingModal
        v-model:open="fileOnboardingOpen"
        :project-id="projectId"
        :job-id="fileOnboardingJobId"
        :datasource-id="fileOnboardingDatasourceId"
        :datasource-name="fileOnboardingDatasourceName"
        @finish="handleFileOnboardingFinish"
      />

      <WorkbenchRowScopeModal
        v-model:open="rowScopeOpen"
        :project-id="projectId"
        :datasource-id="rowScopeTarget?.datasourceId || null"
        :datasource-name="rowScopeTarget?.datasourceName || ''"
        :table-name="rowScopeTarget?.tableName || ''"
        @saved="handleRowScopeSaved"
      />

      <WorkbenchSourceTableEditModal
        v-model:open="sourceTableEditOpen"
        :project-id="projectId"
        :target="sourceTableEditTarget"
        :tables="sourceTableEditTargets"
        @saved="handleSourceTableSaved"
        @exclude-from-sync="handleSourceTableExcludeFromSync"
        @refresh-requested="handleSourceTableRefreshRequested"
      />

      <a-modal
        v-model:open="excludedTablesOpen"
        :title="$t('已标记为不需要的表')"
        width="min(560px, calc(100vw - 48px))"
        :footer="null"
        :mask-closable="false"
      >
        <div class="excluded-tables-body">
          <p class="excluded-tables-lead">
            {{ $t('\u007b0\u007d 中已移除的表/Sheet：撤销排除后，重新解析文件即可重新生成（原始文件不受影响）。', [excludedTablesDatasource?.title || excludedTablesDatasource?.datasourceName || $t('该数据来源')]) }} </p>
          <a-spin :spinning="excludedTablesLoading">
            <div v-if="excludedTablesList.length" class="excluded-tables-list">
              <div
                v-for="name in excludedTablesList"
                :key="name"
                class="excluded-tables-item"
              >
                <span>{{ name }}</span>
                <a-button size="small" @click="restoreExcludedSourceTable(name)">{{ $t('恢复') }}</a-button>
              </div>
            </div>
            <p v-else class="excluded-tables-empty">{{ $t('暂无已移除的表/Sheet') }}</p>
          </a-spin>
          <div class="excluded-tables-footer">
            <a-button type="primary" size="small" @click="excludedTablesOpen = false">{{ $t('关闭') }}</a-button>
          </div>
        </div>
      </a-modal>

      <WorkbenchOntologyDataPreviewDrawer
        v-model:open="ontologyDataPreviewOpen"
        :project-id="projectId"
        :ontology-id="currentOntologyId"
        :initial-datasource-id="selectedTableNode?.datasourceId || 0"
        :initial-source-table="selectedTableNode?.tableName || selectedTableNode?.title || ''"
      />

      <WorkbenchSourceDataPreviewDrawer
        v-model:open="sourceDataPreviewOpen"
        :project-id="projectId"
        :can-manage="datasourceActionContext.canManage"
        :table="selectedTableNode"
        :tables="sourceSchemaTables"
        :initial-row-index="sourceDataPreviewRowIndex"
      />

      <WorkbenchSourceChangeDetailDrawer
        v-model:open="sourceChangeDetailOpen"
        :project-id="projectId"
        :change="selectedSourceChange"
        @changed="handleSourceChangeDetailChanged"
      />

      <WorkbenchSourceChangePolicyDrawer
        v-model:open="sourceChangePolicyOpen"
        :project-id="projectId"
        :datasource-id="Number(sourceChangePolicyDatasource?.datasourceId || sourceChangePolicyDatasource?.rawSource?.id || 0)"
        :datasource-name="sourceChangePolicyDatasource?.title || ''"
        :datasource-type="sourceChangePolicyDatasource?.datasourceType || sourceChangePolicyDatasource?.rawSource?.type || ''"
        :connectors="dataAccessStore.connectorSupportMatrix.connectors"
        @saved="loadWorkbenchResources"
        @scan="async () => { await loadWorkbenchChanges(projectId); await loadWorkbenchResources() }"
        @open-api-sync-policy="openApiSyncPolicyFromSourceChangeDrawer"
      />

      <!-- 用户 2026-09-30（拍板）：`WorkbenchSyntheticDataDrawer`（造样例抽屉）已删除，
           造样例只保留"在 AI 对话框里说需求"这一条路。 -->

      <WorkbenchVersionDiffCanvas
        v-model:open="versionDiffCanvasOpen"
        :loading="versionDiffCanvasLoading"
        :diff="versionDiffCanvasData.diff"
        :draft-graph="versionDiffCanvasData.draftGraph"
        :target-graph="versionDiffCanvasData.targetGraph"
        :target-label="versionDiffCanvasData.targetLabel"
      />

      <IdentityMigrationReview v-model:open="identityReviewOpen" :project-id="Number(projectId)" :candidate-id="identityReviewCandidate" />
      <WorkbenchReleaseWaiverModal
        v-model:open="waiverModalOpen"
        :candidate="selectedValidationCandidate"
        :snapshot="workbenchActiveValidationSnapshot"
        :findings="workbenchValidationFindings"
        :loading="validationWaiverSubmitting"
        @submit="handleValidationWaiverSubmit"
      />

    <WorkbenchDatasourceModal
      v-model:open="showDatasourceModal"
      :loading="creatingDatasource"
      :mode="datasourceModalMode"
      :datasource="editingDatasource"
      :connector-catalog="dataAccessStore.connectorSupportMatrix"
      :connectors="dataAccessStore.connectorSupportMatrix.connectors"
      :connectors-loading="dataAccessStore.connectorsLoading"
      :connectors-error="dataAccessStore.connectorsError"
      :project-id="projectId"
      :preferred-type="datasourcePreferredType"
      :show-file-upload-entry="true"
      @create="handleCreateDatasource"
      @update="handleUpdateDatasource"
      @configure-policy="openApiSyncPolicyModal"
      @reload-connectors="() => dataAccessStore.fetchConnectors(projectId)"
      @start-ai-onboarding="openApiOnboardingModal"
      @open-file-upload="openFileUploadFromDatasourceModal"
      @open-sql-dataset="openSqlDatasetFromDatasourceModal"
    />
    <WorkbenchSqlDatasetModal
      v-model:open="showSqlDatasetModal"
      :project-id="projectId"
      :datasources="treeGroups.data || []"
      @saved="handleSqlDatasetSaved"
    />
    <WorkbenchApiOnboardingModal
      v-model:open="showApiOnboardingModal"
      :project-id="projectId"
      @started="handleApiOnboardingStarted"
      @direct-chat="handleApiOnboardingDirectChat"
    />
    <WorkbenchApiSyncPolicyModal
      v-model:open="showApiSyncPolicyModal"
      :project-id="projectId"
      :datasource="apiSyncPolicyDatasource"
    />
    <WorkbenchStructureRecognitionModal
      v-model:open="showStructureRecognitionModal"
      :project-id="projectId"
      :target="structureRecognitionTarget"
      @completed="handleStructureRecognitionDone"
      @failed="handleStructureRecognitionDone"
    />

    <WorkbenchFileDatasourceUploadModal
      v-model:open="showFileDatasourceUploadModal"
      :uploading="creatingDatasource"
      :upload-progress="fileUploadProgress"
      :project-id="projectId"
      @upload="handleUploadFileDatasources"
      @upload-template="handleUploadTemplateExcel"
      @open-datasource="openDatasourceFromFileModal"
    />

    <FileIntakePlanModal
      v-model:open="showFileIntakePlanModal"
      :file-id="fileIntakePlanTarget.fileId"
      :file-name="fileIntakePlanTarget.fileName"
      :entry="fileIntakePlanTarget.entry"
      :initial-plan="fileIntakePlanTarget.initialPlan"
      :project-id="projectId"
      @saved="handleFileIntakePlanSaved"
    />

    <WorkbenchModelLibraryImportModal
      v-model:open="showImportToLibraryModal"
      :project-id="projectId"
      :ontology-id="currentOntologyId"
      :ontology-graph="ontologyModelJson"
    />


    <!-- 逐批建模：从正式画布切入的批次确认工作台（当前复用 v3 原型组件） -->
    <ManualModelingCanvasPrototypeV3
      v-model:open="modelingWalkthroughOpen"
      :project-id="projectId"
      :project-name="projectStore.currentProject?.name || ''"
    />

    <WorkbenchManualModelingWorkbench
      v-model:open="directMappingModalOpen"
      :mode="manualWorkbenchMode"
      :project-id="projectId"
      :ontology-id="currentOntologyId"
      :source-schema-tables="sourceSchemaTables"
      :initial-step="manualModelingInitialStep"
      :initial-entities="ontologyClasses"
      :initial-field-mapping-target="manualModelingInitialFieldMappingTarget"
      @committed="handleDirectMappingCommitted"
      @deleted="handleDirectMappingCommitted"
      @open-canvas="handleWorkbenchOpenCanvas"
      @open-modeling-scope="openRelationshipModelingScope"
    />

    <!-- 资源树表行右键 / 批量条 →「映射为本体对象」：零 AI 确定性直映的确认弹窗 -->
    <WorkbenchQuickTableMappingModal
      v-model:open="quickTableMappingOpen"
      :project-id="projectId"
      :ontology-id="currentOntologyId"
      :selections="quickTableMappingSelections"
      @committed="handleQuickTableMappingCommitted"
      @run-semantic-recognition="handleQuickTableMappingSemanticRecognition"
    />

    <KnowledgeExtractionEntryModal
      v-model:open="showKnowledgeExtractionModal"
      :initial-source-kind="knowledgeExtractionInitialSourceKind"
      @started="handleKnowledgeExtractionStarted"
    />

    <a-modal
      v-model:open="showQuestionEditModal"
      :title="questionEditModalTitle"
      :confirm-loading="savingQuestion"
      width="560px"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      @ok="saveQuestionModal"
    >
      <a-form
        class="question-action-form"
        layout="vertical"
      >
        <a-form-item
          :label="$t('业务问题')"
          required
        >
          <a-textarea
            v-model:value="questionEditForm.question_text"
            :rows="4"
            :placeholder="$t('例如：近30天退款率最高的商品有哪些，它们关联了哪些订单、客户和渠道特征？')"
          />
        </a-form-item>
        <a-form-item :label="$t('优先级')">
          <a-select
            v-model:value="questionEditForm.priority"
            :options="questionPriorityOptions"
          />
        </a-form-item>
        <a-form-item :label="$t('备注')">
          <a-textarea
            v-model:value="questionEditForm.notes"
            :rows="2"
            :placeholder="$t('补充说明，可选')"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="showQuestionGenerateModal"
      :title="$t('AI 生成业务问题')"
      :confirm-loading="generatingQuestions"
      width="560px"
      :ok-text="$t('生成')"
      :cancel-text="$t('取消')"
      @ok="generateBusinessQuestions"
    >
      <a-form
        class="question-action-form"
        layout="vertical"
      >
        <a-form-item
          :label="$t('需求描述')"
          required
        >
          <a-textarea
            v-model:value="questionGenerateForm.user_requirement"
            :rows="3"
            :placeholder="$t('描述要生成的问题方向，例如：围绕客户转化、合同履约和收入确认生成验证问题')"
          />
        </a-form-item>
        <a-form-item :label="$t('复杂度分布')">
          <a-select
            v-model:value="questionGenerateForm.complexity_levels"
            mode="multiple"
            :options="questionComplexityOptions"
          />
        </a-form-item>
        <a-form-item :label="$t('生成数量')">
          <a-slider
            v-model:value="questionGenerateForm.limit"
            :min="5"
            :max="50"
            :step="5"
          />
        </a-form-item>
        <a-form-item :label="$t('问题集名称')">
          <a-input v-model:value="questionGenerateForm.question_set_name" />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="showQuestionImportModal"
      :title="$t('导入业务问题')"
      :confirm-loading="importingQuestions"
      width="720px"
      :ok-text="$t('导入')"
      :cancel-text="$t('取消')"
      @ok="submitQuestionImport"
    >
      <div class="question-import-header">
        <div>
          <strong>{{ $t('通过模板批量导入业务问题') }}</strong>
          <span>{{ $t('字段沿用原业务问题模块：title、question_text、question_type、priority、notes。') }}</span>
        </div>
        <a-button @click="downloadQuestionTemplate"> {{ $t('下载模板') }} </a-button>
      </div>
      <a-upload-dragger
        v-bind="questionUploadProps"
        :file-list="questionImportFileList"
      >
        <p class="ant-upload-text"> {{ $t('点击或拖拽 CSV 文件到此区域上传') }} </p>
        <p class="ant-upload-hint"> {{ $t('上传后会先预览有效问题，确认后再写入业务问题库。') }} </p>
      </a-upload-dragger>
      <div
        v-if="questionImportPreview.length"
        class="question-import-preview"
      >
        <strong>{{ $t('导入预览（\u007b0\u007d 条）', [questionImportPreview.length]) }}</strong>
        <a-table
          :columns="questionImportColumns"
          :data-source="questionImportPreview"
          :pagination="false"
          :row-key="record => record.row_key"
          size="small"
        />
      </div>
    </a-modal>

    <a-modal
      v-model:open="showIndustryKnowledgePackModal"
      :title="$t('行业知识素材包')"
      width="min(1480px, calc(100vw - 64px))"
      :footer="null"
      @cancel="industryKnowledgeBusyKey = ''"
    >
      <div class="industry-knowledge-pack-panel">
        <header class="industry-knowledge-pack-head">
          <div>
            <strong>{{ $t('作为项目知识资产的行业参考') }}</strong>
            <span>{{ $t('行业包提供对象、关系、规则、术语和流程；采纳后进入项目知识资产，再参与后续建模分析。') }}</span>
          </div>
          <a-button
            size="small"
            :loading="industryKnowledgeLoading"
            @click="loadIndustryKnowledgePacks(undefined, { forceSelectedDetail: true })"
          > {{ $t('刷新') }} </a-button>
        </header>
        <div class="industry-knowledge-usage-strip">
          <span>{{ industryKnowledgeUsageStripText }}</span>
          <em>{{ industryKnowledgeUsageSummary.usageBoundary || $t('行业素材作为候选依据参与建模，最终以项目资料和产物追溯为准。') }}</em>
        </div>
        <a-spin :spinning="industryKnowledgeLoading">
          <div
            v-if="industryKnowledgePacks.length"
            class="industry-knowledge-pack-workbench"
          >
            <div class="industry-knowledge-pack-list">
              <button
                v-for="pack in industryKnowledgePacks"
                :key="pack.id"
                type="button"
                class="industry-knowledge-pack-item"
                :class="{ active: Number(selectedIndustryKnowledgePack?.id) === Number(pack.id) }"
                @click="selectIndustryKnowledgePack(pack)"
              >
                <div class="industry-knowledge-pack-main">
                  <div class="industry-knowledge-pack-title">
                    <strong>{{ pack.name || $t('未命名行业包') }}</strong>
                    <span v-if="isIndustryKnowledgePackBound(pack)">{{ $t('已启用') }}</span>
                  </div>
                  <p>{{ pack.description || $t('暂无说明') }}</p>
                  <div class="industry-knowledge-pack-stats">
                    <template v-if="isIndustryKnowledgePackDetailLoaded(pack)">
                      <span>{{ $t('对象 \u007b0\u007d', [getIndustryKnowledgeAssetCount(pack, 'object')]) }}</span>
                      <span>{{ $t('关系 \u007b0\u007d', [getIndustryKnowledgeAssetCount(pack, 'relation')]) }}</span>
                      <span>{{ $t('规则 \u007b0\u007d', [getIndustryKnowledgeAssetCount(pack, 'rule')]) }}</span>
                      <span>{{ $t('流程 \u007b0\u007d', [getIndustryKnowledgeAssetCount(pack, 'flow')]) }}</span>
                    </template>
                    <span v-else>{{ $t('素材 \u007b0\u007d', [getIndustryKnowledgeAssetCount(pack)]) }}</span>
                    <span v-if="formatIndustryKnowledgePackUsageBrief(pack)">{{ formatIndustryKnowledgePackUsageBrief(pack) }}</span>
                  </div>
                </div>
              </button>
            </div>
            <section
              v-if="selectedIndustryKnowledgePack"
              class="industry-knowledge-pack-detail"
            >
              <div class="industry-knowledge-pack-detail-head">
                <div>
                  <span>{{ $t('当前查看') }}</span>
                  <strong>{{ selectedIndustryKnowledgePack.name || $t('未命名行业包') }}</strong>
                  <p>{{ selectedIndustryKnowledgePack.description || $t('暂无说明') }}</p>
                </div>
              <div class="industry-knowledge-pack-actions">
                <a-button
                  v-if="!isIndustryKnowledgePackBound(selectedIndustryKnowledgePack)"
                  size="small"
                  type="primary"
                  :loading="industryKnowledgeBusyKey === `bind:${selectedIndustryKnowledgePack.id}`"
                  @click="bindIndustryKnowledgePack(selectedIndustryKnowledgePack)"
                > {{ $t('启用') }} </a-button>
                <a-button
                  v-else
                  size="small"
                  :loading="industryKnowledgeBusyKey === `unbind:${selectedIndustryKnowledgePack.id}`"
                  @click="unbindIndustryKnowledgePack(selectedIndustryKnowledgePack)"
                > {{ $t('停用') }} </a-button>
                <a-button
                  size="small"
                  :disabled="!getIndustryKnowledgeCandidateAssets(selectedIndustryKnowledgePack).length"
                  :loading="industryKnowledgeBusyKey === `adopt:${selectedIndustryKnowledgePack.id}`"
                  @click="adoptIndustryKnowledgeAssets(selectedIndustryKnowledgePack)"
                > {{ $t('采纳未采纳素材') }} </a-button>
              </div>
              </div>
              <section
                v-if="selectedIndustryKnowledgePackUsage"
                class="industry-knowledge-pack-usage"
              >
                <div>
                  <strong>{{ $t('项目使用情况') }}</strong>
                  <span> {{ $t('已采纳 \u007b0\u007d 条，其中 \u007b1\u007d 条已进入项目知识资产。', [selectedIndustryKnowledgePackUsage.adopted_count || 0, selectedIndustryKnowledgePackUsage.used_count || 0]) }} </span>
                </div>
                <div class="industry-knowledge-pack-usage-list">
                  <div
                    v-for="item in (selectedIndustryKnowledgePackUsage.key_items || [])"
                    :key="item.asset_id"
                    class="industry-knowledge-pack-usage-item"
                  >
                    <span>{{ item.usage_label }}</span>
                    <strong>{{ item.title || item.canonical_name || $t('未命名素材') }}</strong>
                    <em>{{ item.usage_text }}</em>
                  </div>
                </div>
              </section>
              <div class="industry-knowledge-pack-explain">
                <div>
                  <b>{{ $t('如何使用') }}</b>
                  <span>{{ $t('先启用行业包，让 AI 在建模前看到这些候选语义；再采纳适合本项目的内容进入知识资产。行业包只是参考，最终仍以项目资料、数据来源和业务问题为准。') }}</span>
                </div>
                <div>
                  <b>{{ $t('内容构成') }}</b>
                  <span>{{ $t('包含业务主题、对象、关系和附着素材。附着素材包括属性、术语、规则、流程、指标、码表和质量约束。') }}</span>
                </div>
              </div>
              <div
                v-if="selectedIndustryKnowledgePackDetailError"
                class="industry-knowledge-pack-detail-loading industry-knowledge-pack-detail-loading--error"
              >
                <strong>{{ $t('详情加载失败') }}</strong>
                <span>{{ selectedIndustryKnowledgePackDetailError }}</span>
                <a-button
                  size="small"
                  @click="ensureIndustryKnowledgePackDetail(selectedIndustryKnowledgePack.id, { force: true })"
                > {{ $t('重试') }} </a-button>
              </div>
              <div
                v-else-if="selectedIndustryKnowledgePackDetailLoading || !selectedIndustryKnowledgePackDetailLoaded"
                class="industry-knowledge-pack-detail-loading"
              >
                <a-skeleton
                  active
                  :paragraph="{ rows: 6 }"
                />
                <span>{{ $t('正在加载这个行业包的素材图谱和对照结果...') }}</span>
              </div>
              <div
                v-else
                class="industry-knowledge-pack-visual"
              >
                <section class="industry-knowledge-pack-graph">
                  <div class="industry-knowledge-pack-graph-head">
                    <strong>{{ $t('素材图谱') }}</strong>
                    <span>{{ $t('素材概览图') }}</span>
                  </div>
                  <SemanticGraph2D
                    :nodes="industryKnowledgePackGraphNodes"
                    :links="industryKnowledgePackGraphEdges"
                    :type-label-map="industryKnowledgeGraphTypeLabelMap"
                    :height="460"
                    label-mode="compact"
                  />
                </section>
                <aside class="industry-knowledge-pack-composition">
                  <strong>{{ $t('内容构成') }}</strong>
                  <div class="industry-knowledge-pack-compare">
                    <span>{{ $t('已采纳 \u007b0\u007d', [getIndustryKnowledgeComparisonCount(selectedIndustryKnowledgePack, 'adopted_count')]) }}</span>
                    <span>{{ $t('可采纳 \u007b0\u007d', [getIndustryKnowledgeComparisonCount(selectedIndustryKnowledgePack, 'candidate_count')]) }}</span>
                    <span>{{ $t('需确认 \u007b0\u007d', [getIndustryKnowledgeComparisonCount(selectedIndustryKnowledgePack, 'conflict_count')]) }}</span>
                  </div>
                  <div class="industry-knowledge-pack-type-groups">
                    <div
                      v-for="group in selectedIndustryKnowledgePackTypeGroups"
                      :key="group.type"
                    >
                      <span>{{ group.label }} {{ group.assets.length }}</span>
                      <em>{{ group.assets.slice(0, 3).map(asset => asset.title || asset.canonical_name).filter(Boolean).join('、') || $t('暂无示例') }}</em>
                    </div>
                  </div>
                  <div class="industry-knowledge-pack-preview">
                    <span
                      v-for="asset in getIndustryKnowledgeCandidateAssets(selectedIndustryKnowledgePack).slice(0, 8)"
                      :key="asset.id"
                    >
                      {{ formatIndustryKnowledgeAssetType(asset.asset_type) }}：{{ asset.title || asset.canonical_name }}
                    </span>
                  </div>
                </aside>
              </div>
            </section>
            <section
              v-else
              class="industry-knowledge-pack-detail industry-knowledge-pack-detail--empty"
            >
              <strong>{{ $t('选择一个行业知识素材包') }}</strong>
              <span>{{ $t('左侧先加载素材包摘要，点选后再加载图谱、明细和项目对照结果。') }}</span>
            </section>
          </div>
          <div
            v-else
            class="industry-knowledge-pack-empty"
          > {{ $t('暂无可用行业知识素材包。') }} </div>
        </a-spin>
      </div>
    </a-modal>

    <a-modal
      v-model:open="showKnowledgeAssetModal"
      :title="knowledgeAssetModalTitle"
      :confirm-loading="savingKnowledgeAsset"
      :width="editingKnowledgeAssetType === 'object' ? 880 : 620"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      @ok="saveKnowledgeAssetModal"
    >
      <a-form
        class="knowledge-asset-form"
        layout="vertical"
      >
        <div class="knowledge-asset-form-grid">
          <a-form-item v-if="editingKnowledgeAssetType !== 'relation'" :label="$t('名称')">
            <a-input
              v-model:value="knowledgeAssetForm.name"
              :placeholder="editingKnowledgeAssetType === 'flow' ? $t('请输入流程名称') : $t('请输入知识名称')"
            />
          </a-form-item>
          <a-form-item
            v-if="editingKnowledgeAssetType === 'relation'"
            :label="$t('起点对象')"
          >
            <a-select
              v-model:value="knowledgeAssetForm.subject_object_id"
              :placeholder="$t('请选择起点对象')"
              :options="knowledgeObjectOptions"
              show-search
              option-filter-prop="label"
            />
          </a-form-item>
          <a-form-item
            v-if="editingKnowledgeAssetType === 'relation'"
            :label="$t('关系描述')"
          >
            <a-input
              v-model:value="knowledgeAssetForm.predicate"
              :placeholder="$t('例如 客户签订合同、订单包含商品')"
            />
          </a-form-item>
          <a-form-item
            v-if="editingKnowledgeAssetType === 'flow' && knowledgeAssetModalMode !== 'rename'"
            :label="$t('流程类型')"
          >
            <a-select v-model:value="knowledgeAssetForm.flow_type">
              <a-select-option value="business_process">{{ $t('业务流程') }}</a-select-option>
              <a-select-option value="data_flow">{{ $t('数据流转') }}</a-select-option>
              <a-select-option value="operation">{{ $t('运营流程') }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item
            v-if="editingKnowledgeAssetType === 'relation'"
            :label="$t('终点对象')"
          >
            <a-select
              v-model:value="knowledgeAssetForm.object_object_id"
              :placeholder="$t('请选择终点对象')"
              :options="knowledgeObjectOptions"
              show-search
              option-filter-prop="label"
            />
          </a-form-item>
          <a-form-item
            v-if="editingKnowledgeAssetType === 'relation'"
            :label="$t('关系类型')"
          >
            <a-input
              v-model:value="knowledgeAssetForm.relation_type"
              :placeholder="$t('例如 归属、引用、依赖')"
            />
          </a-form-item>
        </div>
        <a-form-item
          v-if="editingKnowledgeAssetType === 'flow' && knowledgeAssetModalMode !== 'rename'"
          :label="$t('参与者')"
        >
          <span class="knowledge-asset-form-hint">{{ $t('参与者（泳道）在流程画布中维护：从项目共享参与者中选择，或直接创建新泳道') }}</span>
        </a-form-item>
        <a-form-item
          v-if="editingKnowledgeAssetType !== 'relation' && knowledgeAssetModalMode !== 'rename'"
          :label="editingKnowledgeAssetType === 'term' ? $t('术语定义') : editingKnowledgeAssetType === 'rule' ? $t('规则说明') : editingKnowledgeAssetType === 'flow' ? $t('流程说明') : $t('业务定义')"
        >
          <a-textarea
            v-model:value="knowledgeAssetForm.definition"
            :rows="3"
            :placeholder="$t('说明这条知识的业务含义')"
          />
        </a-form-item>
        <a-form-item
          v-if="editingKnowledgeAssetType === 'relation'"
          :label="$t('关系说明')"
        >
          <a-textarea
            v-model:value="knowledgeAssetForm.description"
            :rows="3"
            :placeholder="$t('说明这条关系的业务含义')"
          />
        </a-form-item>
        <div
          v-if="editingKnowledgeAssetType === 'object'"
          class="knowledge-attribute-editor"
        >
          <div class="knowledge-attribute-editor-head">
            <div>
              <strong>{{ $t('对象属性') }}</strong>
              <span>{{ $t('属性随对象一起保存，可维护类型、主键、必填和备注。') }}</span>
            </div>
            <a-button
              size="small"
              type="dashed"
              @click="addKnowledgeAttributeRow"
            >
              <PlusOutlined /> {{ $t('添加属性') }} </a-button>
          </div>
          <div class="knowledge-attribute-editor-grid knowledge-attribute-editor-grid--head">
            <span>{{ $t('属性名') }}</span>
            <span>{{ $t('类型') }}</span>
            <span class="col-check">{{ $t('主键') }}</span>
            <span class="col-check">{{ $t('必填') }}</span>
            <span>{{ $t('备注') }}</span>
            <span class="col-ops" />
          </div>
          <div
            v-for="(attr, index) in knowledgeAssetForm.attributes"
            :key="`knowledge-attr-${attr.id || 'new'}-${index}`"
            class="knowledge-attribute-editor-grid"
            :class="{ 'knowledge-attribute-editor-row--removed': attr._removed }"
          >
            <a-input
              v-model:value="attr.display_name"
              :disabled="attr._removed"
              :placeholder="$t('例如 客户名称')"
            />
            <a-select
              v-model:value="attr.data_type"
              :options="knowledgeAttributeTypeOptions"
              :disabled="attr._removed"
            />
            <a-checkbox
              v-model:checked="attr.is_identifier"
              :disabled="attr._removed"
              :aria-label="$t('是否主键')"
            />
            <a-checkbox
              v-model:checked="attr.is_required"
              :disabled="attr._removed"
              :aria-label="$t('是否必填')"
            />
            <a-input
              v-model:value="attr.definition"
              :disabled="attr._removed"
              :placeholder="$t('属性含义备注')"
            />
            <div class="col-ops">
              <a-button
                v-if="!attr._removed"
                type="text"
                size="small"
                danger
                :aria-label="$t('删除属性')"
                @click="removeKnowledgeAttributeRow(index)"
              >
                <DeleteOutlined />
              </a-button>
              <a-button
                v-else
                type="text"
                size="small"
                :aria-label="$t('恢复属性')"
                @click="attr._removed = false"
              >
                <UndoOutlined />
              </a-button>
            </div>
          </div>
          <div
            v-if="!knowledgeAssetForm.attributes.length"
            class="knowledge-attribute-editor-empty"
          > {{ $t('还没有属性，点击“添加属性”补充对象的属性结构。') }} </div>
        </div>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="showAnalyticsSemanticModal"
      :title="analyticsSemanticModalTitle"
      :confirm-loading="savingAnalyticsSemantic"
      width="620px"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      @ok="saveAnalyticsSemanticModal"
    >
      <a-form
        class="analytics-semantic-form"
        layout="vertical"
      >
        <div class="knowledge-asset-form-grid">
          <a-form-item
            :label="$t('类型')"
            required
          >
            <a-select
              v-model:value="analyticsSemanticForm.asset_type"
              :options="analyticsSemanticTypeOptions"
            />
          </a-form-item>
        </div>
        <a-form-item
          :label="$t('名称')"
          required
        >
          <a-input
            v-model:value="analyticsSemanticForm.name"
            :placeholder="analyticsSemanticForm.asset_type === 'term' ? $t('对应 termName，例如 最大并发接待数') : analyticsSemanticForm.asset_type === 'metric' ? $t('例如 45 岁以下教师平均在职年限') : $t('对应 knowledgeTitle，例如 售后订单过滤规则')"
          />
        </a-form-item>
        <a-form-item :label="analyticsSemanticForm.asset_type === 'term' ? $t('术语说明') : analyticsSemanticForm.asset_type === 'metric' ? $t('业务说明') : $t('规则说明')">
          <a-textarea
            v-model:value="analyticsSemanticForm.description"
            :rows="4"
            :placeholder="analyticsSemanticForm.asset_type === 'term' ? $t('对应 termDescription，用业务语言解释术语含义') : analyticsSemanticForm.asset_type === 'metric' ? $t('这个指标回答什么问题、给谁看') : $t('对应 knowledgeText，说明问数时需要遵守的业务规则')"
          />
        </a-form-item>
        <template v-if="analyticsSemanticForm.asset_type === 'metric'">
          <a-form-item
            :label="$t('计算口径')"
            required
          >
            <a-textarea
              v-model:value="analyticsSemanticForm.expression"
              :rows="3"
              :placeholder="$t('用业务语言写清怎么算：分子、分母、统计周期和适用对象范围')"
            />
          </a-form-item>
          <div class="knowledge-asset-form-grid">
            <a-form-item :label="$t('统计方式')">
              <a-select
                v-model:value="analyticsSemanticForm.aggregation"
                :options="[
                  { value: 'count', label: $t('计数（对象数量）') },
                  { value: 'sum', label: $t('求和') },
                  { value: 'avg', label: $t('平均值') },
                  { value: 'min', label: $t('最小值') },
                  { value: 'max', label: $t('最大值') },
                  { value: 'custom', label: $t('自定义计算（由 Function 实现）') },
                ]"
              />
            </a-form-item>
            <a-form-item :label="$t('维度（分组统计口径）')">
              <a-input
                v-model:value="analyticsSemanticForm.dimensions"
                :placeholder="$t('例如 部门、月份（逗号分隔）')"
              />
            </a-form-item>
          </div>
          <a-form-item :label="$t('筛选条件')">
            <a-input
              v-model:value="analyticsSemanticForm.filters"
              :placeholder="$t('例如 一级期刊发文教师、45 岁以下（逗号分隔）')"
            />
          </a-form-item>
          <div class="knowledge-asset-form-grid">
            <a-form-item :label="$t('刷新方式')">
              <a-radio-group v-model:value="analyticsSemanticForm.refresh_mode">
                <a-radio value="runtime">{{ $t('实时计算') }}</a-radio>
                <a-radio value="scheduled">{{ $t('定期更新') }}</a-radio>
              </a-radio-group>
            </a-form-item>
            <a-form-item
              v-if="analyticsSemanticForm.refresh_mode === 'scheduled'"
              :label="$t('更新计划（cron）')"
            >
              <a-input
                v-model:value="analyticsSemanticForm.cron_expression"
                :placeholder="$t('例如 0 0 * * *（每天零点）')"
              />
            </a-form-item>
          </div>
        </template>
        <div
          v-else-if="analyticsSemanticForm.asset_type === 'term'"
          class="knowledge-asset-form-grid"
        >
          <a-form-item :label="$t('别名')">
            <a-input
              v-model:value="analyticsSemanticForm.aliases"
              :placeholder="$t('对应 termAlias，多个别名用逗号分隔')"
            />
          </a-form-item>
          <a-form-item :label="$t('示例')">
            <a-input
              v-model:value="analyticsSemanticForm.term_example"
              :placeholder="$t('对应 termExample，例如 查询最大并发接待数')"
            />
          </a-form-item>
        </div>
        <a-form-item
          v-else
          :label="$t('标签')"
        >
          <a-input
            v-model:value="analyticsSemanticForm.knowledge_tags"
            :placeholder="$t('对应 knowledgeTags，多个标签用逗号分隔')"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="createVersionDialog.visible"
      :title="$t('创建待提交版本')"
      :ok-text="$t('创建待提交版本')"
      :cancel-text="$t('取消')"
      :confirm-loading="createVersionDialog.submitting"
      :mask-closable="false"
      @ok="confirmCreateReleaseCandidate"
    >
      <div class="create-version-confirm">
        <p class="create-version-confirm__lead"> {{ $t('将当前草稿保存为') }} <strong>{{ createVersionDialog.version }}</strong> {{ $t('的待提交版本。检查通过后，用户确认即可直接发布。') }} </p>
        <a-form layout="vertical">
          <a-form-item :label="$t('版本说明（可选）')">
            <a-textarea
              v-model:value="createVersionDialog.description"
              :rows="3"
              :maxlength="500"
              show-count
              :placeholder="$t('例如：新增客户对象、补充订单关系、调整身份规则等')"
            />
          </a-form-item>
        </a-form>
      </div>
    </a-modal>
        </div>

    <!-- 本体锁定（加锁确认 / 锁定清单）：口径见
         docs/architecture/2026-10-01-本体锁定与写门禁口径.md —— 解锁只有这条人工路径。 -->
    <WorkbenchOntologyLockModal
      :open="ontologyLockModal.open"
      :mode="ontologyLockModal.mode"
      :targets="ontologyLockModal.targets"
      :locks="ontologyLockRowsForModal"
      :loading="ontologyLocksLoading"
      :can-edit="governancePermissions.canEdit"
      @update:open="value => { ontologyLockModal.open = value }"
      @submit-lock="submitOntologyLock"
      @submit-unlock="submitOntologyUnlock"
    />
</div>
</template>

<style scoped>
.project-workbench {
  --workbench-title-row-height: 56px;
  position: relative;
  /* 用户 2026-09-25：底部不要多余缝隙。原来写死 calc(100vh - 56px)（过时魔数：实际顶部偏移是 48px），
     比父容器 .shell-right-route(1080-48=1032) 矮 8px，左树底部操作区下方就露出 8px 缝。
     改成填满父容器即可（父容器高度是确定的，min-height 仍兜底小屏）。 */
  height: 100%;
  min-height: 680px;
  display: grid;
  gap: 0;
  overflow: hidden;
  background: #fff;
  transition: grid-template-columns 120ms cubic-bezier(.2, .8, .2, 1);
}

/* AI 面板切到左侧（主驾驶）：AI + conversation-handle 排到最左，
   资源栏第二栏，画布在最右（默认 order:0）。 */
.project-workbench.ai-panel-left :deep(.ai-shell) { order: -4; }
/* .conversation-resize-handle 已随 AI 面板上移到三栏壳而删除（方案 §10.1）。 */
.project-workbench.ai-panel-left :deep(.resource-shell) { order: -2; }
.project-workbench.ai-panel-left > .left-panel-resize-handle { order: -1; }
/* 左位置时画布左边贴资源栏、右边贴页面边界，翻转画布边框方向 */
.project-workbench.ai-panel-left > .canvas-shell { border-left: 0; border-right: 1px solid #e2e8f0; }

/* 本体模型面板的子视图标签条（方案 §10.6）。
   强调用底色/圆角，不用左侧竖条装饰（用户前端规范）。 */
.workbench-subview-tabs {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 4px 8px;
  border-bottom: 1px solid #eef2f7;
  background: #fff;
  overflow-x: auto;
  scrollbar-width: none;
}

.workbench-subview-tabs::-webkit-scrollbar {
  display: none;
}

.workbench-subview-tab {
  flex: 0 0 auto;
  height: 26px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  cursor: pointer;
}

.workbench-subview-tab:hover {
  background: #f1f5f9;
  color: #334155;
}

.workbench-subview-tab.active {
  background: #eef2ff;
  color: #4f46e5;
  font-weight: 600;
}

/* 画布根节点自身是 height:100%；多出一条标签后总高会溢出并被 canvas-shell 裁掉，
   改成"占满剩余空间"，有无标签条都成立。 */
.canvas-shell > .workbench-ontology-graph {
  height: auto;
  flex: 1 1 auto;
  min-height: 0;
}

.canvas-shell {
  position: relative;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-top: 0;
  border-right: 0;
}

.panel-resize-handle {
  cursor: col-resize;
  background: #fff;
  border-top: 1px solid #e2e8f0;
  border-bottom: 1px solid #e2e8f0;
}

/* 三轨显式定位（方案 §10.1：资源栏 / 0px 分隔轨 / 画布）。
   不能只靠自动排布：数据来源「结构画布」子视图把资源栏整块隐藏（display:none），
   资源栏一脱离网格，分隔轨与画布就各自前移一列、画布塌成 1px 宽（2026-09-25 真机复现）。
   绝对定位的 WorkbenchSkeleton 不占单元格，AI 面板已上移到三栏壳（原 .ai-shell 不再渲染），
   因此这里显式指定列不会与其它布局规则打架。 */
.project-workbench > :deep(.resource-shell) {
  grid-column: 1;
  grid-row: 1;
}

.project-workbench > .left-panel-resize-handle {
  grid-column: 2;
  grid-row: 1;
}

.project-workbench > .canvas-shell {
  grid-column: 3;
  grid-row: 1;
}

/* 资源栏收起/展开（用户 2026-09-25 恢复；所有模块统一）。
   贴画布左缘、垂直居中：不压画布标题/筛选行，收起时又在面板最左侧够得到。
   这是控件而不是装饰条（无 border-left 竖线，做成右侧圆角的贴边小页签）。 */
.resource-pane-toggle {
  position: absolute;
  top: 50%;
  left: 0;
  transform: translateY(-50%);
  z-index: 32;
  width: 22px;
  height: 48px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 1px solid #dbe3ef;
  border-left: 0;
  border-radius: 0 8px 8px 0;
  background: #fff;
  color: #64748b;
  font-size: 12px;
  cursor: pointer;
  box-shadow: 0 6px 14px rgba(15, 23, 42, .08);
}

.resource-pane-toggle:hover {
  border-color: #c7d2fe;
  background: #f8faff;
  color: #4f46e5;
}

.panel-resize-handle.disabled {
  cursor: default;
  pointer-events: none;
  border: 0;
  background: transparent;
}

.panel-resize-handle:hover {
  background: #e0e7ff;
}

.left-panel-resize-handle {
  width: 6px;
  justify-self: center;
  z-index: 4;
  border: 0;
  background: transparent;
}

.left-panel-resize-handle:hover {
  background: rgba(79, 70, 229, .12);
}

.industry-knowledge-pack-panel {
  display: grid;
  gap: 12px;
}

.industry-knowledge-pack-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid #edf2f7;
}

.industry-knowledge-pack-head div {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.industry-knowledge-pack-head strong {
  color: #0f172a;
  font-size: 14px;
  font-weight: 760;
}

.industry-knowledge-pack-head span {
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}

.industry-knowledge-usage-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.industry-knowledge-usage-strip span {
  flex: 0 0 auto;
  color: #0f172a;
  font-size: 12px;
  font-weight: 700;
}

.industry-knowledge-usage-strip em {
  min-width: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 12px;
  font-style: normal;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.industry-knowledge-pack-list {
  max-height: min(760px, calc(100vh - 230px));
  display: grid;
  gap: 10px;
  overflow: auto;
  padding-right: 2px;
}

.industry-knowledge-pack-workbench {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
  max-height: min(780px, calc(100vh - 210px));
}

.industry-knowledge-pack-item {
  min-width: 0;
  width: 100%;
  display: block;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
  cursor: pointer;
  text-align: left;
}

.industry-knowledge-pack-item:hover {
  border-color: #c7d2fe;
  background: #f8fbff;
}

.industry-knowledge-pack-item.active {
  border-color: #a5b4fc;
  background: #eef2ff;
  box-shadow: inset 0 0 0 1px rgba(99, 102, 241, .16);
}

.industry-knowledge-pack-main {
  min-width: 0;
  display: grid;
  gap: 8px;
}

.industry-knowledge-pack-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.industry-knowledge-pack-title strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 14px;
  font-weight: 760;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.industry-knowledge-pack-title span {
  flex: 0 0 auto;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
  line-height: 22px;
}

.industry-knowledge-pack-main p {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 20px;
}

.industry-knowledge-pack-stats,
.industry-knowledge-pack-compare,
.industry-knowledge-pack-preview {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.industry-knowledge-pack-stats span {
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  line-height: 22px;
}

.industry-knowledge-pack-compare span {
  height: 22px;
  padding: 0 8px;
  border: 1px solid #dbeafe;
  border-radius: 999px;
  background: #f8fbff;
  color: #1d4ed8;
  font-size: 12px;
  line-height: 20px;
}

.industry-knowledge-pack-preview span {
  max-width: 220px;
  height: 22px;
  overflow: hidden;
  padding: 0 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.industry-knowledge-pack-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: flex-start;
  gap: 6px;
}

.industry-knowledge-pack-usage {
  display: grid;
  gap: 8px;
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fbfdff;
}

.industry-knowledge-pack-usage > div:first-child {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.industry-knowledge-pack-usage strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 760;
}

.industry-knowledge-pack-usage span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.industry-knowledge-pack-usage-list {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 7px;
}

.industry-knowledge-pack-usage-item {
  min-width: 0;
  display: grid;
  gap: 4px;
  padding: 8px;
  border: 1px solid #e2e8f0;
  border-radius: 7px;
  background: #ffffff;
  cursor: default;
  text-align: left;
}

.industry-knowledge-pack-usage-item span {
  width: fit-content;
  padding: 0 6px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  line-height: 18px;
}

.industry-knowledge-pack-usage-item strong {
  overflow: hidden;
  color: #0f172a;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.industry-knowledge-pack-usage-item em {
  display: -webkit-box;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 17px;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.industry-knowledge-pack-detail {
  min-width: 0;
  display: grid;
  gap: 12px;
  align-content: start;
  max-height: min(760px, calc(100vh - 230px));
  overflow: auto;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #ffffff;
}

.industry-knowledge-pack-detail--empty {
  min-height: 420px;
  place-content: center;
  justify-items: center;
  color: #64748b;
  text-align: center;
}

.industry-knowledge-pack-detail--empty strong {
  color: #0f172a;
  font-size: 15px;
}

.industry-knowledge-pack-detail--empty span {
  max-width: 320px;
  font-size: 12px;
  line-height: 1.7;
}

.industry-knowledge-pack-detail-head {
  display: flex;
  justify-content: space-between;
  gap: 14px;
}

.industry-knowledge-pack-detail-head > div:first-child {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.industry-knowledge-pack-detail-head span {
  color: #64748b;
  font-size: 12px;
}

.industry-knowledge-pack-detail-head strong {
  color: #0f172a;
  font-size: 15px;
  font-weight: 760;
}

.industry-knowledge-pack-detail-head p {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 20px;
}

.industry-knowledge-pack-detail-loading {
  min-height: 380px;
  display: grid;
  align-content: center;
  gap: 12px;
  padding: 24px;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  color: #64748b;
  font-size: 12px;
}

.industry-knowledge-pack-detail-loading--error {
  justify-items: start;
}

.industry-knowledge-pack-detail-loading--error strong {
  color: #0f172a;
  font-size: 13px;
}

.industry-knowledge-pack-explain {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.industry-knowledge-pack-explain div {
  display: grid;
  gap: 4px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
}

.industry-knowledge-pack-explain b,
.industry-knowledge-pack-composition > strong,
.industry-knowledge-pack-graph-head strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 760;
}

.industry-knowledge-pack-explain span,
.industry-knowledge-pack-graph-head span,
.industry-knowledge-pack-type-groups em {
  color: #64748b;
  font-size: 12px;
  line-height: 19px;
}

.industry-knowledge-pack-visual {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 12px;
  align-items: start;
}

.industry-knowledge-pack-graph,
.industry-knowledge-pack-composition {
  min-width: 0;
  display: grid;
  gap: 10px;
  align-content: start;
  border: 1px solid #e2e8f0;
  border-radius: 9px;
  background: #ffffff;
}

.industry-knowledge-pack-graph {
  height: 520px;
  overflow: hidden;
}

.industry-knowledge-pack-graph-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px 0;
}

.industry-knowledge-pack-graph :deep(.semantic-graph) {
  min-height: 460px;
  height: 460px !important;
}

.industry-knowledge-pack-composition {
  max-height: 520px;
  overflow: auto;
  padding: 12px;
}

.industry-knowledge-pack-type-groups {
  display: grid;
  gap: 7px;
}

.industry-knowledge-pack-type-groups div {
  min-width: 0;
  display: grid;
  gap: 2px;
  padding: 8px 9px;
  border-radius: 7px;
  background: #f8fafc;
}

.industry-knowledge-pack-type-groups span {
  color: #334155;
  font-size: 12px;
  font-weight: 700;
}

.industry-knowledge-pack-empty {
  display: grid;
  place-items: center;
  min-height: 120px;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 13px;
}

.knowledge-asset-form {
  padding-top: 4px;
}

.knowledge-asset-form-hint {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.analytics-semantic-form {
  padding-top: 4px;
}

.question-action-form {
  padding-top: 4px;
}

.question-import-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.question-import-header div {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.question-import-header strong {
  color: #0f172a;
  font-size: 14px;
}

.question-import-header span {
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}

.question-import-preview {
  display: grid;
  gap: 8px;
  margin-top: 14px;
}

.question-import-preview > strong {
  color: #0f172a;
  font-size: 13px;
}

.knowledge-asset-form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
}

@media (max-width: 1180px) {
  .knowledge-asset-form-grid {
    grid-template-columns: 1fr;
  }
}

.knowledge-attribute-editor {
  display: grid;
  gap: 8px;
  margin-top: 4px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.knowledge-attribute-editor-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.knowledge-attribute-editor-head > div {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.knowledge-attribute-editor-head strong {
  color: #0f172a;
  font-size: 13px;
}

.knowledge-attribute-editor-head span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.knowledge-attribute-editor-grid {
  display: grid;
  grid-template-columns: minmax(140px, 1.4fr) 110px 44px 44px minmax(140px, 1.2fr) 32px;
  gap: 8px;
  align-items: center;
}

.knowledge-attribute-editor-grid--head {
  padding: 0 2px;
  color: #64748b;
  font-size: 12px;
}

.knowledge-attribute-editor-grid .col-check {
  text-align: center;
}

.knowledge-attribute-editor-grid .col-ops {
  display: flex;
  justify-content: center;
}

.knowledge-attribute-editor-grid :deep(.ant-checkbox-wrapper) {
  display: flex;
  justify-content: center;
  margin: 0;
}

.knowledge-attribute-editor-row--removed {
  opacity: 0.55;
}

.knowledge-attribute-editor-empty {
  padding: 14px 0 4px;
  text-align: center;
  color: #94a3b8;
  font-size: 12px;
}

/* ── 已标记为不需要的表（移除/恢复）弹框 ── */
.excluded-tables-body {
  display: grid;
  gap: 12px;
}

.excluded-tables-lead {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 18px;
}

.excluded-tables-list {
  display: grid;
  gap: 6px;
  max-height: 46vh;
  overflow-y: auto;
}

.excluded-tables-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border: 1px solid #f1f5f9;
  border-radius: 8px;
  background: #fff;
}

.excluded-tables-item span {
  min-width: 0;
  color: #334155;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.excluded-tables-empty {
  margin: 0;
  padding: 18px 0;
  text-align: center;
  color: #94a3b8;
  font-size: 12px;
}

.excluded-tables-footer {
  display: flex;
  justify-content: flex-end;
}

.create-version-confirm__lead {
  margin: 0 0 12px;
  color: #475569;
  font-size: 13px;
  line-height: 20px;
}

.create-version-confirm__lead strong {
  color: #4f46e5;
  font-weight: 700;
}
</style>



<style scoped>
/* 方案 A（用户 2026-09-25）：根容器 flex 列，顶栏在上；下面 .workbench-grid 才是「左树 + 画布」网格。 */
.project-workbench { display: flex; flex-direction: column; }
.workbench-grid { flex: 1 1 auto; min-height: 0; min-width: 0; display: grid; gap: 0; overflow: hidden; }
.workbench-grid > .resource-shell { grid-column: 1; grid-row: 1; }
.workbench-grid > .left-panel-resize-handle { grid-column: 2; grid-row: 1; }
.workbench-grid > .canvas-shell { grid-column: 3; grid-row: 1; }
</style>




<style scoped>
/* 用户 2026-09-25：顶栏只占画布列的第一行，左树列跨两行通到顶部。
   所有摆放都显式写清（本会话踩过"跟隐式 grid 摆放打架"的坑：顶栏与左树重叠、画布被顶到 944px）。 */
.workbench-grid { grid-template-rows: auto minmax(0, 1fr); }
.workbench-grid > .module-toolbar { grid-column: 3; grid-row: 1; }
.workbench-grid > .resource-shell { grid-column: 1; grid-row: 1 / span 2; }
.workbench-grid > .left-panel-resize-handle { grid-column: 2; grid-row: 1 / span 2; }
.workbench-grid > .canvas-shell { grid-column: 3; grid-row: 2; }
</style>




























































