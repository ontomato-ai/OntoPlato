<script setup>
import { relationshipDefinitionPayload, isObjectRelationship } from '@/views/ontology-modeling/objectRelationshipDefinition.js'
import { pollRelationshipValidation } from '@/views/ontology-modeling/relationshipValidation.js'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
// 本体锁定判定（对象清单里的「锁」徽标）：与资源树 / 关系图谱同一份实现
import { resolveOntologyItemLock } from './workbenchOntologyLocks.js'
import { zeroSampleRelationshipKeys } from './workbenchRelationshipDiagnostics.js'
import {
  FullscreenExitOutlined,
  FullscreenOutlined,
  PartitionOutlined,
  SyncOutlined,
} from '@ant-design/icons-vue'
import QuickStartModal from '@/components/ontology/QuickStartModal.vue'
import api from '@/api'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { confirmOntologyDelete } from '@/utils/ontologyDeleteConfirm.js'
import { useAuthzStore } from '@/stores/authz'
import { useOntologyStore } from '@/stores/ontology'
import { useProjectStore } from '@/stores/project'
import {
  useOntologyHelpers,
  useOntologyModals,
  useOntologyOperations,
  useOntologyPermissions,
  useVersionManagement,
} from '@/views/ontology-modeling/composables'
import {
  DomainModal,
  ObjectModal,
  OntologyModelingToolbar,
  RelationModal,
} from '@/views/ontology-modeling/components'
import WorkbenchRelationGraph from './WorkbenchRelationGraph.vue'
import WorkbenchProcessGraph from './WorkbenchProcessGraph.vue'
// 业务域竖排栏杆：与手动建模画布右画布**同一个组件**（用户 2026-10-13：两个本体视图切业务域要一致）
import WorkbenchDomainRail from './components/WorkbenchDomainRail.vue'
import WorkbenchSourceStructureGraph from './WorkbenchSourceStructureGraph.vue'
import WorkbenchKnowledgeWorkspace from './WorkbenchKnowledgeWorkspace.vue'
// 用户 2026-09-30（拍板"全删"）：`WorkbenchQuestionValidationList.vue` 已删除（老业务问题页面下线）。
// 问数语义改用列表视图（2026-09-25）；导图组件保留，切回只需把下面这行换成 list 组件并还原模板分支。
// import WorkbenchAnalyticsSemanticWorkspace from './WorkbenchAnalyticsSemanticWorkspace.vue'
import WorkbenchAnalyticsSemanticList from './WorkbenchAnalyticsSemanticList.vue'
import WorkbenchEmptyGuide from './WorkbenchEmptyGuide.vue'
import FusionSourcePanel from './FusionSourcePanel.vue'
import { ontologyClassMatches } from './workbenchMappingUtils'
import { summarizeMappingRuleCoverage } from './workbenchTreeBuilders'
import { attributeCoveragePercent, buildSourceCoverageSummary } from './workbenchSourceCoverage.js'
import { t as i18nT } from '@/i18n'

const props = defineProps({
  projectId: { type: Number, default: 0 },
  graphView: { type: String, default: 'source' },
  governanceIssueFlags: { type: Object, default: () => ({}) },
  /** 本体锁清单：透传给关系图谱，让被锁的对象/业务域在画布上也挂「锁」徽标（用户 2026-10-14）。 */
  ontologyLocks: { type: Array, default: () => [] },
  // `modelingHealthScore` / `modelingHealthTone` 两个 prop 随 2026-10-14「删掉建模质量总分」一起删除。
  selectedSourceFieldKey: { type: String, default: '' },
  selectedSourceTableKey: { type: String, default: '' },
  highlightedSourceTableKeys: { type: Array, default: () => [] },
  highlightedSourceFieldKeys: { type: Array, default: () => [] },
  mappingDefinitions: { type: Array, default: () => [] },
  relationMappingDefinitions: { type: Array, default: () => [] },
  sourceSchemaTables: { type: Array, default: () => [] },
  datasourceCount: { type: Number, default: 0 },
  knowledgeCount: { type: Number, default: 0 },
  selectedOntologyObjectName: { type: String, default: '' },
  selectedOntologyRelationKey: { type: String, default: '' },
  selectedOntologyRelationGroupKey: { type: String, default: '' },
  relationDomainFilter: { type: String, default: '' },
  externalAffectedClassNames: { type: Array, default: () => [] },
  showKnowledgeGraphTab: { type: Boolean, default: false },
  knowledgeAssets: { type: Object, default: () => ({}) },
  flowOpenRequest: { type: Object, default: null },
  analyticsSemanticAssets: { type: Array, default: () => [] },
  selectedAnalyticsSemanticKey: { type: String, default: '' },
  questionSummary: { type: Object, default: () => ({}) },
  questionSupportStats: { type: Object, default: () => ({}) },
  selectedQuestionTreeKey: { type: String, default: '' },
  focusedAssetType: { type: String, default: '' },
  focusedAssetKey: { type: String, default: '' },
  governanceStateLabel: { type: String, default: '草稿' },
  governanceLifecycleHint: { type: String, default: '' },
  governanceLifecycleTone: { type: String, default: 'changed' },
  // 2026-10-14：`modelingHealthScore` / `modelingHealthTone` 已随「删掉建模质量总分」移除
  // （本体模型左下角状态条不再显示那个孤零零的总分，只留看得懂的三个比率）。
  fieldCoverageRate: { type: [Number, String], default: null },
  // 与发布检查弹框共用当前工作稿的属性映射率。
  mappingRate: { type: Number, default: null },
  coverageSummary: { type: Object, default: () => ({}) },
  // 项目级待办入口已上移到项目顶部栏（项目产物图标旁），画布底部不再重复展示
  canPublishOntology: { type: Boolean, default: false },
  publishDisabledReason: { type: String, default: '' },
  // 数据源视图统计栏与画布徽标
  sourceChanges: { type: Array, default: () => [] },
  sourceChangePendingCount: { type: [Number, String], default: 0 },
  sourceQualityFindingCount: { type: [Number, String], default: 0 },
  // 「把图谱放到最大」的状态由工作台持有（它才管得住左树与 AI 面板）
  maximized: { type: Boolean, default: false },
})

const emit = defineEmits([
  'update:graph-view',
  // 用户 2026-09-30：可回答率 → 请工作台把左侧 rail TAB 切到「知识资产」（画布视图由画布自己切）。
  'open-business-questions',
  // 「在建模画布里继续」（用户 2026-10-10 十三次反馈）：把当前业务域/选中对象带给手动建模画布，
  // 让两个本体视图连成一条动线，而不是各干各的。视图切换与画布打开都在工作台侧。
  'open-modeling-canvas',
  'open-modeling-scope',
  'request-source-schema',
  'request-relation-mappings',
  // 「把图谱放到最大」：状态由工作台持有（它才管得住左树与 AI 面板），画布只发意图
  'toggle-maximize',
  'select-node',
  'select-relation',
  'select-attribute',
  // 属性编辑/新增收敛到工作台唯一入口（含字段映射的完整弹框，用户 2026-10-11 现场反馈）：
  // 画布只发意图，弹框由 ProjectWorkbench.openWorkbenchAttributeEditor 打开。
  'edit-attribute',
  'create-attribute',
  'structure-focus',
  'clear-selection',
  'open-detail',
  'locate-source-table',
  'open-editor',
  'show-issues',
  'mapping-draft',
  'open-relation-ai',
  'clear-attribute-source-focus',
  'open-file-upload',
  'create-datasource',
  'upload-knowledge-document',
  'source-relationships-changed',
  'edit-source-table',
  'remove-source-table',
  'create-analytics-semantic',
  'edit-analytics-semantic',
  'delete-analytics-semantic',
  'analytics-semantic-action',
  'workbench-primary-action',
  'open-modeling-report',
  'open-field-coverage',
  'open-mapping-coverage',
  'open-version-history-drawer',
  'request-publish-version',
  'external-ontology-sync',
  'open-governance',
  'open-data-preview',
  'open-synthetic-data',
  // 画布框选后的批量加/解锁（用户 2026-10-01）
  'ontology-lock-selection',
  'open-governance-todos',
  'open-change-todos',
  'open-quality-center',
  'flow-saved',
  'flow-opened',
  'retry-flows',
  'create-flow',
  'create-extraction',
  'upload-document',
  'start-interview',
  'open-ai-panel',
  'ai-complete-flow',
  'edit-mode-change',
  // 知识资产三分 TAB（2026-09-25）：清单视图里的动作原样透传给工作台
  'knowledge-row-action',
  'knowledge-action',
  'question-action',
  'ontology-structure-updated',
  'modeling-action',
])

const graphViewRef = ref(null)
// 用户 2026-09-30：「对象视图」已下线，其画布 ref 一并移除。
const activeGraphView = ref(props.graphView || 'source')
/**
 * 关系图谱的显示模式（用户 2026-11-25）：
 *  - semantic：业务域星型，看域边界与核心对象；
 *  - process：业务流程视图，看对象之间的先后流转。
 * 只影响渲染，不改动本体数据；按项目记住选择。
 */
// v2：2026-11-25 波叔要求默认进关系图谱；换键让历史选择失效，之后仍记忆用户手动切换
const RELATION_VIEW_MODE_KEY = 'workbench:relation-view-mode:v2'
const relationViewMode = ref(readRelationViewMode(props.projectId))

function readRelationViewMode(projectId) {
  try {
    const saved = window.localStorage.getItem(`${RELATION_VIEW_MODE_KEY}:${projectId || 0}`)
    return saved === 'process' ? 'process' : 'semantic'
  } catch (error) {
    return 'semantic'
  }
}

function setRelationViewMode(mode) {
  objectMenu.value = null
  const next = mode === 'process' ? 'process' : 'semantic'
  if (relationViewMode.value === next) return
  relationViewMode.value = next
  try {
    window.localStorage.setItem(`${RELATION_VIEW_MODE_KEY}:${props.projectId || 0}`, next)
  } catch (error) {
    // localStorage 不可用（隐私模式）时只影响记忆，不影响本次使用
  }
}

watch(() => props.projectId, projectId => {
  relationViewMode.value = readRelationViewMode(projectId)
})
const ontologyStore = useOntologyStore()
const aiRuntimeStore = useAiRuntimeStore()
const authzStore = useAuthzStore()
const projectStore = useProjectStore()

// 用户 2026-10-10：对象弹框的「AI 取名」已去掉（命名由建模者按业务决定），
// 这里不再需要 objectAiGenerating / objectAiName 两个状态。
const graphEditMode = ref(false)
const relationEditTool = ref('select')
const relationLinkSourceId = ref('')
const selectedNode = ref(null)
const objectMenu = ref(null)
const objectMenuRef = ref(null)
const selectedRelation = ref(null)
const selectedAttributeKey = ref('')
const pendingNodePos = ref(null)
const graphDeleteHoverTarget = ref({ type: null, target: null })
const deleteConfirmOpening = ref(false)
const modelingLaunchMode = ref('model_ontology')
const schemaChangeCount = ref(0)
const schemaChangeAffectedClasses = ref([])
const layoutSaveBuffer = ref(null)
const undoStack = ref([])
const redoStack = ref([])
const relationDomainFilter = ref(null)
const relationNeighborhoodDepth = ref(0)
let layoutSaveTimer = null

const currentProjectId = computed(() => Number(props.projectId || projectStore.currentProjectId || 0) || null)
const currentOntologyId = computed(() => ontologyStore.currentModel?.id ? String(ontologyStore.currentModel.id) : null)

const highlightedOntologyObjectName = computed(() => selectedNode.value?.class_name || props.selectedOntologyObjectName || '')
const highlightedOntologyRelationId = computed(() => selectedRelation.value ? relationIdentity(selectedRelation.value) : props.selectedOntologyRelationKey || '')
const combinedAffectedClassNames = computed(() => {
  const names = new Set()
  for (const value of [...schemaChangeAffectedClasses.value, ...props.externalAffectedClassNames]) {
    const text = String(value || '').trim()
    if (text) names.add(text)
  }
  return Array.from(names)
})

const zeroSampleRelationIds = computed(() => zeroSampleRelationshipKeys(ontologyData.value.relationships || []))
const zeroSampleRelationCount = computed(() => zeroSampleRelationIds.value.size)
const highlightZeroSampleRelations = ref(false)

function toggleZeroSampleRelationHighlight() {
  highlightZeroSampleRelations.value = !highlightZeroSampleRelations.value
  if (highlightZeroSampleRelations.value && !zeroSampleRelationCount.value) {
    message.info(i18nT('当前没有样本试连为 0 的关系'))
  }
}

const ontologyData = computed(() => {
  const modelJson = ontologyStore.currentModel?.graph || {}
  return {
    classes: modelJson.classes || [],
    relationships: modelJson.relationships || [],
    constraints: modelJson.constraints || [],
    domains: modelJson.domains || [],
    layout: modelJson.layout || null,
    metadata: modelJson.metadata || {},
    mapping_definitions: props.mappingDefinitions || [],
  }
})
const mappingStatus = computed(() => summarizeMappingRuleCoverage(
  ontologyData.value,
  ontologyData.value.classes,
  ontologyData.value.mapping_definitions,
))
const sourceCoverageMetrics = computed(() => buildSourceCoverageSummary(
  props.sourceSchemaTables,
  props.coverageSummary,
))
/**
 * 用户 2026-09-30（口径归一）：**属性维度**取自后端 coverage summary 的 `attribute_coverage`
 * —— 它与发布门禁 `source_backed_attribute_without_field_mapping`（"N 个属性尚未完成字段映射"）**同源**，
 * 是"能不能发出去"的约束；源字段覆盖率只是源侧诊断。画布主指标改为前者，避免"源字段 100% 却发布被拦"。
 * 后端没给（老接口/空模型）时返回 null，模板显示空值。
 */
const attributeCoverageMetrics = computed(() => {
  const raw = props.coverageSummary?.attribute_coverage || {}
  const total = Number(raw.total_attribute_count || 0)
  if (!total) return null
  const mapped = Number(raw.mapped_attribute_count || 0)
  const unmapped = Number(raw.unmapped_attribute_count ?? Math.max(total - mapped, 0))
  return {
    total,
    mapped,
    unmapped,
    requiredUnmapped: Number(raw.required_unmapped_count || 0),
    // 已按「依据不足」落定到属性的处置（2026-10-12 口径归一）：不算未完成映射、不阻断发布，
    // 但要对外说明，避免用户以为它凭空消失了。
    unresolvedDisposed: Number(raw.unresolved_attribute_count || 0),
    rate: attributeCoveragePercent(raw),
  }
})

