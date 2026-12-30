import { computed, inject, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { FullscreenExitOutlined, FullscreenOutlined, PartitionOutlined, SyncOutlined } from '@ant-design/icons-vue'
import OntologyModelingToolbar from '@/views/ontology-modeling/components/OntologyModelingToolbar.vue'
import { useOntologyHelpers } from '@/views/ontology-modeling/composables/useOntologyHelpers.js'
import WorkbenchRelationGraph from './WorkbenchRelationGraph.vue'
import WorkbenchProcessGraph from './WorkbenchProcessGraph.vue'
import WorkbenchDomainRail from './components/WorkbenchDomainRail.vue'
import { zeroSampleRelationshipKeys } from './workbenchRelationshipDiagnostics.js'

const props = defineProps({
  graph: { type: Object, default: () => ({ classes: [], relationships: [], domains: [] }) },
  viewMode: { type: String, default: 'semantic' },
  relationDomainFilter: { type: String, default: '' },
  savedPositions: { type: Object, default: () => ({}) },
  domainFrames: { type: Boolean, default: true },
  selectedObjectName: { type: String, default: '' },
  selectedRelationKey: { type: String, default: '' },
  selectedRelationGroupKey: { type: String, default: '' },
  relationNeighborhoodDepth: { type: Number, default: 0 },
  governanceIssueFlags: { type: Object, default: () => ({}) },
  ontologyLocks: { type: Array, default: () => [] },
  affectedClassNames: { type: Array, default: () => [] },
  canEditStructure: { type: Boolean, default: false },
  canCreateObject: { type: Boolean, default: false },
  relationEditingSupported: { type: Boolean, default: false },
  ontologyId: { type: [Number, String], default: 0 },
  ontologyModel: { type: Object, default: null },
  maximized: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
})
const emit = defineEmits([
  'update:view-mode', 'open-modeling-report', 'trigger-modeling', 'ai-recognize-entities',
  'relationship-modeling', 'domain-modeling', 'open-data-preview', 'generate-synthetic-data',
  'validate-questions', 'publish-version', 'import-to-library', 'show-changes',
  'open-detail', 'open-governance', 'open-modeling-canvas', 'toggle-maximize',
  'external-ontology-sync', 'workbench-primary-action', 'open-file-upload',
  'create-datasource', 'upload-knowledge-document', 'select-node', 'select-relation',
  'open-field-coverage', 'open-mapping-coverage', 'open-business-questions',
  'ontology-lock-selection', 'save-layout-request', 'layout-change', 'open-edit-object',
  'delete-object', 'edit-object', 'open-modeling-scope', 'ontology-structure-updated',
  'modeling-action', 'create-object', 'create-relation', 'delete-graph-target', 'reload-layout',
])

const activeGraphView = ref('relation')
const relationViewMode = ref(props.viewMode === 'process' ? 'process' : 'semantic')
watch(() => props.viewMode, value => { relationViewMode.value = value === 'process' ? 'process' : 'semantic' })
function setRelationViewMode(mode) {
  const next = mode === 'process' ? 'process' : 'semantic'
  if (relationViewMode.value === next) return
  relationViewMode.value = next
  emit('update:view-mode', next)
}

const ontologyData = computed(() => {
  const source = props.graph || {}
  const classes = (source.classes || []).map(item => ({
    ...item,
    domain: String(item.domain || item.domain_key || item.domainKey || item.domain_id || item.domainId || '未分组'),
  }))
  return {
    classes,
    relationships: Array.isArray(source.relationships) ? source.relationships : [],
    constraints: source.constraints || [],
    domains: Array.isArray(source.domains) ? source.domains : [],
    layout: source.layout || null,
    metadata: source.metadata || {},
    mapping_definitions: source.mapping_definitions || [],
  }
})

const relationDomainFilter = ref(props.relationDomainFilter || '')
watch(() => props.relationDomainFilter, value => { relationDomainFilter.value = value || '' })
function setRelationDomainFilter(value) {
  const next = value == null ? '' : String(value)
  if (relationDomainFilter.value === next) return
  relationDomainFilter.value = next
  emit('update:relation-domain-filter', next)
}
function selectRelationDomainFilter(key) {
  setRelationDomainFilter(String(relationDomainFilter.value || '') === String(key) ? '' : key)
}
function clearRelationDomainFilter() { setRelationDomainFilter('') }
function handleRelationViewControlChange() { emit('reload-layout') }

const relationDomainRailItems = computed(() => {
  const domains = ontologyData.value.domains || []
  const tally = new Map()
  for (const item of ontologyData.value.classes || []) {
    const key = String(item.domain || item.domain_id || item.domain_key || '未分组')
    tally.set(key, (tally.get(key) || 0) + 1)
  }
  return [...tally.entries()].map(([key, count]) => {
    if (key === '未分组' || key === '__ungrouped__') return { key: '未分组', label: '未分组', count }
    const domain = domains.find(item => String(item.id || item.name || item.domain_id || item.domain_key) === key || item.name === key)
    return { key, label: domain?.name_zh || domain?.display_name || domain?.domain_name || domain?.name || key, count }
  }).sort((a, b) => b.count - a.count)
})

const graphViewRef = ref(null)
const selectedNode = ref(null)
const selectedRelation = ref(null)
const objectMenu = ref(null)
const objectMenuRef = ref(null)
const relationEditTool = ref('select')
const relationLinkSourceId = ref('')
const graphDeleteHoverTarget = ref({ type: null, target: null })
const autoSaveLayout = ref(props.relationEditingSupported && props.canEditStructure)
const savedGraphLayoutLoaded = ref(true)
const highlightZeroSampleRelations = ref(false)
const shouldShowWorkbenchEmptyGuide = computed(() => false)
const modelingBridge = inject('gewu.modeling.ops.v1', null)
const ontologyStore = reactive({ currentModel: props.ontologyModel || null, currentTask: null })
watch(() => props.ontologyModel, value => { ontologyStore.currentModel = value || null }, { immediate: true })
const currentProjectId = computed(() => Number(props.projectId || 0) || null)
// WorkbenchOntologyGraph exposes the relation edit command group via Boolean(currentOntologyId).
// Keep it closed until the real ontology context, real edit permission, and every required projection command exist.
const currentOntologyId = computed(() => {
  const ontologyId = Number(props.ontologyId || 0)
  return props.relationEditingSupported && props.canEditStructure && Number.isFinite(ontologyId) && ontologyId > 0
    ? String(ontologyId)
    : null
})
const selectedOntologyObjectName = computed(() => selectedNode.value?.class_name || props.selectedObjectName || '')
const highlightedOntologyObjectName = selectedOntologyObjectName
const highlightedOntologyRelationId = computed(() => selectedRelation.value ? relationIdentity(selectedRelation.value) : props.selectedRelationKey || '')
const selectedOntologyRelationGroupKey = computed(() => props.selectedRelationGroupKey || '')
const relationNeighborhoodDepth = computed(() => Number(props.relationNeighborhoodDepth || 0))
const governanceIssueFlags = computed(() => props.governanceIssueFlags || {})
const ontologyLocks = computed(() => props.ontologyLocks || [])
const combinedAffectedClassNames = computed(() => Array.isArray(props.affectedClassNames) ? props.affectedClassNames : [])
const savedDomainFrames = computed(() => props.domainFrames !== false)
const savedGraphPositions = computed(() => props.savedPositions || {})
const zeroSampleRelationIds = computed(() => zeroSampleRelationshipKeys(ontologyData.value.relationships || []))
const zeroSampleRelationCount = computed(() => zeroSampleRelationIds.value.size)
const canCreateAnyDomainObject = computed(() => Boolean(props.canCreateObject))
const canEditOntologyStructure = computed(() => Boolean(props.canEditStructure))
const canTriggerModeling = computed(() => false)
const getTriggerModelingDisabledReason = () => ''
const getCreateObjectDisabledReason = () => ''
const getStructureEditDisabledReason = () => ''
const governanceStateLabel = computed(() => '草稿')
const governanceLifecycleHint = ''
const governanceLifecycleTone = 'changed'
const canPublishOntology = false
const publishDisabledReason = ''
const isModeling = false
const modelingStep = ''
const modelingProgress = 0
const schemaChangeCount = 0
const sourceCoverageMetrics = computed(() => ({ handledRate: null, total: 0 }))
const attributeCoverageMetrics = computed(() => null)
const questionSupportStats = computed(() => ({ rate: null, total: 0 }))

// Use the original, unfiltered domain order, not the sorted rail or visible classes.
const { getDomainColor: domainDisplayColor } = useOntologyHelpers(ontologyData)
function getDomainColor(key) {
  // Match the synthetic ungrouped row in buildOntologyObjectTree.
  if (key === '未分组' || key === '__ungrouped__' || key === 'ungrouped') return '#94a3b8'
  return domainDisplayColor(key)
}
function getDomainName(key) {
  const domain = ontologyData.value.domains.find(item => String(item.id || item.name || item.domain_id || item.domain_key) === String(key))
  return domain?.name_zh || domain?.display_name || domain?.domain_name || domain?.name || key
}
function relationIdentity(relation = {}) {
  return String(relation.relationship_key || relation.relation_key || relation.id || relation.relation_id || `${relation.from_class || ''}__${relation.to_class || ''}__${relation.edge_name || relation.edge_alias || relation.name || ''}`)
}
function handleNodeClick(node) {
  objectMenu.value = null
  if (selectedNode.value && node && selectedNode.value.class_name === node.class_name) {
    selectedNode.value = null
    selectedRelation.value = null
    emit('select-node', null)
    return
  }
  selectedNode.value = node || null
  selectedRelation.value = null
  emit('select-node', node || null)
}
function handleRelationClick(relation) {
  objectMenu.value = null
  if (selectedRelation.value && relation && relationIdentity(selectedRelation.value) === relationIdentity(relation)) {
    selectedRelation.value = null
    selectedNode.value = null
    emit('select-relation', null)
    return
  }
  selectedRelation.value = relation || null
  selectedNode.value = null
  emit('select-relation', relation || null)
}
function handleRelationCanvasEmptyClick() {
  selectedNode.value = null
  selectedRelation.value = null
  objectMenu.value = null
  emit('select-node', null)
}
function openRelationObjectDetail(node) {
  if (!node) return
  objectMenu.value = null
  selectedNode.value = node
  selectedRelation.value = null
  emit('open-detail', {
    type: 'ontology-object',
    key: node?.class_name,
    title: node?.class_alias || node?.class_name || '本体对象',
    kind: '本体对象',
    summary: `${node?.attributes?.length || 0} 个属性`,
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
function openEditObject(node) { objectMenu.value = null; emit('edit-object', node) }
function deleteObjectFromTree(node) { objectMenu.value = null; emit('delete-object', node) }
function handleRelationDomainFramesChange(enabled = true) { emit('update:domain-frames', enabled !== false) }
function toggleZeroSampleRelationHighlight() { highlightZeroSampleRelations.value = !highlightZeroSampleRelations.value }
function setRelationEditTool(tool) { relationEditTool.value = tool || 'select' }
function handleAddNodeWithPos(pos) {
  if (!props.canEditStructure) return
  emit('create-object', { position: pos || null })
}
function handleAddLinkFromCanvas(link) {
  if (!props.canEditStructure) return
  if (link?.from && link?.to) {
    emit('create-relation', { fromclass: link.from, toclass: link.to })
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
  emit('create-relation', { fromclass: relationLinkSourceId.value, toclass: id })
  relationLinkSourceId.value = ''
  setRelationEditTool('select')
}
function handleGraphDeleteHover(payload) {
  graphDeleteHoverTarget.value = payload || { type: null, target: null }
}
function handleGraphDeleteClick(payload) {
  if (!props.canEditStructure || !payload?.type || !payload?.target) return
  emit('delete-graph-target', payload)
}
async function handleRelationRelayout() { await graphViewRef.value?.relayout?.(); message.success('已重新计算关系视图布局') }
function handleManualLayoutSave(payload = null) { emit('save-layout-request', payload) }
let autoSaveTimer = null
let autoSaveBuffer = null
// Fit and resize emit the same event as a user pan. Never persist an initial
// camera position or overwrite another view's layout when opening the graph.
let layoutIntent = false
watch(relationDomainFilter, (key) => {
  layoutIntent = false
  clearTimeout(autoSaveTimer)
  // Filtering uses the native per-domain fit. Restore saved coordinates only
  // when returning to the full graph, fitting its actual bounds, not the old zoom.
  if (!key && Object.keys(savedGraphPositions.value).length) {
    graphViewRef.value?.restoreRelationLayout?.({ nodes: savedGraphPositions.value }, { fit: true })
  }
}, { flush: 'post' })
watch(graphViewRef, (graph, previous, cleanup) => {
  layoutIntent = false
  clearTimeout(autoSaveTimer)
  const root = graph?.$el
  if (!root?.addEventListener) return
  const mark = event => {
    if (event.type === 'pointermove' && !event.buttons) return
    if (event.target.closest('.workbench-canvas-zoom__value')) return
    if (event.target.closest('.workbench-relation-graph, .relation-canvas-zoom, [aria-label="重新计算布局"]')) layoutIntent = true
  }
  const events = ['pointermove', 'wheel', 'click']
  for (const name of events) root.addEventListener(name, mark, true)
  cleanup(() => {
    for (const name of events) root.removeEventListener(name, mark, true)
  })
}, { flush: 'post' })
function handleLayoutChanged(data) {
  autoSaveBuffer = data
  emit('layout-change', data)
  clearTimeout(autoSaveTimer)
  if (!autoSaveLayout.value || !layoutIntent || !props.canEditStructure || !props.relationEditingSupported) return
  autoSaveTimer = window.setTimeout(async () => {
    layoutIntent = false
    const payload = autoSaveBuffer
    const realOntologyId = Number(props.ontologyId || ontologyStore.currentModel?.id || 0)
    if (!autoSaveLayout.value || !payload || !props.projectId || !realOntologyId || typeof modelingBridge?.saveLayout !== 'function') return
    try {
      await modelingBridge.saveLayout(realOntologyId, payload, 'gewu-working')
    } catch (error) {
      console.warn('保存画布布局失败', error)
    }
  }, 800)
}
onBeforeUnmount(() => { clearTimeout(autoSaveTimer); autoSaveTimer = null })
function triggerAIModeling() { emit('modeling-action', 'one-click') }
function handleAIRecognizeEntities() { emit('ai-recognize-entities') }
function handleRelationshipModeling() { emit('relationship-modeling') }
function handleDomainModeling() { emit('domain-modeling') }
function handleValidateQuestions() { emit('validate-questions') }
function handlePublishVersion() { emit('publish-version') }
function handleImportToLibrary() { emit('import-to-library') }
function handleShowChanges() { emit('show-changes') }
function updateWorkbenchGraphView(view) { emit('update:graph-view', view) }
function openBusinessQuestions() { emit('open-business-questions') }

function formatQualityMetric(value, suffix) {
  if (value === null || value === undefined || value === '') return '--'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return '--'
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
function formatQuestionSupportMetric(stats = {}) {
  const total = Number(stats.total)
  if (!Number.isFinite(total) || total <= 0) return '--'
  const answerable = Math.min(total, Math.max(0, Number(stats.answerable) || 0))
  const rate = Number.isFinite(Number(stats.rate)) ? Math.max(0, Math.min(100, Math.round(Number(stats.rate)))) : Math.round((answerable / total) * 100)
  return `${rate}%`
}
function formatSourceRateMetric(value, total) {
  const count = Number(total)
  const rate = Number(value)
  if (!Number.isFinite(count) || count <= 0 || !Number.isFinite(rate)) return '--'
  return `${Math.max(0, Math.min(100, Math.round(rate * 10) / 10))}%`
}

defineExpose({
  navigateToNode: id => graphViewRef.value?.navigateToNode?.(id),
  navigateToRelation: relation => graphViewRef.value?.navigateToRelation?.(relation),
  getNodeClientPosition: id => graphViewRef.value?.getNodeClientPosition?.(id),
  relayout: options => graphViewRef.value?.relayout?.(options),
  fitView: () => graphViewRef.value?.fitView?.(),
  exportRelationLayout: () => graphViewRef.value?.exportRelationLayout?.(),
  restoreRelationLayout: layout => graphViewRef.value?.restoreRelationLayout?.(layout),
})