const hasSourceStructure = computed(() => (props.sourceSchemaTables || []).some(table => {
  const name = table.table_name || table.name || table.title
  const fields = table.fields || table.columns || []
  return Boolean(name || fields.length)
}))
const fusionShell = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'
const fusionSourcePage = computed(() => fusionShell && activeGraphView.value === 'source' && shouldShowWorkbenchEmptyGuide.value)
const fusionLegacyNotice = computed(() => fusionShell && activeGraphView.value === 'source' && !shouldShowWorkbenchEmptyGuide.value && datasourceCount.value > 0)
const datasourceCount = computed(() => Number(props.datasourceCount || 0))
const knowledgeCount = computed(() => Number(props.knowledgeCount || 0))
const hasDatasource = computed(() => Boolean(datasourceCount.value || hasSourceStructure.value || props.sourceSchemaTables?.length))
const hasKnowledge = computed(() => knowledgeCount.value > 0)
const hasOntologyModel = computed(() => Boolean((ontologyData.value.classes || []).length || (ontologyData.value.relationships || []).length))
const objectCount = computed(() => (ontologyData.value.classes || []).length)
const relationCount = computed(() => (ontologyData.value.relationships || []).length)
/** 问数语义空态判定（用户 2026-09-25）：没有语义资产时也展示能力页。 */
const hasAnalyticsSemantics = computed(() => (props.analyticsSemanticAssets || []).length > 0)
const shouldShowWorkbenchEmptyGuide = computed(() => {
  if (activeGraphView.value === 'source') return !hasSourceStructure.value
  if (activeGraphView.value === 'relation') return !hasOntologyModel.value
  // 知识资产：没有知识资产时也走**整幅能力页**（不再用"流程画布空白页"当占位，
  // 用户 2026-09-25：与数据源空态一致——直接展示平台能力、点击即可发起）。
  if (activeGraphView.value === 'knowledge') return !hasKnowledge.value
  // 问数语义同理（用户 2026-09-25）：没有语义资产时展示能力页，不用工作台自己的空态。
  if (activeGraphView.value === 'analytics-semantics') return !hasAnalyticsSemantics.value
  return false
})

// ⚠️ 「全图 / 1 跳 / 2 跳 / 3 跳」这个下拉**已删**（用户 2026-10-13："干掉，没有什么意义"）：
// 邻域探索入口去掉后 `relationNeighborhoodDepth` 恒为 0（＝全图），下游（`WorkbenchRelationGraph`
// 的 `relation-neighborhood-depth`）拿到 0 就是"不过滤"——保留这个 0 值，避免改渲染器。

function formatQualityMetric(value, suffix) {
  if (value === null || value === undefined || value === '') return '--'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return '--'
  // 2026-10-15 用户：「字段映射率的口径还是不太对，两个地方没有保持一致」——
  // 状态栏显示 100%、发布检查弹框显示 99.6%，**不是取值不同，是这里 `Math.round` 把 99.6 抹成了 100**。
  // 与发布检查弹框统一：整数照旧，有小数就保留 1 位。
  const rounded = Math.round(numeric * 10) / 10
  return `${Number.isInteger(rounded) ? rounded : rounded.toFixed(1)}${suffix}`
}

function qualityMetricTone(value, preferredTone = '') {
  if (value === null || value === undefined || value === '') return 'unknown'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return 'unknown'
  if (preferredTone === 'warn' || numeric < 75) return 'warn'
  if (preferredTone === 'good' || numeric >= 90) return 'good'
  return 'ok'
}

function formatRateMetric(status = {}) {
  const total = Number(status.total)
  if (!Number.isFinite(total) || total <= 0) return '--'
  const completedValue = status.mapped ?? status.answerable
  const mapped = Math.min(total, Math.max(0, Number(completedValue) || 0))
  const rate = Number.isFinite(Number(status.coverageRate))
    ? Math.max(0, Math.min(100, Math.round(Number(status.coverageRate) * 10) / 10))
    : Math.round((mapped / total) * 1000) / 10
  return `${rate}%`
}

function formatQuestionSupportMetric(stats = {}) {
  const total = Number(stats.total)
  if (!Number.isFinite(total) || total <= 0) return '--'
  const answerable = Math.min(total, Math.max(0, Number(stats.answerable) || 0))
  const rate = Number.isFinite(Number(stats.rate))
    ? Math.max(0, Math.min(100, Math.round(Number(stats.rate))))
    : Math.round((answerable / total) * 100)
  return `${rate}%`
}

function formatSourceRateMetric(value, total) {
  const count = Number(total)
  const rate = Number(value)
  if (!Number.isFinite(count) || count <= 0 || !Number.isFinite(rate)) return '--'
  return `${Math.max(0, Math.min(100, Math.round(rate * 10) / 10))}%`
}

function formatProblemMetric(value) {
  const count = Number(value)
  if (!Number.isFinite(count) || count <= 0) return i18nT('无')
  return i18nT('{0}项', [Math.round(count)])
}

function problemMetricTone(value) {
  const count = Number(value)
  return Number.isFinite(count) && count > 0 ? 'warn' : 'good'
}

/**
 * 业务域栏杆的条目（用户 2026-10-13）：把原来的 `relationDomainOptions`（下拉的选项）**升级成带对象数**的栏杆条目，
 * 域 key 口径不变（`class.domain || class.domain_id`，与 `relationDomainFilter` 一致）：
 * 点一项＝只看这个域；再点一次它、或点「全部」＝回到全部。
 */
const relationDomainRailItems = computed(() => {
  const domains = ontologyData.value.domains || []
  const tally = new Map()
  for (const item of ontologyData.value.classes || []) {
    const key = String(item.domain || item.domain_id || '')
    if (!key) continue
    tally.set(key, (tally.get(key) || 0) + 1)
  }
  return [...tally.entries()]
    .map(([key, count]) => {
      const domain = domains.find(item => String(item.id || item.name || item.domain_id || item.domain_key) === key || item.name === key)
      return {
        key,
        label: domain?.name_zh || domain?.display_name || domain?.domain_name || domain?.name || key,
        count,
      }
    })
    .sort((a, b) => b.count - a.count)
})
/** 点栏杆里某个域：再点一次当前域＝回到全部（与画布那把栏杆同一手感）。 */
function selectRelationDomainFilter(key) {
  const current = String(relationDomainFilter.value || '')
  relationDomainFilter.value = current === String(key) ? null : key
  handleRelationViewControlChange()
}
/** 点「全部」＝清掉域过滤。 */
function clearRelationDomainFilter() {
  relationDomainFilter.value = null
  handleRelationViewControlChange()
}

function relationIdentity(relation = {}) {
  return String(
    relation.relationship_key
      || relation.relation_key
      || relation.id
      || relation.relation_id
      || `${relation.from_class || ''}__${relation.to_class || ''}__${relation.edge_name || relation.edge_alias || relation.name || ''}`,
  )
}

function resolveRelationDeleteKey(relation = {}) {
  return String(
    relation.relationship_key
      || relation.edge_name
      || relation.name
      || relation.relation_id
      || relation.id
      || ''
  ).trim()
}

function relationLifecycleLabel(relation = {}) {
  if ((relation.materialization_mode || 'source_backed') === 'semantic_only') return i18nT('语义已定义 · 不产生数据')
  const labels = {
    pending: i18nT('待配置/验证'),
    validated: i18nT('受控样本中已观察到连接实例'),
    blocked: i18nT('已阻断'),
    stale: i18nT('需复核'),
    not_required: i18nT('不产生数据'),
  }
  return labels[relation.materialization_status] || i18nT('待配置/验证')
}

// 邻域探索（「正在查看 X · N 层关联 + 退出探索」那条浮条）已随下拉一起删除 ——
// 没有切换档位之后它永远不会出现，`relationNeighborhoodDepth` 恒为 0＝全图。

const relationLayoutStorageKey = computed(() => {
  const project = currentProjectId.value || 'unknown'
  const ontology = currentOntologyId.value || 'draft'
  const model = ontologyStore.currentModel || {}
  const modelStamp = model.updated_at || model.updatedAt || model.version || model.created_at || model.createdAt || 'current'
  const structureStamp = `${ontologyData.value.classes.length}:${ontologyData.value.relationships.length}`
  return `datagov:relation-layout:${project}:${ontology}:${modelStamp}:${structureStamp}:default`
})

// 分域边框块显示状态也按同一键前缀持久化：刷新后恢复用户上次的模式，
// 与已保存的节点布局（带 domain_frames 标记）保持一致，避免模式错位导致域框重叠。
const relationDomainFramesStorageKey = computed(() => `${relationLayoutStorageKey.value}:domain-frames`)
const savedDomainFrames = ref(true)

const {
  createClass,
  updateClass,
  deleteClass,
  deleteAttribute,
  createRelation,
  updateRelation,
  deleteRelation,
  createDomain,
  updateDomain,
  deleteDomain,
  savingObject,
  savingRelation,
  savingDomain,
} = useOntologyOperations(currentProjectId, currentOntologyId, ontologyStore)

const {
  semanticLayers,
  getDomainColor,
  getDomainName,
} = useOntologyHelpers(ontologyData)

const {
  canEditOntologyStructure,
  canCreateAnyDomainObject,
  canTriggerModeling,
  getStructureEditDisabledReason,
  getCreateObjectDisabledReason,
  getTriggerModelingDisabledReason,
} = useOntologyPermissions(authzStore, ontologyData, selectedNode)

const {
  showObjectModal,
  editingObject,
  objectForm,
  openCreateObjectModal,
  openEditObjectModal,
  closeObjectModal,
  // 属性编辑不再走本组件的简陋 AttributeModal（工作台已收敛到「完整属性编辑弹框」，
  // 见 ProjectWorkbench.openWorkbenchAttributeEditor）；这里只保留向父级 emit 的入口。
  showRelationModal,
  editingRelation,
  relationForm,
  openCreateRelationModal,
  openEditRelationModal,
  closeRelationModal,
  showDomainModal,
  editingDomain,
  domainForm,
  openCreateDomainModal,
  openEditDomainModal,
  closeDomainModal,
  showModelingModal,
  openModelingModal,
  closeModelingModal,
} = useOntologyModals()

const {
  versionHistory,
  fetchVersionHistory,
} = useVersionManagement(currentProjectId, currentOntologyId, ontologyStore)

const modelingModalTitle = computed(() => (
  modelingLaunchMode.value === 'draft_ontology_objects' ? i18nT('AI 识别本体') : i18nT('一键本体建模')
))
const modelingModalOkText = computed(() => (
  modelingLaunchMode.value === 'draft_ontology_objects' ? i18nT('开始识别') : i18nT('开始建模')
))
const modelingModalDescription = computed(() => (
  modelingLaunchMode.value === 'draft_ontology_objects'
    ? i18nT('选择已有数据源和表后，AI 将基于知识、Schema 和样本识别对象、属性、身份规则与基础字段映射；关系留给下一步构图。')
    : i18nT('选择已有数据源和表后，AI 将完成对象、属性、关系、业务域、身份规则和基础字段映射。')
))

const isModeling = computed(() => {
  const task = ontologyStore.currentTask
  return task && ['pending', 'running'].includes(task.status)
})
const modelingStep = computed(() => ontologyStore.currentTask?.current_step || i18nT('等待调度'))
const modelingProgress = computed(() => Number(ontologyStore.currentTask?.progress || 0))

function uniqueNonEmptyStrings(values) {
  const seen = new Set()
  const result = []
  for (const value of values || []) {
    const text = String(value || '').trim()
    if (!text || seen.has(text.toLowerCase())) continue
    seen.add(text.toLowerCase())
    result.push(text)
  }
  return result
}

function buildCurrentOntologySourceScope() {
  const tableNames = []
  for (const cls of ontologyData.value.classes || []) {
    if (Array.isArray(cls.source_tables)) tableNames.push(...cls.source_tables)
    if (cls.source_table) tableNames.push(cls.source_table)
    for (const attr of cls.attributes || []) {
      if (attr.source_table) tableNames.push(attr.source_table)
      if (attr.table_name) tableNames.push(attr.table_name)
    }
  }
  return {
    tableNames: uniqueNonEmptyStrings(tableNames),
    selectedDatasources: [],
  }
}

function ontologyWorkbenchActionLabel(action) {
  const labels = {
    model_ontology: i18nT('一键本体建模'),
    draft_ontology_objects: i18nT('AI识别本体结构'),
    domain_modeling: i18nT('AI划分业务域'),
    relationship_modeling: i18nT('AI重建本体关系'),
    validate_business_questions: i18nT('AI验证业务问题'),
  }
  return labels[action] || i18nT('本体建模')
}

function updateWorkbenchGraphView(value) {
  activeGraphView.value = value
  emit('update:graph-view', value)
}

function handleSourceStructureTableClick(resource = {}) {
  // 用户 2026-11-25：点画布上的表 = 在左树定位并展开字段，不弹右侧详情浮框
  emit('locate-source-table', resource)
}

function handleSourceStructureFieldClick(resource = {}) {
  emit('open-detail', resource)
}

function handleSourceRelationshipsChanged() {
  // 画布内识别/确认/删除了关系事实：向上层请求刷新数据源结构数据
  emit('source-relationships-changed')
}

function handleSourceStructureOntologyTarget(payload = {}) {
  if (!payload.className) return
  // 用户 2026-09-30：「对象视图」已下线 —— 深链/旧 URL 里的 graphView=structure 一律归到关系图谱。
  updateWorkbenchGraphView('relation')
  if (!payload.attributeName) {
    const targetClass = ontologyData.value.classes.find(item => ontologyClassMatches(item, payload.className)) || {}
    const objectResource = {
      type: 'ontology-object',
      key: payload.className,
      title: payload.classAlias || targetClass.class_alias || targetClass.alias || payload.className || i18nT('本体对象'),
      kind: '本体对象',
      summary: i18nT('{0} 个属性', [targetClass.attributes?.length || 0]),
      defaultDrawerTab: 'detail',
      payload: targetClass,
      className: payload.className,
    }
    selectedNode.value = targetClass.class_name ? targetClass : { class_name: payload.className, class_alias: payload.classAlias || '' }
    selectedRelation.value = null
    selectedAttributeKey.value = ''
    emit('select-node', objectResource)
    emit('open-detail', objectResource)
    emit('structure-focus', {
      class_name: payload.className,
      className: payload.className,
    })
    return
  }
  const attributeResource = {
    type: 'ontology-attribute',
    key: `${payload.className}.${payload.attributeName}`,
    title: payload.attributeAlias || payload.attributeName || i18nT('本体属性'),
    kind: '本体属性',
    summary: `${payload.className}.${payload.attributeName}`,
    defaultDrawerTab: 'detail',
    payload: {
      className: payload.className,
      attributeName: payload.attributeName,
      sourceFields: [{
        tableName: payload.sourceTable || '',
        fieldName: payload.sourceField || '',
        key: payload.sourceFieldKey || '',
      }],
    },
    className: payload.className,
    attributeName: payload.attributeName,
    attributeAlias: payload.attributeAlias || '',
    sourceFields: [{
      tableName: payload.sourceTable || '',
      fieldName: payload.sourceField || '',
      key: payload.sourceFieldKey || '',
    }],
  }
  selectedAttributeKey.value = attributeResource.key
  emit('select-attribute', attributeResource)
  emit('open-detail', attributeResource)
  emit('structure-focus', {
    class_name: payload.className,
    className: payload.className,
    attributeName: payload.attributeName,
  })
}

async function fetchSchemaChangeAlerts() {
  schemaChangeCount.value = 0
  schemaChangeAffectedClasses.value = []
}

function pushUndoState() {
  undoStack.value = []
  redoStack.value = []
}

async function handleOptimizeLayout() {
  pushUndoState()
  graphViewRef.value?.relayout?.()
}

function handleRelationViewControlChange() {
  loadSavedRelationLayout()
}

// 「关系邻域范围」下拉与它的 change 处理已删（2026-10-13，用户："全图/1/2/3跳干掉，没有什么意义"）。

function handleRelationCanvasEmptyClick() {
  clearGraphSelection()
  emit('select-node', null)
}

function handleRelationGraphKeydown(event) {
  if (event.key !== 'Escape') return
  if (activeGraphView.value !== 'relation') return
  clearGraphSelection()
}

async function handleRelationRelayout() {
  await graphViewRef.value?.relayout?.({ force: true })
  message.success(i18nT('已重新计算关系视图布局'))
}

function loadSavedRelationLayout() {
  // 关系视图的节点坐标不再持久化到浏览器，页面加载时始终由算法确定性计算，
  // 这里只恢复「分域边框块开关」这个简单 UI 偏好（与坐标布局无关）。
  if (typeof window === 'undefined' || !relationDomainFramesStorageKey.value) {
    savedDomainFrames.value = true
    return
  }
  try {
    const framesRaw = window.localStorage.getItem(relationDomainFramesStorageKey.value)
    if (framesRaw === '0' || framesRaw === 'false') {
      savedDomainFrames.value = false
    } else if (framesRaw === '1' || framesRaw === 'true' || framesRaw === null) {
      savedDomainFrames.value = true
    }
  } catch (error) {
    console.warn(i18nT('读取分域边框块显示状态失败'), error)
  }
}

function handleRelationDomainFramesChange(enabled = true) {
  savedDomainFrames.value = Boolean(enabled)
  if (typeof window === 'undefined' || !relationDomainFramesStorageKey.value) return
  try {
    window.localStorage.setItem(relationDomainFramesStorageKey.value, enabled ? '1' : '0')
  } catch (error) {
    console.warn(i18nT('保存分域边框块显示状态失败'), error)
  }
}

function setRelationEditTool(tool) {
  relationEditTool.value = tool
  if (tool !== 'addLink') relationLinkSourceId.value = ''
}

// 用户 2026-09-29：自动保存开关（默认开）。关掉后拖动只更新缓冲，不写服务器；手动保存始终可用。
const autoSaveLayout = ref(true)

/**
 * 用户 2026-09-29：读回**服务端**保存的布局，用于"尊重用户手动布局"：
 *   · 老模型（没有新增对象）刷新 → 直接用已保存坐标，**不再重算**；
 *   · 有新增对象 → 已保存的节点保持原位，只给新节点算位置（子组件里按 id 回退到算法初始位置）。
 * 读不到（没保存过）时保持为空对象，行为与以前一致（走算法布局）。
 */
const savedGraphLayout = ref(null)
/** 服务端布局是否已读回：读回前不自动保存，避免首屏自动布局把用户坐标覆盖掉 */
const savedGraphLayoutLoaded = ref(false)
const savedGraphPositions = computed(() => {
  const nodes = savedGraphLayout.value?.nodes
  return nodes && typeof nodes === 'object' ? nodes : {}
})
async function loadSavedGraphLayout() {
  if (!currentProjectId.value || !currentOntologyId.value) {
    // 上下文未就绪时不能置 ready：否则关系图会先用空布局挂载并自动布局/自动保存，
    // 等服务端坐标回来时已经被覆盖（真机 2026-11-04：保存后刷新仍是自动布局）。
    savedGraphLayoutLoaded.value = false
    return
  }
  // 切项目/本体时先隐藏旧图，等新布局读回后再挂载，避免旧坐标/自动布局闪一下
  savedGraphLayoutLoaded.value = false
  try {
    const res = await api.ontology.getLayout(currentProjectId.value, currentOntologyId.value)
    const payload = res?.data ?? res ?? null
    savedGraphLayout.value = payload && typeof payload === 'object' ? payload : null
  } catch (error) {
    savedGraphLayout.value = null
  } finally {
    savedGraphLayoutLoaded.value = true
  }
}
watch([currentProjectId, currentOntologyId], () => { void loadSavedGraphLayout() }, { flush: 'post' })
onMounted(() => { void loadSavedGraphLayout() })

async function handleLayoutChanged(data) {
  layoutSaveBuffer.value = data
  clearTimeout(layoutSaveTimer)
  layoutSaveTimer = window.setTimeout(async () => {
    const payload = layoutSaveBuffer.value
    if (!autoSaveLayout.value) return
    // 布局读回前不写：首屏算法布局产生的 layout-change 会在这里抢先落库，
    // 等 GET /layout 回来时服务端保存的用户坐标已经被自动布局覆盖（真机 2026-11-04）。
    if (!savedGraphLayoutLoaded.value) return
    if (!payload || !currentOntologyId.value || !currentProjectId.value) return
    try {
      await api.ontology.saveLayout(currentProjectId.value, currentOntologyId.value, payload)
    } catch (error) {
      console.error(i18nT('保存画布布局失败'), error)
    }
  }, 800)
}

/** 用户 2026-09-29：手动保存布局到**服务器**（不落浏览器），并即时反馈。 */
async function handleManualLayoutSave(payload = null) {
  const data = payload || layoutSaveBuffer.value
  if (!data || !currentOntologyId.value || !currentProjectId.value) {
    message.warning(i18nT('当前没有可保存的布局'))
    return
  }
  try {
    await api.ontology.saveLayout(currentProjectId.value, currentOntologyId.value, data)
    message.success(i18nT('布局已保存到服务器'))
  } catch (error) {
    console.error(i18nT('保存画布布局失败'), error)
    message.error(i18nT('布局保存失败'))
  }
}

function triggerAIModeling() {
  // 一键建模收敛到 AI 对话框预填充：不再打开旧的数据源/表选择弹框，
  // 统一由 Harness 按项目依据生成/更新本体模型。
  emit('modeling-action', 'one-click')
}

// 表间关系识别已收敛到 Harness：打开 AI 工作台，由 Agent 用确定性关系线索扫描 + 受控样本核验识别
async function handleRecognizeRelationships() {
  if (!currentProjectId.value) {
    message.error(i18nT('请先选择项目'))
    return
  }
  await aiRuntimeStore.triggerExecution({
    module: 'data_access',
    action: 'ai_recognize_schema',
    actionLabel: i18nT('识别表间关系'),
    projectId: currentProjectId.value,
    instruction: i18nT('请识别项目内各数据源表之间的业务关系：先跑一次「表间关系线索扫描」（profile_relationship_candidates）取得确定性值重叠线索池（工具只回摘要 + Top-K，需要更多线索时带 profile_run_id 分页读取），再结合 Schema 与字段语义判断关系方向与谓词，采纳的端点经 verify_relationship_candidates 核验后写入来源关系。'),
    params: {
      action_label: i18nT('识别表间关系'),
      requested_capability: 'profile_relationship_candidates',
      project_id: Number(currentProjectId.value),
    },
    executionContext: {
      source: 'project_workbench.recognize_relationships',
      module: 'data_access',
      action: 'ai_recognize_schema',
      requested_capability: 'profile_relationship_candidates',
      project_id: Number(currentProjectId.value),
    },
    autoOpen: true,
  })
}

function handleAIRecognizeEntities() {
  modelingLaunchMode.value = 'draft_ontology_objects'
  openModelingModal()
}

async function handleStartModelingFromModal(payload) {
  closeModelingModal()
  if (!currentProjectId.value) {
    message.error(i18nT('请先选择项目'))
    return
  }
  const { dataSource } = payload
  let dsIds = []
  const tableNames = []
  const selectedDatasources = []
  if (dataSource.type === 'existing') {
    dsIds = dataSource.existingIds?.length ? dataSource.existingIds : (dataSource.existingId ? [dataSource.existingId] : [])
    if (dataSource.selectedTables?.length) {
      for (const sel of dataSource.selectedTables) {
        const names = (sel.tables || []).map(t => typeof t === 'string' ? t : t.table_name || t.name || '').filter(Boolean)
        tableNames.push(...names)
        selectedDatasources.push({
          datasource_id: Number(sel.datasource_id),
          datasource_name: sel.datasource_name || i18nT('数据源 {0}', [sel.datasource_id]),
          datasource_type: sel.datasource_type || '',
          table_names: names,
        })
      }
    }
  }
  if (!dsIds.length) {
    message.warning(i18nT('请选择至少一个数据源'))
    return
  }

  const shouldOnlyDraftObjects = modelingLaunchMode.value === 'draft_ontology_objects'
  const executionAction = shouldOnlyDraftObjects ? 'draft_ontology_objects' : 'model_ontology'
  await aiRuntimeStore.triggerExecution({
    module: 'ontology_modeling',
    action: executionAction,
    params: {
      action_label: shouldOnlyDraftObjects ? i18nT('AI识别本体结构') : ontologyWorkbenchActionLabel('model_ontology'),
      requested_capability: shouldOnlyDraftObjects ? 'recognize_ontology_structure' : 'one_click_modeling',
      datasource_ids: dsIds,
      table_names: tableNames.length > 0 ? tableNames : undefined,
      selected_datasources: selectedDatasources,
    },
    executionContext: {
      source: shouldOnlyDraftObjects ? 'project_workbench.recognize_ontology_modal' : 'project_workbench.model_ontology_modal',
      module: 'ontology_modeling',
      action: executionAction,
      requested_capability: shouldOnlyDraftObjects ? 'recognize_ontology_structure' : 'one_click_modeling',
      project_id: Number(currentProjectId.value),
      selected_datasources: selectedDatasources,
      selected_table_names: tableNames,
    },
    projectId: currentProjectId.value,
    autoOpen: true,
  })
}

async function triggerFocusedModeling(action, extra = {}) {
  if (!currentOntologyId.value || !currentProjectId.value) {
    message.error(i18nT('缺少本体模型'))
    return
  }
  pushUndoState()
  await aiRuntimeStore.triggerExecution({
    module: 'ontology_modeling',
    action,
    params: {
      action_label: ontologyWorkbenchActionLabel(action),
      ontology_version_id: Number(currentOntologyId.value),
      ...extra.params,
    },
    executionContext: {
      source: `project_workbench.${action}`,
      module: 'ontology_modeling',
      action,
      project_id: Number(currentProjectId.value),
      ontology_version_id: Number(currentOntologyId.value),
      ...extra.executionContext,
    },
    projectId: currentProjectId.value,
    autoOpen: true,
  })
}

async function handleDomainModeling() {
  await triggerFocusedModeling('domain_modeling', {
    params: { modeling_focus: 'domain_modeling' },
    executionContext: { modeling_focus: 'domain_modeling' },
  })
}

async function handleRelationshipModeling() {
  const sourceScope = buildCurrentOntologySourceScope()
  await triggerFocusedModeling('relationship_modeling', {
    params: {
      modeling_focus: 'relationship_modeling',
      table_names: sourceScope.tableNames,
      selected_datasources: sourceScope.selectedDatasources,
    },
    executionContext: {
      modeling_focus: 'relationship_modeling',
      selected_datasources: sourceScope.selectedDatasources,
      selected_table_names: sourceScope.tableNames,
    },
  })
}

/** 用户 2026-09-30：可回答率 → 知识资产视图的「业务问题」TAB（老 questions 页面已废弃）。 */
function openBusinessQuestions() {
  // 先设目标 TAB，再切视图：工作区是 -else-if 懒挂载，挂载时就能读到这个值。
  knowledgeInitialView.value = 'questions'
  emit('update:graph-view', 'knowledge')
  // 关键：知识资产画布只在**左侧 rail TAB = knowledge** 时可见，所以还要请工作台一起切 rail TAB。
  emit('open-business-questions')
}

async function handleValidateQuestions() {
  emit('show-issues')
  await triggerFocusedModeling('validate_business_questions', {
    params: { relevance_only: true, limit: 30 },
    executionContext: { view: 'validation', relevance_only: true, limit: 30 },
  })
}

async function openVersionHistory() {
  if (!currentOntologyId.value) {
    message.warning(i18nT('请先加载本体模型'))
    return
  }
  await fetchVersionHistory()
  emit('open-detail', {
    type: 'versions',
    title: i18nT('版本历史'),
    kind: '本体版本',
    summary: i18nT('共 {0} 条版本记录', [versionHistory.value.length]),
    defaultDrawerTab: 'detail',
    payload: { versions: versionHistory.value },
  })
}

// 发布入口统一交给工作台的「发布本体版本」弹框：一次确认就完成
// 「创建待提交版本 → 确认 → 发布」，不再要求用户回到待提交版本列表点第二次。
async function handlePublishVersion() {
  if (!currentOntologyId.value) {
    message.warning(i18nT('请先加载本体模型'))
    return
  }
  emit('request-publish-version')
}

async function handleImportToLibrary() {
  if (!currentOntologyId.value || !currentProjectId.value) {
    message.warning(i18nT('请先加载本体模型'))
    return
  }
  emit('open-detail', {
    type: 'model-library-import',
    title: i18nT('纳入模型库'),
    kind: '模型库',
    summary: i18nT('在底部抽屉中检查对象、关系和域范围后执行纳入模型库。'),
    defaultDrawerTab: 'detail',
    payload: {
      ontology_id: currentOntologyId.value,
      class_count: ontologyData.value.classes.length,
      relationship_count: ontologyData.value.relationships.length,
    },
  })
  message.info(i18nT('模型库纳入入口已移到工作台详情区'))
}

function handleShowChanges() {
  emit('open-detail', {
    type: 'schema-changes',
    title: i18nT('结构变更'),
    kind: '数据源结构',
    summary: i18nT('{0} 个结构变更影响当前本体', [schemaChangeCount.value]),
    defaultDrawerTab: 'issues',
    payload: { affected_classes: schemaChangeAffectedClasses.value },
  })
}

function handleAnalyzeRelation(payload = {}) {
  closeRelationModal()
  emit('open-relation-ai', payload)
}

function handleNodeClick(node) {
  objectMenu.value = null
  if (selectedNode.value && node && ontologyClassMatches(selectedNode.value, node) && !selectedRelation.value) {
    clearGraphSelection()
    emit('select-node', null)
    return
  }
  selectedNode.value = node
  selectedRelation.value = null
  selectedAttributeKey.value = ''
  emit('select-node', null)
}

function openRelationObjectDetail(node) {
  if (!node) return
  objectMenu.value = null
  selectedNode.value = node
  selectedRelation.value = null
  selectedAttributeKey.value = ''
  emit('open-detail', {
    type: 'ontology-object',
    key: node?.class_name,
    title: node?.class_alias || node?.class_name || i18nT('本体对象'),
    kind: '本体对象',
    summary: i18nT('{0} 个属性', [node?.attributes?.length || 0]),
    defaultDrawerTab: 'detail',
    payload: node,
  })
}

async function openRelationObjectMenu({ target, clientX, clientY }) {
  if (!target?.class_name) return
  objectMenu.value = { target, x: 0, y: 0, positioned: false }
  const menu = objectMenu.value
  await nextTick()
  if (objectMenu.value !== menu || !objectMenuRef.value) return
  const { width, height } = objectMenuRef.value.getBoundingClientRect()
  const { clientWidth, clientHeight } = document.documentElement
  const place = (cursor, size, limit) => {
    const preferred = cursor + 6 + size <= limit - 6 ? cursor + 6 : cursor - 6 - size
    return Math.max(6, Math.min(preferred, limit - size - 6))
  }
  Object.assign(menu, { x: place(clientX, width, clientWidth), y: place(clientY, height, clientHeight), positioned: true })
}

function runRelationObjectAction(action) {
  const target = objectMenu.value?.target
  objectMenu.value = null
  if (target) action(target)
}

function handleRelationClick(relation) {
  objectMenu.value = null
  if (selectedRelation.value && relationIdentity(selectedRelation.value) === relationIdentity(relation)) {
    clearGraphSelection()
    emit('select-relation', null)
    return
  }
  selectedRelation.value = relation
  selectedNode.value = null
  selectedAttributeKey.value = ''
  const relationResource = {
    type: 'ontology-relation',
    key: relationIdentity(relation) || relation?.id || `${relation?.from_class}-${relation?.to_class}`,
    title: relation?.edge_alias || relation?.edge_name || i18nT('本体关系'),
    kind: '本体关系',
    summary: `${relation?.from_class || ''} -> ${relation?.to_class || ''} · ${relationLifecycleLabel(relation)}`,
    defaultDrawerTab: 'detail',
    payload: relation,
  }
  emit('select-relation', relationResource)
  emit('open-detail', relationResource)
}

function handleAttributeClick(payload) {
  const nextKey = `${payload?.className || ''}.${payload?.attributeName || ''}`
  if (selectedAttributeKey.value === nextKey) {
    clearGraphSelection()
    emit('select-attribute', null)
    return
  }
  selectedRelation.value = null
  selectedAttributeKey.value = nextKey
  const attributeResource = {
    type: 'ontology-attribute',
    key: `${payload?.className || ''}.${payload?.attributeName || ''}`,
    title: payload?.attributeAlias || payload?.payload?.alias || payload?.payload?.name_zh || payload?.attributeName || i18nT('本体属性'),
    kind: '本体属性',
    summary: `${payload?.className || ''}.${payload?.attributeName || ''}`,
    defaultDrawerTab: 'detail',
    payload: {
      ...(payload?.payload || {}),
      className: payload?.className || '',
      attributeName: payload?.attributeName || '',
      sourceFields: payload?.sourceFields || [],
    },
    className: payload?.className || '',
    attributeName: payload?.attributeName || '',
    attributeAlias: payload?.attributeAlias || '',
    sourceFields: payload?.sourceFields || [],
  }
  emit('select-attribute', attributeResource)
  emit('open-detail', attributeResource)
}

function handleStructureEditor(payload = {}) {
  if (payload.type === 'ontology-object' && payload.action === 'edit') {
    openEditObject(payload.payload)
    return
  }
  if (payload.type === 'ontology-object' && payload.action === 'delete') {
    deleteObjectFromTree(payload.payload)
    return
  }
  if (payload.type === 'ontology-field-operation' && payload.action === 'delete') {
    const data = payload.payload || {}
    Modal.confirm({
      title: i18nT('确认删除字段'),
      content: i18nT('确定删除字段「{0}」吗？字段映射与下游规则需要同步复核。', [data.attributeAlias || data.attributeName || payload.title || i18nT('本体字段')]),
      okText: i18nT('删除'),
      okType: 'danger',
      cancelText: i18nT('取消'),
      async onOk() {
        await deleteAttribute(data.className || '', data.attributeName || '')
      },
    })
    return
  }
  if (payload.type === 'ontology-field-operation' && payload.action === 'add-attribute') {
    const className = String(payload.payload?.className || '').trim()
    if (!className) {
      message.warning(i18nT('缺少本体对象，无法新增属性'))
      return
    }
    emit('create-attribute', { className })
    return
  }
  if (payload.type === 'ontology-field-operation' && payload.action === 'edit') {
    const className = String(payload.payload?.className || '').trim()
    const attribute = normalizeAttributeForModal(payload.payload?.attribute || {})
    if (!className || !attribute.name) {
      message.warning(i18nT('缺少本体对象或属性信息，无法编辑属性'))
      return
    }
    emit('edit-attribute', {
      className,
      attribute: { ...attribute, attributeName: attribute.name },
    })
    return
  }
  emit('open-editor', payload)
}

function clearGraphSelection() {
  objectMenu.value = null
  selectedNode.value = null
  selectedRelation.value = null
  selectedAttributeKey.value = ''
  emit('clear-selection')
}

function handleAddNodeWithPos(pos) {
  pendingNodePos.value = pos
  openCreateObjectModal()
}

function openCreateObject(prefill = {}) {
  pendingNodePos.value = null
  openCreateObjectModal()
  if (prefill?.domain || prefill?.domain_id) {
    objectForm.domain = prefill.domain || prefill.domain_id || ''
  }
}

function resolveAttributeNodeData(attributeOrNode = {}) {
  if (typeof attributeOrNode === 'string') return { className: attributeOrNode }
  return attributeOrNode?.dataRef || attributeOrNode || {}
}

function resolveAttributeClassName(attributeOrNode = {}) {
  const data = resolveAttributeNodeData(attributeOrNode)
  const payload = data.payload || data
  return String(
    data.className
    || data.class_name
    || payload.className
    || payload.class_name
    || payload.entity_key
    || '',
  ).trim()
}

function normalizeAttributeForModal(attributeOrNode = {}) {
  const data = resolveAttributeNodeData(attributeOrNode)
  const payload = data.payload && typeof data.payload === 'object' ? data.payload : data
  const sourceRefs = payload.source_field_refs || payload.sourceFieldRefs || {}
  const firstText = (...values) => values.find(value => String(value ?? '').trim()) || ''
  return {
    ...payload,
    name: firstText(
      payload.name,
      payload.attr_key,
      payload.name_en,
      payload.attribute_name,
      data.attributeName,
    ),
    alias: firstText(
      payload.alias,
      payload.name_zh,
      payload.display_name,
      data.attributeAlias,
      data.title,
    ),
    type: firstText(payload.type, payload.data_type, payload.value_type) || 'string',
    is_pk: payload.is_pk ?? payload.is_primary_key ?? payload.primary_key ?? false,
    is_nullable: payload.is_nullable
      ?? payload.nullable
      ?? (payload.required == null ? true : !payload.required),
    description: firstText(payload.description),
    source_table: firstText(
      payload.source_table,
      payload.sourceTable,
      sourceRefs.table_name,
      sourceRefs.tableName,
    ),
    source_field: firstText(
      payload.source_field,
      payload.sourceField,
      sourceRefs.field_name,
      sourceRefs.fieldName,
    ),
  }
}

function openCreateAttribute(attributeOrNode = {}) {
  const className = resolveAttributeClassName(attributeOrNode)
  if (!className) {
    message.warning(i18nT('缺少本体对象，无法新增属性'))
    return
  }
  // 收敛到工作台的完整属性编辑弹框（基本信息 + 字段映射一起提交）
  emit('create-attribute', { className })
}

function openEditAttribute(attributeOrNode = {}) {
  const className = resolveAttributeClassName(attributeOrNode)
  const attribute = normalizeAttributeForModal(attributeOrNode)
  if (!className || !attribute.name) {
    message.warning(i18nT('缺少本体对象或属性信息，无法编辑属性'))
    return
  }
  // 带上 attributeName：与工作台其它入口同一口径（稳定键优先，见 openWorkbenchAttributeEditor）
  emit('edit-attribute', {
    className,
    attribute: { ...attribute, attributeName: attribute.name },
  })
}

function handleDeleteAttribute(attributeOrNode = {}) {
  const className = resolveAttributeClassName(attributeOrNode)
  const attribute = normalizeAttributeForModal(attributeOrNode)
  if (!className || !attribute.name) {
    message.warning(i18nT('缺少本体对象或属性信息，无法删除属性'))
    return
  }
  Modal.confirm({
    title: i18nT('确认删除属性'),
    content: i18nT('确定删除属性「{0}」吗？删除后相关映射与规则需要重新复核。', [attribute.alias || attribute.name]),
    okText: i18nT('删除'),
    okType: 'danger',
    cancelText: i18nT('取消'),
    async onOk() {
      const success = await deleteAttribute(className, attribute.name)
      if (success && selectedAttributeKey.value === `${className}.${attribute.name}`) {
        clearGraphSelection()
      }
    },
  })
}

function openCreateDomain(parentDomainId = undefined) {
  openCreateDomainModal(parentDomainId)
}

function openEditObject(cls) {
  if (!cls?.class_name) return
  emit('request-source-schema')
  openEditObjectModal(cls)
}

async function deleteObjectFromTree(cls) {
  if (!cls?.class_name) return
  await handleDeleteClass(cls)
}

function openCreateRelation(prefill = {}) {
  openCreateRelationModal(prefill)
}

function openEditRelation(rel) {
  if (!rel) return
  openEditRelationModal(rel)
}

async function deleteRelationFromTree(rel) {
  if (!rel) return
  await handleDeleteRelation(rel)
}

function handleCloseObjectModal() {
  closeObjectModal()
  graphViewRef.value?.clearPendingNode?.()
}

// ── 对象弹框的左栏「对象清单」（用户 2026-10-14：「要在编辑对象弹框可以切换对象」）──────────
// 与「编辑关系」弹框的切换栏同一套：本体模型宿主给清单，弹框只负责显示与 emit。
const objectNavRows = computed(() => (ontologyData.value.classes || []).map(cls => {
  const className = String(cls.class_name || '').trim()
  const lockItem = { ...cls, class_name: className }
  return {
    key: className,
    label: String(cls.class_alias || cls.name_zh || className).trim() || className,
    subtitle: className,
    // 锁定徽标：与资源树 / 关系图谱同一份判定（`workbenchOntologyLocks.js`）
    locked: Boolean(resolveOntologyItemLock('entity', lockItem, props.ontologyLocks || [])),
  }
}).filter(row => row.key))

const objectNavActiveKey = computed(() => String(editingObject.value?.class_name || objectForm.class_name || '').trim())

/** 打开/装载后记基线：用来判断"切换对象时有没有未保存改动"（与属性/关系弹框同一套口径）。 */
const objectEditBaseline = ref('')
function handleObjectEditReady() {
  nextTick(() => { objectEditBaseline.value = objectEditSnapshot() })
}
function objectEditSnapshot() {
  return JSON.stringify({
    class_name: objectForm.class_name,
    class_alias: objectForm.class_alias,
    entity_type: objectForm.entity_type || 'business_entity',
    domain: objectForm.domain,
    description: objectForm.description,
    identity_rule: objectForm.identity_rule || null,
  })
}
const objectEditDirty = computed(() => Boolean(objectEditBaseline.value)
  && objectEditSnapshot() !== objectEditBaseline.value)

/** 切走之前：脏了先问一句（不静默丢改动）——与属性弹框的 `ensureAttributeSwitchAway` 同口径。 */
function ensureObjectSwitchAway() {
  if (!objectEditDirty.value) return Promise.resolve(true)
  return new Promise(resolve => {
    Modal.confirm({
      title: t('这个对象的改动还没保存'),
      content: t('切走会丢掉它们，继续切吗？'),
      okText: t('丢掉并切走'),
      okType: 'danger',
      cancelText: t('留在这里继续编辑'),
      onOk: () => resolve(true),
      onCancel: () => resolve(false),
    })
  })
}

function handleObjectNavSelect(payload = {}) {
  const key = String(payload.key || '').trim()
  if (!key || key === objectNavActiveKey.value) return
  const cls = (ontologyData.value.classes || []).find(item => String(item.class_name || '') === key)
  if (!cls) {
    message.warning(t('找不到这个对象，可能已被删除或重命名'))
    return
  }
  void (async () => {
    if (!(await ensureObjectSwitchAway())) return
    openEditObjectModal(cls)
  })()
}

function handleObjectNavCreate() {
  void (async () => {
    if (!(await ensureObjectSwitchAway())) return
    openCreateObjectModal()
  })()
}

/** 正在编辑的这个对象有几个属性（决定「逐个编辑属性（N）」入口是否出现、显示几）。 */
const editingObjectAttributeCount = computed(() => {
  const className = String(editingObject.value?.class_name || objectForm.class_name || '').trim()
  if (!className) return 0
  const cls = (ontologyData.value.classes || []).find(item => String(item.class_name || '') === className)
  return (cls?.attributes || []).length
})

/** 正在编辑的这个对象当前那条「主键属性」（身份与来源的编辑入口，用户 2026-10-13 A 案第 3 步）。 */
const editingObjectIdentityAttribute = computed(() => {
  const className = String(editingObject.value?.class_name || objectForm.class_name || '').trim()
  if (!className) return null
  const cls = (ontologyData.value.classes || []).find(item => String(item.class_name || '') === className)
  const attributes = (cls?.attributes || [])
  const keyFields = Array.isArray(cls?.identity_rule?.source_key_fields) ? cls.identity_rule.source_key_fields : []
  return attributes.find(item => item?.is_primary_key || item?.primary_key || item?.is_pk)
    // 兜底：主键属性与身份字段是同一个源字段（结构化图谱里 `id` 属性带 source_field）
    || attributes.find(item => item?.source_field && keyFields.includes(item.source_field))
    || null
})

/**
 * 本体模型页的「编辑对象」用**只读摘要**显示身份与来源（身份归主键属性）。
 *
 * 只在"已有主键属性"时用摘要：没有主键属性的对象在这里切走摘要会**没有出路**
 * （属性弹框的新增态不显示身份页）⇒ 维持完整面板，用户仍能在这个弹框里把身份配好。
 * 对象还没有属性/正在创建（`editingObject` 为空）时同理——这就是 A 案的硬约束。
 */
// 对象来源与身份属于对象本身；编辑对象时直接可配置，避免绕到系统属性后误建手工映射。
const objectModalIdentityMode = computed(() => 'full')

/**
 * 对象弹框里的「逐个编辑属性（N）」（用户 2026-10-13）：**串起来、不合并** ——
 * 关掉对象弹框 → 走本页同一条属性编辑出口（`edit-attribute` / `create-attribute` 由工作台处理），
 * 打开那个左侧可切换对象/属性的属性弹框。没有属性就直接进"新增属性"。
 */
function handleObjectModalEditAttributes() {
  const className = String(editingObject.value?.class_name || objectForm.class_name || '').trim()
  if (!className) return
  const cls = (ontologyData.value.classes || []).find(item => String(item.class_name || '') === className)
  const attributes = (cls?.attributes || []).filter(item => String(item?.name || item?.attr_key || item?.name_en || '').trim())
  handleCloseObjectModal()
  if (!attributes.length) {
    emit('create-attribute', { className })
    return
  }
  const first = normalizeAttributeForModal(attributes[0])
  emit('edit-attribute', { className, attribute: { ...first, attributeName: first.name } })
}

/**
 * 只读摘要里的「去主键属性里编辑」（用户 2026-10-13 A 案第 3 步）：**串起来、不合并**——
 * 关掉对象弹框 → 走本页同一条属性编辑出口（`edit-attribute` 由工作台处理）→
 * 属性弹框因为这条属性是身份字段而自带「对象身份」页，身份就在那里改。
 */
function handleObjectModalEditIdentity() {
  const className = String(editingObject.value?.class_name || objectForm.class_name || '').trim()
  const identityAttribute = editingObjectIdentityAttribute.value
  if (!className || !identityAttribute) {
    // 没有主键属性时宿主不会给摘要模式（见 `objectModalIdentityMode`），这里只是防御
    handleObjectModalEditAttributes()
    return
  }
  const attribute = normalizeAttributeForModal(identityAttribute)
  handleCloseObjectModal()
  // 带 `requestedTab: 'identity'`：让属性弹框直接落在「对象身份」页（用户点的就是这个意图）
  emit('edit-attribute', { className, attribute: { ...attribute, attributeName: attribute.name }, requestedTab: 'identity' })
}

async function handleSaveObject() {
  pushUndoState()
  const objectPayload = {
    class_name: objectForm.class_name,
    class_alias: objectForm.class_alias,
    entity_type: objectForm.entity_type || 'business_entity',
    description: objectForm.description || '',
    domain: objectForm.domain || null,
    semanticLayer: objectForm.semanticLayer || 'DWD',
    source_table: objectForm.source_table || null,
    source_fields: Array.isArray(objectForm.source_fields) ? objectForm.source_fields : [],
    source_refs: Array.isArray(objectForm.source_refs) ? objectForm.source_refs : [],
    identity_rule: objectForm.identity_rule && typeof objectForm.identity_rule === 'object'
      ? objectForm.identity_rule
      : null,
  }
  if (editingObject.value) {
    const success = await updateClass(editingObject.value.class_name, objectPayload)
    if (success) {
      handleCloseObjectModal()
      emit('ontology-structure-updated')
    }
    return
  }
  const newClassName = objectForm.class_name
  const pos = pendingNodePos.value ? { ...pendingNodePos.value } : null
  if (pos) objectForm.initial_position = pos
  const success = await createClass(objectPayload)
  if (success) {
    handleCloseObjectModal()
    pendingNodePos.value = null
    emit('ontology-structure-updated')
    if (pos && newClassName) {
      await nextTick()
      graphViewRef.value?.relayout?.()
    }
  }
}

async function handleValidateObjectIdentity(payload = {}) {
  const className = String(objectForm.class_name || editingObject.value?.class_name || '').trim()
  if (!currentProjectId.value || !currentOntologyId.value || !className) {
    message.warning(i18nT('请先填写对象名称后再验证身份规则'))
    return
  }
  try {
    const result = await api.ontology.validateClassIdentityRule(
      currentProjectId.value,
      currentOntologyId.value,
      className,
      payload,
    )
    const body = result?.data || result || {}
    objectForm.identity_validation = body
    if (body.identity_rule && typeof body.identity_rule === 'object') {
      objectForm.identity_rule = body.identity_rule
    }
    if (body.passed) {
      message.success(i18nT('身份规则样本校验通过'))
    } else {
      // 问题全文常驻在面板右侧说明列（用户 2026-10-14：长提示别塞 toast），这里只指路
      message.warning(i18nT('身份规则样本校验未通过：看右侧说明'))
    }
  } catch (error) {
    objectForm.identity_validation = {
      status: 'unavailable',
      issues: [{ message: error?.response?.data?.detail || error?.message || i18nT('身份规则校验失败') }],
    }
    message.error(objectForm.identity_validation.issues[0].message)
  }
}

// 属性编辑/新增的本地弹框与保存链路已删除（2026-10-11 收敛）：
// 画布只 emit('edit-attribute' | 'create-attribute')，由工作台的唯一入口
// `ProjectWorkbench.openWorkbenchAttributeEditor` 打开完整弹框（基本信息 + 字段映射 + 约束规格），
// 保存后的「映射规则失效 → 让 AI 重生成」也由工作台 `offerAttributeRuleRegeneration` 统一负责。

function handleAddLinkFromCanvas(link) {
  if (link?.from && link?.to) {
    openCreateRelationModal({ from_class: link.from, to_class: link.to })
    relationLinkSourceId.value = ''
    setRelationEditTool('select')
    return
  }
  const id = link?.id || link?.node?.class_name || link?.node?.id || ''
  if (!id) return
  if (!relationLinkSourceId.value) {
    relationLinkSourceId.value = id
    return
  }
  if (relationLinkSourceId.value === id) {
    relationLinkSourceId.value = ''
    return
  }
  openCreateRelationModal({ from_class: relationLinkSourceId.value, to_class: id })
  relationLinkSourceId.value = ''
  setRelationEditTool('select')
}

function buildRelationSavePayload() {
  const payload = {
    from_class: relationForm.from_class,
    to_class: relationForm.to_class,
    edge_name: relationForm.edge_name,
    edge_alias: relationForm.edge_alias,
    description: relationForm.description || '',
    cardinality: relationForm.cardinality || '1:N',
    direction: relationForm.direction || 'forward',
    materialization_mode: relationForm.materialization_mode || 'source_backed',
    materialization_status: relationForm.materialization_status || (
      relationForm.materialization_mode === 'semantic_only' ? 'not_required' : 'pending'
    ),
    semantic_strength: relationForm.semantic_strength || 'medium',
    decision_reason: relationForm.decision_reason || '',
    evidence_refs: Array.isArray(relationForm.evidence_refs) ? relationForm.evidence_refs : [],
    ...relationshipDefinitionPayload(relationForm),
    source_field_refs: Array.isArray(relationForm.source_field_refs) ? relationForm.source_field_refs : [],
    source_fields: Array.isArray(relationForm.source_fields) ? relationForm.source_fields : [],
    source_table: relationForm.source_table || null,
    source_scope_hash: relationForm.source_scope_hash || null,
    schema_fingerprint: relationForm.schema_fingerprint || null,
  }
  if (isObjectRelationship(relationForm.relationship_definition)) {
    for (const key of ['materialization_mode', 'materialization_status', 'source_field_refs', 'source_fields', 'source_table', 'source_scope_hash', 'schema_fingerprint']) delete payload[key]
  }
  return payload
}

async function handleSaveRelation() {
  pushUndoState()
  const payload = buildRelationSavePayload()
  const savedRelationKey = editingRelation.value ? relationIdentity(editingRelation.value) : ''
  const success = editingRelation.value
    ? await updateRelation(savedRelationKey, payload)
    : await createRelation(payload)
  if (success) {
    closeRelationModal()
    const checkedKey = (success.data ?? success).relationship_key || savedRelationKey
    if (checkedKey) void followSavedRelationValidation(checkedKey)
    // updateRelation 已刷新模型；重新发出最新关系，替换宿主详情持有的旧 payload。
    if (savedRelationKey && (relationIdentity(selectedRelation.value || {}) === savedRelationKey || props.selectedOntologyRelationKey === savedRelationKey)) {
      const refreshed = (ontologyData.value.relationships || []).find(rel => relationIdentity(rel) === savedRelationKey)
      selectedRelation.value = null
      if (refreshed) handleRelationClick(refreshed)
      else { clearGraphSelection(); emit('select-relation', null) }
    }
    // 关系保存后立即通知上层刷新治理待办：物化状态/端点等事实已变化，
    // 已解决条目不能继续挂在待办中心等下次强制刷新
    emit('ontology-structure-updated')
  }
  // 返回值给"切换栏切走前先落库"用（`@ok="handleSaveRelation"` 忽略返回值，行为不变）
  return success
}

// ── 编辑关系弹框的左侧「关系」切换栏（用户 2026-10-14）────────────────────────
// 用户原话：「编辑关系弹框应该也支持切换关系、新增关系？」——与属性弹框（对象/属性切换栏）
// 同一套交互：一条关系改完点下一条，不用关弹框再回图谱里找。
// 弹框只显示 + emit（`RelationModal` 的 nav* props），数据与"切走前先落库"都在这里做。
const relationModalRef = ref(null)

/** 可切换的关系清单（key 与保存/删除用的是同一个稳定键 `relationIdentity`）。 */
const relationNavRows = computed(() => {
  const classes = ontologyData.value.classes || []
  const aliasOf = (name) => {
    const key = String(name || '').trim()
    if (!key) return ''
    const cls = classes.find(item => String(item.class_name || item.entity_key || '') === key)
    return String(cls?.class_alias || cls?.name_zh || key).trim()
  }
  return (ontologyData.value.relationships || [])
    .map(rel => ({
      key: relationIdentity(rel),
      label: String(
        rel.edge_alias || rel.relation_alias || rel.label || rel.edge_name || rel.name || '',
      ).trim() || relationIdentity(rel),
      // 右栏小字给基数（1:N 这类最一眼能分辨）：与弹框里「基数」同一个字段
      type: String(rel.cardinality || '').trim(),
      // 关系名会重复（项目 395 里 6 条都叫「属于」）⇒ 必须带上两端对象，否则栏里分不清谁是谁
      from: aliasOf(rel.from_class),
      to: aliasOf(rel.to_class),
      // 用户 2026-10-14：「在左侧列表显示一下哪些关系是纯语义的」——
      // 纯语义 = `materialization_mode === 'semantic_only'`（只写语义、不产生关系数据、不同步目标系统），
      // 与弹框顶部那条「关系数据来源」的分段控件同一字段。
      semanticOnly: String(rel.materialization_mode || 'source_backed').trim() === 'semantic_only',
    }))
    .filter(item => item.key)
})
const relationNavActiveKey = computed(() => (
  editingRelation.value ? relationIdentity(editingRelation.value) : ''
))

/**
 * 脏检查基线：**必须等弹框把装载后的自动预填做完**（`ready`）再记。
 * 在打开那一刻就记的话，`requestJoinDraft()` 写进 `relationship_rule.join_rows` 的推荐
 * 会被算成"用户改过" ⇒ 切到另一条关系时白存一次（与属性弹框 `handleAttributeEditReady` 同一口径）。
 */
const relationEditBaseline = ref('')
function relationSnapshot() {
  return JSON.stringify(relationForm)
}
const relationEditDirty = computed(() => Boolean(relationEditBaseline.value)
  && relationSnapshot() !== relationEditBaseline.value)
function handleRelationEditReady() {
  nextTick(() => { relationEditBaseline.value = relationSnapshot() })
  if (editingRelation.value && !props.relationMappingDefinitions.length
    && (!isObjectRelationship(relationForm.relationship_definition)
      ? relationForm.materialization_mode === 'source_backed'
      : relationForm.relationship_definition.realization === 'materialize')) {
    emit('request-relation-mappings')
  }
}

/**
 * 切走之前：把当前这条落库（用户点了别的行＝"这条改完了"）。
 * 新建态还没落库 ⇒ 先问一句；保存失败 / 用户取消 ⇒ **不切**（不静默丢改动）。
 * 与属性弹框（`ProjectWorkbench.ensureAttributeSwitchAway`）同一口径。
 */
async function ensureRelationSwitchAway() {
  if (!showRelationModal.value) return true
  if (!editingRelation.value) {
    return await new Promise(resolve => {
      Modal.confirm({
        title: i18nT('这条新关系还没保存'),
        content: i18nT('切走会丢掉它，继续切吗？'),
        okText: i18nT('丢掉并切走'),
        okType: 'danger',
        cancelText: i18nT('留在这里继续编辑'),
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      })
    })
  }
  if (!relationEditDirty.value) return true
  // 表单还不完整时保存按钮本来就是灰的 ⇒ 这里也别硬存，直接说清为什么留住
  if (relationModalRef.value?.canSave === false) {
    message.warning(i18nT('这条关系还没填完整（两端对象 / 英文名称 / 中文名称），先补全或取消再切'))
    return false
  }
  const saved = await handleSaveRelation()
  if (!saved) message.warning(i18nT('这条关系没保存成功，先留在这里'))
  return Boolean(saved)
}

function handleRelationNavSelect(payload = {}) {
  const key = String(payload?.key || '')
  if (!key || key === relationNavActiveKey.value) return
  void (async () => {
    if (!(await ensureRelationSwitchAway())) return
    const target = (ontologyData.value.relationships || []).find(rel => relationIdentity(rel) === key)
    if (!target) {
      message.warning(i18nT('这条关系已经不在模型里了'))
      return
    }
    openEditRelationModal(target)
  })()
}

function handleRelationNavCreate() {
  void (async () => {
    if (!(await ensureRelationSwitchAway())) return
    openCreateRelationModal({})
  })()
}

const savedRelationPolls = new Map()
async function followSavedRelationValidation(relationshipKey) {
  const projectId = currentProjectId.value
  const ontologyId = currentOntologyId.value
  if (!projectId || !ontologyId) return
  const token = Symbol(relationshipKey)
  savedRelationPolls.set(relationshipKey, token)
  const isCurrent = () => currentProjectId.value === projectId && currentOntologyId.value === ontologyId
    && savedRelationPolls.get(relationshipKey) === token
  try {
    const job = await pollRelationshipValidation({ api: api.ontology, projectId, ontologyId, relationshipKey, isCurrent })
    if (job && isCurrent()) handleRelationValidationSettled()
  } catch {
    // 保存已完成。再次打开关系会重新读取后台检查状态。
  } finally {
    if (savedRelationPolls.get(relationshipKey) === token) savedRelationPolls.delete(relationshipKey)
  }
}
function handleRelationValidationSettled() {
  emit('ontology-structure-updated')
  const projectId = currentProjectId.value
  const ontologyId = currentOntologyId.value
  if (projectId && ontologyId) void ontologyStore.fetchModel(String(projectId), String(ontologyId)).catch(() => null)
}

async function handleSaveDomain() {
  const payload = {
    name: domainForm.name,
    description: domainForm.description || '',
    color: domainForm.color || '#6366f1',
    parent_domain_id: domainForm.parent_domain_id || null,
  }
  const success = editingDomain.value
    ? await updateDomain(
        editingDomain.value.id
        || editingDomain.value.domain_id
        || editingDomain.value.domain_key,
        payload,
      )
    : await createDomain(payload)
  if (success) closeDomainModal()
}

async function handleAddDomain(domainName) {
  await createDomain({ name: domainName, color: '#6366f1', parent_domain_id: null })
}

async function handleDeleteClass(cls) {
  Modal.confirm({
    title: i18nT('确认删除'),
    content: i18nT('确定要删除对象「{0}」吗？删除后将同时移除其所有属性及关联关系。', [cls.class_alias || cls.class_name]),
    okText: i18nT('删除'),
    okType: 'danger',
    cancelText: i18nT('取消'),
    async onOk() {
      pushUndoState()
      const success = await deleteClass(cls.class_name)
      if (success) {
        graphDeleteHoverTarget.value = { type: null, target: null }
        clearGraphSelection()
      }
    },
  })
}

async function handleDeleteRelation(relation) {
  const relationKey = resolveRelationDeleteKey(relation)
  if (!relationKey) return
  const label = relation.edge_alias || relation.edge_name || `${relation.from_class} -> ${relation.to_class}`
  // 删除关系必须先讲清影响（真删 + 目标端 + 需重新发布/全量同步），文案与其它入口共用一份
  confirmOntologyDelete({
    kind: 'relationship',
    subject: i18nT('关系「{0}」', [label]),
    title: i18nT('删除关系「{0}」（真删）', [label]),
    onOk: async () => {
      pushUndoState()
      const success = await deleteRelation(relationKey)
      if (success) {
        graphDeleteHoverTarget.value = { type: null, target: null }
        clearGraphSelection()
      }
    },
  })
}

async function handleDeleteDomain(domainId) {
  const resolvedDomainId = typeof domainId === 'object'
    ? domainId?.id || domainId?.domainId || domainId?.domain_id || domainId?.domain_key
    : domainId
  const matchesDomainId = value => value != null
    && resolvedDomainId != null
    && String(value) === String(resolvedDomainId)
  const domain = ontologyData.value.domains?.find(d => (
    matchesDomainId(d.id)
    || matchesDomainId(d.domain_id)
    || matchesDomainId(d.domain_key)
  ))
  if (!domain) return
  const canonicalDomainId = domain.id || domain.domain_id || domain.domain_key
  const belongsToDomain = value => value != null
    && canonicalDomainId != null
    && String(value) === String(canonicalDomainId)
  const hasChildren = (ontologyData.value.domains || []).some(d => belongsToDomain(
    d.parent_domain_id || d.parentDomainId || d.parent_domain_key || null,
  ))
  const hasClasses = (ontologyData.value.classes || []).some(c => (
    belongsToDomain(c.domain)
    || belongsToDomain(c.domain_id)
    || belongsToDomain(c.domain_key)
  ))
  if (hasChildren || hasClasses) {
    message.warning(hasChildren ? i18nT('该业务域下还有子域，请先将子域移走后再删除') : i18nT('该业务域下还有对象，请先将对象移走后再删除'))
    return
  }
  Modal.confirm({
    title: i18nT('确认删除'),
    content: i18nT('确定要删除业务域「{0}」吗？', [domain.name]),
    okText: i18nT('删除'),
    okType: 'danger',
    cancelText: i18nT('取消'),
    async onOk() {
      await deleteDomain(canonicalDomainId)
    },
  })
}

function openEditDomainFromGraph(domainOrPayload) {
  const domainId = typeof domainOrPayload === 'string'
    ? domainOrPayload
    : domainOrPayload?.id || domainOrPayload?.domainId || domainOrPayload?.domain_id || domainOrPayload?.domain_key
  const matchesDomainId = value => value != null
    && domainId != null
    && String(value) === String(domainId)
  const domain = ontologyData.value.domains?.find(d => (
    matchesDomainId(d.id)
    || matchesDomainId(d.domain_id)
    || matchesDomainId(d.domain_key)
  ))
  if (domain) openEditDomainModal(domain)
}

function handleGraphDeleteHover(payload) {
  graphDeleteHoverTarget.value = payload || { type: null, target: null }
}

async function handleGraphDeleteClick(payload) {
  if (!payload?.type || !payload?.target || deleteConfirmOpening.value) return
  deleteConfirmOpening.value = true
  try {
    if (payload.type === 'node') await handleDeleteClass(payload.target)
    if (payload.type === 'link') await handleDeleteRelation(payload.target)
  } finally {
    window.setTimeout(() => {
      deleteConfirmOpening.value = false
    }, 250)
  }
}

function handleGraphUndo() {
  message.info(i18nT('整包 JSON 快照撤销已退役，请使用结构化编辑操作或 AI 调整模型'))
}

function handleGraphRedo() {
  message.info(i18nT('整包 JSON 快照重做已退役，请使用结构化编辑操作或 AI 调整模型'))
}

watch(currentProjectId, (projectId) => {
  if (!projectId) return
  void fetchSchemaChangeAlerts()
}, { immediate: true })

watch(() => props.graphView, (value) => {
  if (!value || value === activeGraphView.value) return
  activeGraphView.value = value
})

watch(() => props.relationDomainFilter, (value) => {
  relationDomainFilter.value = value || undefined
  handleRelationViewControlChange()
})

watch(relationLayoutStorageKey, () => {
  loadSavedRelationLayout()
}, { immediate: true })

onMounted(() => {
  loadSavedRelationLayout()
  window.addEventListener('keydown', handleRelationGraphKeydown)
})

onUnmounted(() => {
  savedRelationPolls.clear()
  clearTimeout(layoutSaveTimer)
  window.removeEventListener('keydown', handleRelationGraphKeydown)
})

defineExpose({
  openCreateAttribute,
  openCreateDomain,
  openCreateObject,
  openEditAttribute,
  openEditDomain: openEditDomainFromGraph,
  openEditObject,
  deleteAttribute: handleDeleteAttribute,
  deleteDomain: handleDeleteDomain,
  deleteObject: deleteObjectFromTree,
  openCreateRelation,
  openEditRelation,
  deleteRelation: deleteRelationFromTree,
  triggerAIModeling,
  handleAIRecognizeEntities,
  handleDomainModeling,
  handleRelationshipModeling,
  handleValidateQuestions,
  handlePublishVersion,
  handleImportToLibrary,
  /** 对象节点在视口中的 client 坐标（跨画布连线锚点用）。 */
  getNodeClientPosition: (className) => graphViewRef.value?.getNodeClientPosition?.(className) || null,
})
</script>

<template>
  <div class="workbench-ontology-graph">
    <div
      class="graph-stage"
      :class="{
        'graph-stage--toolbar': activeGraphView === 'relation',
        'graph-stage--relation': activeGraphView === 'relation',
        'graph-stage--process': activeGraphView === 'relation' && relationViewMode === 'process',
      }"
    >
      <div
        v-if="activeGraphView === 'relation'"
        class="ontology-canvas-command-layer"
        :class="{ 'ontology-canvas-command-layer--relation': activeGraphView === 'relation' }"
      >
        <OntologyModelingToolbar
          :model="ontologyStore.currentModel"
          :can-create-object="canCreateAnyDomainObject"
          :can-edit-structure="canEditOntologyStructure"
          :can-trigger-modeling="canTriggerModeling"
          :trigger-modeling-disabled-reason="getTriggerModelingDisabledReason()"
          :create-object-disabled-reason="getCreateObjectDisabledReason()"
          :edit-structure-disabled-reason="getStructureEditDisabledReason()"
          :lifecycle-label="governanceStateLabel"
          :lifecycle-hint="governanceLifecycleHint"
          :lifecycle-tone="governanceLifecycleTone"
          :can-publish="canPublishOntology"
          :publish-disabled-reason="publishDisabledReason"
          :visible="Boolean(currentProjectId)"
          :is-modeling="Boolean(isModeling)"
          :modeling-step="modelingStep"
          :modeling-progress="modelingProgress"
          :schema-change-count="schemaChangeCount"
          :view-mode="relationViewMode"
          workbench-mode
          @open-modeling-report="emit('open-modeling-report')"
          @update:view-mode="setRelationViewMode"
          @trigger-modeling="triggerAIModeling"
          @ai-recognize-entities="handleAIRecognizeEntities"
          @relationship-modeling="handleRelationshipModeling"
          @domain-modeling="handleDomainModeling"
          @preview-data="emit('open-data-preview')"
          @generate-synthetic-data="emit('open-synthetic-data')"
          @validate-questions="handleValidateQuestions"
          @publish-version="handlePublishVersion"
          @import-to-library="handleImportToLibrary"
          @show-changes="handleShowChanges"
          @show-modeling-progress="emit('open-detail', { type: 'modeling-progress', title: $t('建模进度'), kind: 'AI 建模', summary: modelingStep, defaultDrawerTab: 'detail' })"
          @cancel-modeling="message.info($t('请在 AI 工作台会话中取消当前执行'))"
          @open-lifecycle="emit('open-governance', 'working')"
        />
      </div>
        <!-- 左上角工具条：**只留治理动作**（原来这里还挂着「全部业务域 / 全图·1·2·3 跳」两个下拉，
             2026-10-13 按用户要求处理：业务域换成右画布同款竖排栏杆、跳数那档直接删掉）。 -->
        <div
          v-if="activeGraphView === 'relation' && !shouldShowWorkbenchEmptyGuide"
          class="ontology-canvas-top-status"
        >
          <div class="governance-toolbar">
            <div class="governance-toolbar__primary">

              <a-tooltip overlay-class-name="governance-continue-tooltip" :title="relationDomainFilter
                ? $t('去建模画布继续（带着业务域「\u007b0\u007d」）', [relationDomainFilter])
                : $t('去建模画布继续（带着当前选中的对象）')">
                <!-- 去建模画布（用户 2026-10-13："需要显眼、语义明确，而不是用户在画布里找"）：
                     原来是一颗只有图标的按钮（`PartitionOutlined`），用户得靠悬停猜它是干什么的。
                     现在：**带文字的实心按钮** + 一颗"带什么过去"的小胶囊（当前业务域 / 选中的对象），
                     一眼看出"点它会带着谁去画布"。 -->
                <a-button
                  size="small"
                  type="primary"
                  class="governance-continue-button"
                  :aria-label="$t('去建模画布继续')"
                  @click="emit('open-modeling-canvas', {
                    domainKey: relationDomainFilter || '',
                    objectName: selectedOntologyObjectName || '',
                  })"
                >
                  <PartitionOutlined />
                  <span class="governance-continue-button__label">{{ $t('去建模画布') }}</span>
                  <em
                    v-if="relationDomainFilter || selectedOntologyObjectName"
                    class="governance-continue-button__carry"
                  >{{ $t('带') }}{{ relationDomainFilter || selectedOntologyObjectName }}</em>
                </a-button>
              </a-tooltip>
              <a-tooltip :title="maximized ? $t('退出放大（还原左树与 AI 面板）') : $t('把图谱放到最大（收起左树与 AI 面板）')">
                <a-button
                  size="small"
                  class="governance-icon-button"
                  :aria-label="maximized ? $t('退出放大') : $t('把图谱放到最大')"
                  @click="emit('toggle-maximize')"
                >
                  <FullscreenExitOutlined v-if="maximized" />
                  <FullscreenOutlined v-else />
                </a-button>
              </a-tooltip>
              <a-tooltip :title="$t('检查问数更新')">
                <a-button
                  size="small"
                  class="governance-icon-button"
                  :aria-label="$t('检查问数更新')"
                  @click="emit('external-ontology-sync')"
                >
                  <SyncOutlined />
                </a-button>
              </a-tooltip>
            </div>
          </div>
        </div>
        <div
          v-if="relationViewMode !== 'process' && activeGraphView === 'relation' && relationEditTool === 'addLink' && relationLinkSourceId"
          class="relation-mode-hint"
        > {{ $t('已选择起点 \u007b0\u007d，点击另一个对象创建关系', [relationLinkSourceId]) }} </div>
      <FusionSourcePanel
        v-if="fusionSourcePage"
        :legacy-count="datasourceCount"
      />
      <div
        v-else-if="fusionLegacyNotice"
        class="fusion-legacy-notice"
        data-fusion-legacy-notice
      >
        {{ $t('旧数据源已冻结（只读）：共 {0} 个。平台连接请在平台数据中心维护。', [datasourceCount]) }}
      </div>
      <WorkbenchEmptyGuide
        v-else-if="shouldShowWorkbenchEmptyGuide"
        :view="activeGraphView"
        :has-datasource="hasDatasource"
        :has-knowledge="hasKnowledge"
        :has-ontology-model="hasOntologyModel"
        :source-table-count="sourceSchemaTables.length"
        :datasource-count="datasourceCount"
        :knowledge-count="knowledgeCount"
        :object-count="objectCount"
        :relation-count="relationCount"
        @upload-file="emit('open-file-upload')"
        @create-datasource="emit('create-datasource')"
        @upload-knowledge-document="emit('upload-knowledge-document')"
        @start-ai-modeling="triggerAIModeling"
        @switch-view="updateWorkbenchGraphView"
        @primary-action="action => emit('workbench-primary-action', action)"
      />
      <WorkbenchSourceStructureGraph
        v-else-if="activeGraphView === 'source'"
        :source-tables="sourceSchemaTables"
        :source-changes="sourceChanges"
        :mapping-definitions="ontologyData.mapping_definitions"
        :selected-source-field-key="selectedSourceFieldKey"
        :selected-source-table-key="selectedSourceTableKey"
        :highlighted-source-table-keys="highlightedSourceTableKeys"
        :highlighted-source-field-keys="highlightedSourceFieldKeys"
        :project-id="projectId"
        @select-table="handleSourceStructureTableClick"
        @select-field="handleSourceStructureFieldClick"
        @open-ontology-target="handleSourceStructureOntologyTarget"
        @relationships-changed="handleSourceRelationshipsChanged"
        @recognize-relationships="handleRecognizeRelationships"
        @edit-table="table => emit('edit-source-table', table)"
        @table-detail="table => emit('open-source-table-detail', table)"
        @preview-table-data="table => emit('preview-source-table-data', table)"
        @quick-map-source-table="table => emit('quick-map-source-table', table)"
        @table-row-scope="table => emit('source-table-row-scope', table)"
        @remove-table="table => emit('remove-source-table', table)"
      />
      <template v-else-if="activeGraphView === 'relation'">
      <WorkbenchProcessGraph
        v-if="relationViewMode === 'process'"
        :graph-data="ontologyData"
        :get-domain-color="getDomainColor"
        :get-domain-name="getDomainName"
        :domain-filter="relationDomainFilter || ''"
        :selected-class-name="selectedOntologyObjectName"
        :project-id="currentProjectId"
        :ontology-id="currentOntologyId"
        @select-node="payload => emit('select-node', payload)"
        @open-detail="payload => emit('open-detail', payload)"
      />
      <WorkbenchRelationGraph
        v-else-if="savedGraphLayoutLoaded"
        ref="graphViewRef"
        :graph-data="ontologyData"
        :domains="ontologyData.domains"
        :highlighted-node-id="highlightedOntologyObjectName"
        :highlighted-relation-id="highlightedOntologyRelationId"
        :get-domain-color="getDomainColor"
        :get-domain-name="getDomainName"
        :affected-class-names="combinedAffectedClassNames"
        :can-edit="Boolean(currentOntologyId)"
        :edit-tool="relationEditTool"
        :link-source-id="relationLinkSourceId"
        :relation-domain-filter="relationDomainFilter"
        :relation-group-filter="selectedOntologyRelationGroupKey"
        :relation-neighborhood-depth="relationNeighborhoodDepth"
        :relation-layout-mode="'semantic'"
        :initial-domain-frames="savedDomainFrames"
        :governance-issue-flags="governanceIssueFlags"
        :ontology-locks="ontologyLocks"
        :zero-sample-relation-ids="highlightZeroSampleRelations ? [...zeroSampleRelationIds] : []"
        :zero-sample-relation-count="zeroSampleRelationCount"
        :zero-sample-relations-highlighted="highlightZeroSampleRelations"
        @toggle-zero-sample-relations="toggleZeroSampleRelationHighlight"
        @node-click="handleNodeClick"
         @node-double-click="openRelationObjectDetail"
         @node-contextmenu="openRelationObjectMenu"
         @canvas-contextmenu="objectMenu = null"
         @domain-contextmenu="objectMenu = null"
         @edge-contextmenu="objectMenu = null"
         object-context-actions
        @relation-click="handleRelationClick"
        @domain-frames-change="handleRelationDomainFramesChange"
        @canvas-click="handleAddNodeWithPos"
        @canvas-empty-click="handleRelationCanvasEmptyClick"
        @add-node="handleAddNodeWithPos"
        @add-link="handleAddLinkFromCanvas"
        @delete-target-hover="handleGraphDeleteHover"
        @delete-target-click="handleGraphDeleteClick"
        @edit-tool-change="setRelationEditTool"
        @relayout-request="handleRelationRelayout"
        @lock-selection="payload => emit('ontology-lock-selection', payload)"
            :auto-save="autoSaveLayout"
            @update:autoSave="autoSaveLayout = $event"
            @save-layout-request="handleManualLayoutSave"
            @layout-change="handleLayoutChanged"
            :saved-positions="savedGraphPositions"
      />
      </template>
      <Teleport to="body">
         <div
           v-if="objectMenu && relationViewMode === 'semantic' && activeGraphView === 'relation'"
           ref="objectMenuRef"
           class="relation-object-menu"
           role="menu"
           :style="{ left: `${objectMenu.x}px`, top: `${objectMenu.y}px`, visibility: objectMenu.positioned ? 'visible' : 'hidden' }"
           @contextmenu.prevent
         >
           <strong>{{ objectMenu.target.class_alias || objectMenu.target.class_name }}</strong>
           <button type="button" role="menuitem" @click="runRelationObjectAction(openRelationObjectDetail)">{{ $t('查看对象详情') }}</button>
           <button v-if="canEditOntologyStructure" type="button" role="menuitem" @click="runRelationObjectAction(openEditObject)">{{ $t('编辑对象') }}</button>
           <button v-if="canEditOntologyStructure" type="button" role="menuitem" @click="runRelationObjectAction(deleteObjectFromTree)">{{ $t('删除对象') }}</button>
         </div>
       </Teleport>
       <!-- 业务域竖排栏杆（用户 2026-10-13：与建模画布右画布同款、同交互）：
           点一项＝只看这个域；再点一次它或点「全部」＝回到全部。 -->
      <WorkbenchDomainRail
        v-if="activeGraphView === 'relation' && relationViewMode !== 'process' && !shouldShowWorkbenchEmptyGuide && relationDomainRailItems.length"
        :title="$t('业务域')"
        :all-label="$t('全部')"
        :all-count="(ontologyData.classes || []).length"
        :all-active="!relationDomainFilter"
        :items="relationDomainRailItems"
        :active-key="relationDomainFilter || ''"
        side="right"
        @select-all="clearRelationDomainFilter"
        @select="selectRelationDomainFilter"
      />

      <WorkbenchKnowledgeWorkspace
        v-else-if="activeGraphView === 'knowledge'"
        :knowledge-assets="knowledgeAssets"
        :ontology-data="ontologyData"
        :focused-asset-type="focusedAssetType"
        :focused-asset-key="focusedAssetKey"
        :selected-tree-key="selectedQuestionTreeKey"
        :project-id="currentProjectId"
        :initial-view="knowledgeInitialView"
        @open-detail="payload => emit('open-detail', payload)"
        @select-node="payload => emit('select-node', payload)"
        @knowledge-row-action="(...args) => emit('knowledge-row-action', ...args)"
        @question-action="(...args) => emit('question-action', ...args)"
        @open-industry-packs="emit('knowledge-action', 'open-industry-packs')"
        :flow-open-request="flowOpenRequest"
        @flow-opened="request => emit('flow-opened', request)"
        @retry-flows="emit('retry-flows')"
        @flow-saved="emit('flow-saved')"
        @create-flow="emit('create-flow')"
        @create-extraction="emit('create-extraction')"
        @upload-document="emit('upload-document')"
        @start-interview="emit('start-interview')"
        @open-ai-panel="emit('open-ai-panel')"
        @ai-complete-flow="payload => emit('ai-complete-flow', payload)"
        @edit-mode-change="payload => emit('edit-mode-change', payload)"
      />
      <!-- 用户 2026-09-30（用户拍板"全删"）：原「业务问题（问题验证）」老页面已下线 ——
           它自己的文案就写着"问题本身在「知识资产 → 业务问题」里维护"，
           所以画布不再有 questions 视图；左下角「可回答率」改为跳到知识资产 · 业务问题。
           同时删除了组件 WorkbenchQuestionValidationList.vue。 -->
      <!-- 问数语义改成列表视图（用户 2026-09-25）：导图没有额外信息量，本质是一份术语/规则/指标清单。
           原导图组件 WorkbenchAnalyticsSemanticWorkspace.vue 保留不删，后面需要可切回。 -->
      <WorkbenchAnalyticsSemanticList
        v-else-if="activeGraphView === 'analytics-semantics'"
        :assets="analyticsSemanticAssets"
        :selected-asset-key="selectedAnalyticsSemanticKey"
        @select-asset="payload => emit('select-node', payload)"
        @create-asset="emit('create-analytics-semantic')"
        @extract-assets="emit('analytics-semantic-action', 'extract')"
        @primary-action="action => emit('workbench-primary-action', action)"
        @edit-asset="payload => emit('edit-analytics-semantic', payload)"
        @delete-asset="payload => emit('delete-analytics-semantic', payload)"
      />
      <!-- 极简规模统计（用户 2026-09-25）：域 / 对象 / 属性。**无背景色**、无边框、小灰字，
           放在左下角工具栏**上方**（工具栏 bottom:12px + 高 34px ≈ 上沿 46px，这里取 54px）→ 不重叠。
           空态（还没有本体模型）不显示：整排都是 0、草稿状态文案还会被裁掉，与占位页互斥（用户 2026-10-09）。 -->
      <div
        v-if="relationViewMode !== 'process' && activeGraphView === 'relation' && !shouldShowWorkbenchEmptyGuide"
        class="ontology-mini-stats"
        :aria-label="$t('本体规模统计')"
      >
        <span>{{ $t('域') }} <strong>{{ (ontologyData.domains || []).length }}</strong></span>
        <span class="ontology-mini-stats__sep">·</span>
        <span>{{ $t('对象') }} <strong>{{ (ontologyData.classes || []).length }}</strong></span>
        <span class="ontology-mini-stats__sep">·</span>
        <span>{{ $t('属性') }} <strong>{{ (ontologyData.classes || []).reduce((n, item) => n + (((item.attributes || item.attrs || item.data_properties || item.properties) || []).length), 0) }}</strong></span>
        <span class="ontology-mini-stats__sep">·</span>
        <!-- 生命周期状态：只显示**完整的一句**（用户 2026-10-09：「这一段话经常显示不全」）。
             原写法是 `governanceStateLabel + governanceLifecycleHint.slice(0, 6)` —— 把
             「当前画布是可编辑草稿；v0.2 是最近一份已固化版本。」硬切前 6 个字，
             拼出来是「草稿有未提交修改当前画布是可」这种半句话。真机实测**没有任何 CSS 溢出**
             （`scrollWidth == clientWidth`，box 304×18 完全放得下）⇒ 是字符串被切，不是被裁。
             governanceStateLabel 本身已经是完整短句（草稿有未提交修改 / 草稿与 v0.2 一致 /
             尚未提交的草稿 / 待确认 v0.3 …），后半句属于重复且过长，完整说明在
             「发布检查」弹框的「当前阶段 / 最近已固化」那一行，这里不复述。 -->
        <span class="ontology-mini-stats__hint">{{ governanceStateLabel }}</span>
      </div>

      <!-- 左下角「属性映射 / 映射率 / 可回答率」状态条：空态全是 `--`，
           同样与占位页互斥（用户 2026-10-09）。
           用户 2026-10-14（拍板）：**删掉「建模质量 N 分」这一项** —— 一个孤零零的总分用户看不懂、
           也不知道分怎么来的；下面这三项是"看得懂、能指导下一步"的比率（各自还能点进去处理）。 -->
      <div
        v-if="activeGraphView === 'relation' && !shouldShowWorkbenchEmptyGuide"
        class="ontology-quality-status"
        :aria-label="$t('本体质量概览')"
      >
        <a-tooltip :title="$t('源字段处置率 = （已映射 + 已忽略 + 依据不足）/ 纳入建模源字段；它不等于已建模，已建模看发布检查里的字段覆盖明细')" placement="top">
          <button
            type="button"
            class="ontology-quality-status__item ontology-quality-status__item--coverage"
            :class="`tone-${qualityMetricTone(sourceCoverageMetrics.handledRate)}`"
            @click="emit('open-field-coverage')"
          >
            <span>{{ $t('源字段处置率') }}</span>
            <strong>{{ formatSourceRateMetric(sourceCoverageMetrics.handledRate, sourceCoverageMetrics.total) }}</strong>
          </button>
        </a-tooltip>
        <span class="ontology-quality-status__divider" />
        <a-tooltip :title="$t('本体属性覆盖包含当前范围内已接来源、平台生成和已按规则处置的属性')" placement="top">
          <button
            type="button"
            class="ontology-quality-status__item ontology-quality-status__item--mapping"
            :class="`tone-${qualityMetricTone(attributeCoverageMetrics?.rate)}`"
            @click="emit('open-mapping-coverage')"
          >
            <span>{{ $t('本体属性覆盖') }}</span>
            <strong>{{ attributeCoverageMetrics?.rate == null ? '—' : formatQualityMetric(attributeCoverageMetrics.rate, '%') }}</strong>
          </button>
        </a-tooltip>
        <span class="ontology-quality-status__divider" />
        <a-tooltip :title="$t('可回答率 = 完全可回答的业务问题 / 已保存业务问题总数；没有业务问题时显示 --')" placement="top">
          <button
            type="button"
            class="ontology-quality-status__item ontology-quality-status__item--question"
            :class="`tone-${qualityMetricTone(questionSupportStats.rate)}`"
            @click="openBusinessQuestions"
          >
            <span>{{ $t('可回答率') }}</span>
            <strong>{{ formatQuestionSupportMetric(questionSupportStats) }}</strong>
          </button>
        </a-tooltip>
      </div>
      <div class="workbench-context-overlay-host">
        <slot name="overlay" />
      </div>
    </div>

    <ObjectModal
      :open="showObjectModal"
      :is-editing="!!editingObject"
      :form-data="objectForm"
      :domains="ontologyData.domains"
      :semantic-layers="semanticLayers"
      :source-schema-tables="sourceSchemaTables"
      :loading="savingObject"
      :can-edit="canEditOntologyStructure"
      :attribute-count="editingObject ? editingObjectAttributeCount : -1"
      :identity-mode="objectModalIdentityMode"
      :nav-objects="objectNavRows"
      :nav-active-object-key="objectNavActiveKey"
      @cancel="handleCloseObjectModal"
      @ok="handleSaveObject"
      @add-domain="handleAddDomain"
      @validate-identity="handleValidateObjectIdentity"
      @edit-attributes="handleObjectModalEditAttributes"
      @edit-identity-attribute="handleObjectModalEditIdentity"
      @select-object="handleObjectNavSelect"
      @create-object="handleObjectNavCreate"
      @ready="handleObjectEditReady"
    />

    <RelationModal
      ref="relationModalRef"
      :open="showRelationModal"
      :is-editing="!!editingRelation"
      :persisted="!!editingRelation"
      :project-id="Number(currentProjectId || 0)"
      :ontology-id="Number(currentOntologyId || 0)"
      :form-data="relationForm"
      :classes="ontologyData.classes"
      :source-schema-tables="sourceSchemaTables"
      :mapping-definitions="relationMappingDefinitions"
      :loading="savingRelation"
      :relationship-key="relationNavActiveKey"
       @validation-settled="handleRelationValidationSettled"
      :nav-relations="relationNavRows"
      :nav-active-relation-key="relationNavActiveKey"
      @cancel="closeRelationModal"
      @ok="handleSaveRelation"
      @analyze-relation="handleAnalyzeRelation"
      @open-modeling-scope="payload => { closeRelationModal(); emit('open-modeling-scope', payload) }"
      @select-relation="handleRelationNavSelect"
      @create-relation="handleRelationNavCreate"
      @ready="handleRelationEditReady"
    />

    <DomainModal
      :open="showDomainModal"
      :is-editing="!!editingDomain"
      :form-data="domainForm"
      :loading="savingDomain"
      :domains="ontologyData.domains || []"
      @cancel="closeDomainModal"
      @ok="handleSaveDomain"
    />

    <QuickStartModal
      :is-open="showModelingModal"
      :project-id="currentProjectId"
      :title="modelingModalTitle"
      :ok-text="modelingModalOkText"
      :description="modelingModalDescription"
      :tabs="['existing']"
      @close="closeModelingModal"
      @start="handleStartModelingFromModal"
    />
  </div>
</template>

<style scoped>
.fusion-legacy-notice {
  margin: 12px 16px 0;
  padding: 8px 12px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
}

.relation-object-menu {
  position: fixed;
  z-index: 1100;
  box-sizing: border-box;
  width: min(180px, calc(100vw - 12px));
  max-height: calc(100dvh - 12px);
  overflow: auto;
  overflow-wrap: anywhere;
  padding: 4px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 10px 26px #0f172a29;
}
.relation-object-menu strong,
.relation-object-menu button {
  display: block;
  width: 100%;
  padding: 6px 9px;
  border: 0;
  background: transparent;
  color: #334155;
  font-size: 12px;
  text-align: left;
}
.relation-object-menu button { border-radius: 6px; cursor: pointer; }
.relation-object-menu button:hover,
.relation-object-menu button:focus-visible { background: #eef2ff; }

:global(.governance-continue-tooltip .ant-tooltip-inner) {
  background: #1e293b;
  color: #f8fafc;
  box-shadow: 0 8px 22px rgba(15, 23, 42, 0.28);
}
:global(.governance-continue-tooltip .ant-tooltip-arrow-content) {
  background: #1e293b;
}
:global(.governance-continue-tooltip .ant-tooltip-inner) {
  background: #1e293b;
  color: #f8fafc;
  box-shadow: 0 8px 22px rgba(15, 23, 42, 0.28);
}
:global(.governance-continue-tooltip .ant-tooltip-arrow-content) {
  background: #1e293b;
}
.workbench-ontology-graph {
  width: 100%;
  height: 100%;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fff;
  /* 业务域竖排栏杆（`WorkbenchDomainRail`）在内部绝对定位，需要一个定位上下文 */
  position: relative;
}

.graph-stage {
  position: relative;
  flex: 1;
  min-height: 0;
  container-type: inline-size;
  overflow: hidden;
  background: #fff;
}

.graph-stage--toolbar {
  display: flex;
  flex-direction: column;
}

/* 业务流程视图：左上「去建模画布」降为次要按钮，别压过流程图本身 */
.graph-stage--process :deep(.ontology-canvas-top-status .ant-btn-primary) {
  background: #fff;
  border-color: #dbe3ee;
  color: #4338ca;
  box-shadow: none;
}
.graph-stage--process :deep(.ontology-canvas-top-status .ant-btn-primary:hover) {
  border-color: #c7d2fe;
  color: #4338ca;
  background: #f8fafc;
}

/* 业务流程视图：左上「去建模画布」降为次要按钮，别压过流程图本身 */
.graph-stage--process :deep(.ontology-canvas-top-status .ant-btn-primary) {
  background: #fff;
  border-color: #dbe3ee;
  color: #4338ca;
  box-shadow: none;
}
.graph-stage--process :deep(.ontology-canvas-top-status .ant-btn-primary:hover) {
  border-color: #c7d2fe;
  color: #4338ca;
  background: #f8fafc;
}

.graph-stage--relation :deep(.workbench-relation-graph-wrap) {
  position: relative;
  inset: auto;
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  min-height: 0;
  height: auto;
}

.graph-stage--toolbar :deep(.workbench-empty-guide) {
  flex: 1 1 auto;
  min-height: 0;
  height: auto;
}

.ontology-canvas-command-layer {
  position: relative;
  z-index: 10;
  flex: 0 0 auto;
  width: 100%;
  max-width: none;
  pointer-events: auto;
}

.ontology-canvas-top-status {
  position: absolute;
  top: calc(var(--workbench-title-row-height, 56px) + 10px);
  left: 12px;
  z-index: 12;
  width: fit-content;
  max-width: calc(100% - 24px);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 6px;
  border: 1px solid #dbe3ee;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 5px 16px rgba(15, 23, 42, 0.08);
  backdrop-filter: blur(6px);
  overflow-x: auto;
  overflow-y: hidden;
  white-space: nowrap;
  pointer-events: auto;
}

.workbench-context-overlay-host {
  position: absolute;
  inset: 0;
  /* 详情面板必须高于画布内 fixed 定位的缩放控件（z-index: 30）。 */
  z-index: 40;
  min-width: 0;
  min-height: 0;
  overflow: visible;
  pointer-events: none;
}

.workbench-context-overlay-host :deep(> *) {
  pointer-events: auto;
}

.workbench-question-stage {
  height: 100%;
  min-height: 0;
  overflow: hidden;
  padding: 0;
  background: #fff;
}

.relation-view-controls {
  position: relative;
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  flex-wrap: nowrap;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
  white-space: nowrap;
}

.relation-toolbar-commands {
  flex: 0 0 auto;
  width: auto;
  min-width: 0;
  max-width: none;
  display: flex;
  align-items: center;
  justify-content: flex-start;
  flex-wrap: nowrap;
  gap: 6px;
}

.relation-mode-hint {
  position: relative;
  z-index: 1;
  align-self: flex-start;
  max-width: 360px;
  padding: 6px 10px;
  border-radius: 7px;
  background: rgba(37, 99, 235, 0.92);
  color: #fff;
  font-size: 12px;
  box-shadow: 0 8px 18px rgba(37, 99, 235, 0.22);
}

/* 「正在查看 X · N 层关联 / 退出探索」那条浮条与「邻域范围」下拉的样式已删（2026-10-13）：
   下拉去掉后邻域探索不会再进入，相关 DOM / CSS 一并清掉，别留死样式。 */

.relation-control {
  flex: 0 0 auto;
  width: 126px;
}

.relation-control-layout {
  width: 112px;
}

.workbench-ontology-graph :deep(.onto-toolbar) {
  flex: 0 0 auto;
  width: 100%;
  min-width: 0;
  max-width: none;
  background: transparent;
  border-bottom: 0;
  pointer-events: auto;
}

/**
 * 关系图谱页的顶栏高度（用户一百零二次反馈："关系图谱上方的这一栏高度还是有点高，需要接着降低"）。
 *
 * 根因：这一行的高度**不是** TAB 撑的（实测 TAB 只有 32px，而头部固定 56px），
 * 而是共享变量 `--workbench-title-row-height`（定义在 `ProjectWorkbench.vue`，`WorkbenchCanvasHeader.vue` 直接当 height/flex-basis 用）。
 * ⇒ 在**本页作用域**把它覆盖成 46px：只降这一页，不动工作台首页与手动建模画布（那边用户没提，别顺手改）。
 * ⚠️ `top: calc(var(--workbench-title-row-height) + 10px)` 之类的位置计算会跟着自适应，无需另改。
 */
.workbench-ontology-graph {
  --workbench-title-row-height: 46px;
}

.workbench-ontology-graph :deep(.tb-workbench-top) {
  width: 100%;
  max-width: none;
}

.workbench-ontology-graph :deep(.tb-workbench-right) {
  min-width: 0;
  justify-content: flex-end;
  max-width: 100%;
}

.governance-toolbar {
  min-width: 0;
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  flex: 0 0 auto;
  flex-wrap: nowrap;
  gap: 6px;
  /* ⚠️ 2026-10-13 去掉 `border-left: 1px solid #e2e8f0` + `padding-left`：这条分隔线本来是给
     "左边那两个下拉（业务域 / 邻域）"和右边图标分界的，那两个下拉删掉后左边成了空位
     ⇒ 它变成一条**孤立的竖条**（用户："左边多了一个没有用的竖条，请去掉"）。
     顺带也符合"禁止左侧竖条装饰"的口径。 */
}
/* 「去建模画布」：一颗**看得见文字**的主按钮（用户 2026-10-13"需要显眼、语义明确"）。
   右边那颗小胶囊＝"带什么过去"（当前业务域 / 选中的对象），不用悬停也知道。 */
.governance-continue-button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border-radius: 8px;
  font-size: 12.5px;
  font-weight: 600;
}
.governance-continue-button__label { line-height: 1; }
.governance-continue-button__carry {
  max-width: 132px;
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(255, 255, 255, .28);
  font-size: 11px;
  font-style: normal;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.governance-toolbar__primary {
  min-width: 0;
  display: inline-flex;
  align-items: center;
}

.governance-toolbar__primary {
  flex: 0 0 auto;
  gap: 4px;
}

.governance-icon-button {
  position: relative;
  width: 32px;
  min-width: 32px;
  padding-inline: 0;
}

.ontology-quality-status {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 12;
  max-width: calc(100% - 24px);
  height: 34px;
  display: inline-flex;
  align-items: center;
  padding: 3px;
  border: 1px solid #dbe3ee;
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 5px 16px rgba(15, 23, 42, 0.08);
  backdrop-filter: blur(6px);
  overflow-x: auto;
  overflow-y: hidden;
  white-space: nowrap;
}

.ontology-quality-status__item {
  height: 26px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 8px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  line-height: 26px;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease;
}

.ontology-quality-status__item:hover,
.ontology-quality-status__item:focus-visible {
  outline: none;
  background: #f1f5f9;
  color: #334155;
}

.ontology-quality-status__item strong {
  color: #334155;
  font-size: 13px;
  font-weight: 700;
}

.ontology-quality-status__item.tone-warn strong {
  color: #d97706;
}

.ontology-quality-status__item.tone-good strong {
  color: #0f766e;
}

.ontology-quality-status__item.tone-unknown strong {
  color: #94a3b8;
}

.ontology-quality-status__item--lifecycle {
  max-width: 190px;
}

.ontology-quality-status__item--lifecycle strong {
  max-width: 128px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ontology-quality-status__divider {
  width: 1px;
  height: 16px;
  background: #e2e8f0;
}

.graph-stage--relation :deep(.change-affected-badge) {
  bottom: 54px;
}

.workbench-ontology-graph :deep(.tb-left),
.workbench-ontology-graph :deep(.tb-right) {
  flex: 0 0 auto;
  min-width: 0;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-left: 0;
}

.workbench-ontology-graph :deep(.tb-separator) {
  margin: 0 2px;
}

.workbench-ontology-graph :deep(.tb-divider) {
  margin: 0 1px;
}

.workbench-ontology-graph :deep(.tb-btn) {
  height: 30px;
  border-radius: 6px;
}

.workbench-ontology-graph :deep(.tb-btn.icon-only) {
  width: 30px;
  min-width: 30px;
}

.workbench-ontology-graph :deep(.edit-toolbar-area) {
  top: 12px;
  left: 12px;
  align-items: center;
}

.workbench-ontology-graph :deep(.edit-tools) {
  align-items: center;
  border-radius: 7px;
}

.submit-version-confirm__lead {
  margin: 0 0 12px;
  color: #475569;
  font-size: 13px;
  line-height: 20px;
}

.submit-version-confirm__lead strong {
  color: #4f46e5;
  font-weight: 700;
}

</style>




<style scoped>
/* 本体画布左下角的极简规模统计（用户 2026-09-25）：无背景色、无边框、小灰字，浮在工具栏上方。 */
.ontology-mini-stats {
  position: absolute;
  left: 12px;
  bottom: 54px;
  z-index: 12;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: #94a3b8;
  background: transparent;
  border: 0;
  pointer-events: none;
}
.ontology-mini-stats strong { color: #64748b; font-weight: 600; }
.ontology-mini-stats__sep { color: #cbd5e1; }
</style>



<style scoped>
/* 「草稿有未提交修改」改为在域/对象/属性统计旁边淡淡表示（用户 2026-09-25）：同排、同套灰字。
   用户 2026-10-09：去掉左侧 4px 额外缩进 —— 前面已经有 `·` 分隔 + 父级 gap:6px，间距够了；
   缩进叠上去会让它看起来像掉队的第二行。 */
.ontology-mini-stats__hint {
  color: #a8b2c0;
  font-size: 11.5px;
  white-space: nowrap;
}
</style>















