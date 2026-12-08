<script setup>
/**
 * 系统设置 - 模型库管理面板
 *
 * 模型库图谱工作台：
 *   左：行业 + 对象/关系/属性双树
 *   中：复用数治工作台关系图谱
 *   右：选中对象、关系或属性的联动详情
 */
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  MODEL_LIBRARY_RELATION_DELETE_IMPACTS,
  confirmImpactDelete,
} from '@/utils/ontologyDeleteConfirm.js'
import {
  ApartmentOutlined,
  BranchesOutlined,
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  FolderAddOutlined,
  FolderOpenOutlined,
  GlobalOutlined,
  PlusOutlined,
  RightOutlined,
} from '@ant-design/icons-vue'
import api from '@/api'
import { useAuthzStore } from '@/stores/authz'
import WorkbenchRelationGraph from '@/views/project-workbench/WorkbenchRelationGraph.vue'
import {
  buildOntologyObjectTree,
  buildOntologyRelationTree,
} from '@/views/project-workbench/workbenchTreeBuilders'
import { t } from '@/i18n'

// ═══════════════════════════════════════════
// State
// ═══════════════════════════════════════════

const authzStore = useAuthzStore()
const canManageModelLibrary = computed(() => (
  Boolean(authzStore.currentUser?.is_superuser)
  || authzStore.hasSystemPermission('system.setting.manage')
))

// 行业
const industries = ref([])
const selectedIndustryId = ref(null)
const industryLoading = ref(false)

// 行业弹窗
const showIndustryModal = ref(false)
const editingIndustry = ref(null)
const industryForm = ref({ name: '', description: '' })
const savingIndustry = ref(false)

// 对象列表
const modelObjects = ref([])
const selectedObjectId = ref(null)
const objectsLoading = ref(false)

// 域弹窗
const showDomainModal = ref(false)
const editingDomain = ref(null)
const domainForm = ref({ name: '', originalName: '' })
const savingDomain = ref(false)

// 对象弹窗
const showObjectModal = ref(false)
const editingObject = ref(null)
const objectForm = ref({
  domain_name: '',
  class_name: '',
  class_alias: '',
  nickname: '',
  description: '',
  source_template: ''
})
const savingObject = ref(false)

// 属性
const properties = ref([])

// 属性弹窗
const showPropertyModal = ref(false)
const editingProperty = ref(null)
const propertyForm = ref({
  name: '',
  alias: '',
  type: 'varchar',
  description: '',
  primary_key: false,
  required: false,
})
const savingProperty = ref(false)

// 关系
const relationships = ref([])
const relationshipsLoading = ref(false)

// 图谱与右侧联动选择
const graphRef = ref(null)
const graphEditTool = ref('select')
const graphLinkSourceId = ref('')
const selectedRelationId = ref(null)
const selectedPropertyId = ref(null)
const selectedRelationGroupKey = ref('')
const selectedRelationGroupLabel = ref('')
const detailSelection = ref('empty')
let graphSnapshotRequestId = 0

// 与数治工作台一致的资源树状态。
const selectedTreeKey = ref('')
const expandedTreeKeys = ref([])
const selectedDomainName = ref('')
const treeSearchKeyword = ref('')

// 关系弹窗
const showRelationModal = ref(false)
const editingRelation = ref(null)
const relationForm = ref({
  from_class_name: '',
  to_class_name: '',
  relation_type: 'has_many',
  description: ''
})
const savingRelation = ref(false)

// AI 生成
const showGenerateModal = ref(false)
const generateIndustryName = ref('')
const generating = ref(false)
const generateTaskId = ref(null)
const generateStep = ref('')
const generateProgress = ref(0)
let generatePollTimer = null

// 域名称列表（包含手动创建的空域 + 对象中的域名）
const domainNames = ref([])

// ═══════════════════════════════════════════
// Computed
// ═══════════════════════════════════════════

const selectedIndustry = computed(() =>
  industries.value.find(i => sameResourceId(i.id, selectedIndustryId.value))
)

const selectedObject = computed(() =>
  modelObjects.value.find(o => sameResourceId(o.id, selectedObjectId.value))
)

const selectedRelation = computed(() =>
  relationships.value.find(r => sameResourceId(r.id, selectedRelationId.value))
)

const selectedProperty = computed(() =>
  properties.value.find(p => sameResourceId(p.id, selectedPropertyId.value))
)

const selectedRelationGroup = computed(() => {
  const key = selectedRelationGroupKey.value
  if (!key) return null
  const relations = relationships.value.filter(rel => (
    getRelationLabel(rel.relation_type).toLowerCase() === key
  ))
  const objectNames = new Set(relations.flatMap(rel => [
    rel.from_class_name,
    rel.to_class_name,
  ]))
  return {
    key,
    label: selectedRelationGroupLabel.value || key,
    relationshipCount: relations.length,
    objectCount: objectNames.size,
  }
})

const graphData = computed(() => ({
  classes: modelObjects.value.map(obj => ({
    ...obj,
    domain: obj.domain_name || '未分域',
    attributes: Array.isArray(obj.properties) ? obj.properties : [],
  })),
  relationships: relationships.value.map(rel => ({
    ...rel,
    relationship_key: String(rel.id),
    from_class: rel.from_class_name,
    to_class: rel.to_class_name,
    edge_name: rel.relation_type || '关系',
    edge_alias: getRelationLabel(rel.relation_type),
    cardinality: getRelationLabel(rel.relation_type),
  })),
  domains: domainNames.value.map((name, index) => ({
    id: name,
    name,
    color: colorOptions[index % colorOptions.length],
  })),
}))

const objectTreeData = computed(() => {
  const objectTree = buildOntologyObjectTree(
    { domains: graphData.value.domains },
    graphData.value.classes,
  )
  const knownDomains = new Set(objectTree.map(node => node.domainKey))
  const emptyDomainNodes = domainNames.value
    .filter(name => name && name !== '未分域' && !knownDomains.has(name))
    .map(name => ({
      key: `domain-${name}`,
      title: name,
      kind: '业务域',
      summary: t('0 个对象'),
      nodeType: 'ontology-domain',
      domainKey: name,
      domainColor: graphDomainColor(name),
      payload: {
        domain_key: name,
        name,
        color: graphDomainColor(name),
        object_count: 0,
        objects: [],
      },
      children: [],
    }))
  return [...objectTree, ...emptyDomainNodes]
})

const objectTreeRoot = computed(() => ({
  key: 'objects-current',
  title: t('对象模型'),
  kind: '对象集合',
  summary: t('{0} 个业务域 · {1} 个对象', [domainNames.value.length, modelObjects.value.length]),
  nodeType: 'model-object-root',
  payload: { industry_id: selectedIndustryId.value },
  children: objectTreeData.value,
}))

const relationTreeData = computed(() => {
  const treeRelations = relationships.value.map(rel => ({
    ...rel,
    relationship_key: String(rel.id),
    relation_key: String(rel.id),
    from_class: rel.from_class_name,
    to_class: rel.to_class_name,
    from_alias: getObjectAlias(rel.from_class_name),
    to_alias: getObjectAlias(rel.to_class_name),
    edge_name: rel.relation_type || '关系',
    edge_alias: getRelationLabel(rel.relation_type),
  }))
  const [root] = buildOntologyRelationTree(treeRelations)
  return [{
    key: 'relations-current',
    title: t('关系模型'),
    kind: t('关系集合'),
    summary: t('{0} 条关系', [relationships.value.length]),
    nodeType: 'model-relation-root',
    payload: { industry_id: selectedIndustryId.value },
    children: root?.children || [],
  }]
})

const modelLibraryTreeData = computed(() => industries.value.map(industry => {
  const isSelected = sameResourceId(industry.id, selectedIndustryId.value)
  return {
    key: `industry-${industry.id}`,
    title: industry.name,
    subtitle: industry.description || '',
    kind: t('行业'),
    summary: isSelected
      ? t('{0} 个业务域 · {1} 个对象 · {2} 条关系', [domainNames.value.length, modelObjects.value.length, relationships.value.length])
      : '',
    nodeType: 'model-industry',
    industryId: industry.id,
    payload: industry,
    children: isSelected ? [objectTreeRoot.value, ...relationTreeData.value] : [],
  }
}))

const visibleTreeData = computed(() => filterTreeNodes(
  modelLibraryTreeData.value,
  treeSearchKeyword.value,
))

const selectedTreeKeys = computed(() => (
  selectedTreeKey.value ? [selectedTreeKey.value] : []
))

const selectedDomain = computed(() => {
  if (!selectedDomainName.value) return null
  const objects = modelObjects.value.filter(item => (
    (item.domain_name || '未分域') === selectedDomainName.value
  ))
  return {
    name: selectedDomainName.value,
    objectCount: objects.length,
    propertyCount: objects.reduce((count, item) => count + (item.properties?.length || 0), 0),
  }
})

const modelPropertyCount = computed(() => modelObjects.value.reduce(
  (count, item) => count + (Array.isArray(item.properties) ? item.properties.length : 0),
  0,
))

const graphDomainColor = (domainKey) => {
  const index = domainNames.value.findIndex(name => name === domainKey)
  return colorOptions[(index < 0 ? 0 : index) % colorOptions.length]
}

const graphDomainName = (domainKey) => domainKey || t('未分域')

const highlightedObjectName = computed(() => selectedObject.value?.class_name || '')
const highlightedRelationId = computed(() => selectedRelation.value?.id || '')

const objectOptions = computed(() =>
  modelObjects.value.map(o => ({
    label: `${o.class_alias || o.class_name} (${o.class_name})`,
    value: o.class_name
  }))
)

const domainNameOptions = computed(() =>
  domainNames.value
    .filter(d => d && d !== '未分域')
    .map(d => ({ label: d, value: d }))
)

const colorOptions = [
  '#6366f1', '#10b981', '#f59e0b', '#ef4444',
  '#8b5cf6', '#06b6d4', '#ec4899', '#14b8a6',
  '#f97316', '#84cc16'
]

const typeOptions = [
  'varchar', 'text', 'int', 'bigint', 'double', 'decimal',
  'timestamp', 'date', 'boolean'
]

const relationTypeOptions = [
  { label: t('一对多 (has_many)'), value: 'has_many' },
  { label: t('一对一 (has_one)'), value: 'has_one' },
  { label: t('多对一 (belongs_to)'), value: 'belongs_to' }
]

// ═══════════════════════════════════════════
// Data fetching
// ═══════════════════════════════════════════

async function fetchIndustries() {
  industryLoading.value = true
  try {
    const res = await api.modelLibrary.listIndustries()
    // 响应拦截器已解包 BaseResponse.data
    industries.value = Array.isArray(res) ? res : []
  } catch (e) {
    message.error(t('获取行业列表失败'))
  } finally {
    industryLoading.value = false
  }
}

function sameResourceId(left, right) {
  return left !== null
    && left !== undefined
    && right !== null
    && right !== undefined
    && String(left) === String(right)
}

async function fetchGraphSnapshot() {
  if (!selectedIndustryId.value) return
  const industryId = selectedIndustryId.value
  const requestId = ++graphSnapshotRequestId
  const previousClassNames = modelObjects.value.map(item => item.class_name)
  objectsLoading.value = true
  relationshipsLoading.value = true
  try {
    const snapshot = await api.modelLibrary.getGraph(industryId)
    if (requestId !== graphSnapshotRequestId || !sameResourceId(industryId, selectedIndustryId.value)) return

    modelObjects.value = Array.isArray(snapshot?.objects) ? snapshot.objects : []
    relationships.value = Array.isArray(snapshot?.relationships) ? snapshot.relationships : []
    const snapshotDomains = Array.isArray(snapshot?.domains) ? snapshot.domains : []
    // 业务域没有独立持久化表；保留当前会话中刚创建、尚未挂载对象的空域。
    const manualDomains = domainNames.value.filter(name => (
      name && name !== '未分域' && !snapshotDomains.includes(name)
    ))
    domainNames.value = [...snapshotDomains, ...manualDomains]

    const currentObject = modelObjects.value.find(item => sameResourceId(item.id, selectedObjectId.value))
    if (selectedObjectId.value && !currentObject) {
      selectedObjectId.value = null
      selectedPropertyId.value = null
      properties.value = []
      detailSelection.value = 'empty'
      selectedTreeKey.value = ''
    } else {
      properties.value = Array.isArray(currentObject?.properties) ? currentObject.properties : []
      if (selectedPropertyId.value && !properties.value.some(item => sameResourceId(item.id, selectedPropertyId.value))) {
        selectedPropertyId.value = null
        detailSelection.value = currentObject ? 'object' : 'empty'
        selectedTreeKey.value = currentObject ? `object-${currentObject.class_name}` : ''
      } else if (selectedPropertyId.value) {
        const currentProperty = properties.value.find(item => sameResourceId(item.id, selectedPropertyId.value))
        selectedTreeKey.value = currentProperty
          ? `attribute-${currentObject.class_name}-${currentProperty.name}`
          : ''
      } else if (currentObject && detailSelection.value === 'object') {
        selectedTreeKey.value = `object-${currentObject.class_name}`
      }
    }

    if (selectedRelationId.value && !relationships.value.some(item => sameResourceId(item.id, selectedRelationId.value))) {
      selectedRelationId.value = null
      detailSelection.value = 'empty'
      selectedTreeKey.value = ''
    } else if (selectedRelationId.value && detailSelection.value === 'relation') {
      selectedTreeKey.value = `relation-${selectedRelationId.value}`
    }
    if (selectedRelationGroupKey.value && !relationships.value.some(item => (
      getRelationLabel(item.relation_type).toLowerCase() === selectedRelationGroupKey.value
    ))) {
      selectedRelationGroupKey.value = ''
      selectedRelationGroupLabel.value = ''
      if (detailSelection.value === 'relation-group') {
        detailSelection.value = 'empty'
        selectedTreeKey.value = ''
      }
    }
    if (selectedDomainName.value && !domainNames.value.includes(selectedDomainName.value)) {
      selectedDomainName.value = ''
      if (detailSelection.value === 'domain') detailSelection.value = 'empty'
      selectedTreeKey.value = ''
    } else if (selectedDomainName.value && detailSelection.value === 'domain') {
      selectedTreeKey.value = `domain-${selectedDomainName.value}`
    }
    const industryKey = `industry-${industryId}`
    expandedTreeKeys.value = [...new Set([
      ...expandedTreeKeys.value,
      industryKey,
      'objects-current',
      ...objectTreeData.value.map(node => node.key),
    ])]
    await syncWorkbenchGraphLayout(previousClassNames)
  } catch (e) {
    if (requestId === graphSnapshotRequestId) message.error(t('获取模型库图谱失败'))
  } finally {
    if (requestId === graphSnapshotRequestId) {
      objectsLoading.value = false
      relationshipsLoading.value = false
    }
  }
}

function resolveTreeNode(node) {
  return node?.dataRef || node || {}
}

function filterTreeNodes(nodes = [], keyword = '') {
  const normalizedKeyword = String(keyword || '').trim().toLowerCase()
  if (!normalizedKeyword) return nodes
  return nodes.map(rawNode => {
    const node = resolveTreeNode(rawNode)
    const children = filterTreeNodes(node.children || [], normalizedKeyword)
    const searchableText = [node.title, node.subtitle, node.kind, node.summary]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    if (!searchableText.includes(normalizedKeyword) && !children.length) return null
    return { ...node, children }
  }).filter(Boolean)
}

function getTreeNodeType(node) {
  return resolveTreeNode(node).nodeType || ''
}

function getTreeNodeTitle(node) {
  return resolveTreeNode(node).title || t('未命名资源')
}

function getTreeNodeSubtitle(node) {
  return resolveTreeNode(node).subtitle || ''
}

function getTreeNodeSummary(node) {
  return resolveTreeNode(node).summary || ''
}

function getTreeNodeLevelLabel(node) {
  return {
    'model-industry': t('行业'),
    'model-object-root': t('对象树'),
    'ontology-domain': t('业务域'),
    'ontology-object': t('对象'),
    'ontology-attribute': t('属性'),
    'model-relation-root': t('关系树'),
    'ontology-relation-group': t('关系类型'),
    'ontology-relation': t('关系'),
  }[getTreeNodeType(node)] || ''
}

function isSelectedIndustryNode(node) {
  return sameResourceId(resolveTreeNode(node).industryId, selectedIndustryId.value)
}

function isIndustryGroupExpanded(node) {
  return expandedTreeKeys.value.includes(String(resolveTreeNode(node).key || ''))
}

function getIndustryGroupMeta(node) {
  const industry = resolveTreeNode(node)
  if (!isSelectedIndustryNode(industry)) return industry.subtitle || t('行业模型')
  return t('行业模型 · {0} 个业务域 · {1} 个对象 · {2} 条关系', [domainNames.value.length, modelObjects.value.length, relationships.value.length])
}

function expandAllVisibleTreeNodes() {
  const expanded = new Set()
  const collect = (nodes = []) => {
    for (const node of nodes) {
      if (node.children?.length) {
        expanded.add(node.key)
        collect(node.children)
      }
    }
  }
  collect(visibleTreeData.value)
  expandedTreeKeys.value = [...expanded]
}

function findTreeNodePath(nodes, key, parentPath = []) {
  for (const rawNode of nodes || []) {
    const node = resolveTreeNode(rawNode)
    const path = [...parentPath, node]
    if (String(node.key) === String(key)) return path
    const childPath = findTreeNodePath(node.children, key, path)
    if (childPath) return childPath
  }
  return null
}

function selectTreeKey(key) {
  if (!key) return
  selectedTreeKey.value = key
  const path = findTreeNodePath(modelLibraryTreeData.value, key)
  if (!path) return
  const expanded = new Set(expandedTreeKeys.value)
  path.slice(0, -1).forEach(node => expanded.add(node.key))
  expandedTreeKeys.value = [...expanded]
}

function handleTreeSelect(keys, info) {
  const key = String(keys?.[0] || '')
  if (!key) return
  const eventNode = resolveTreeNode(info?.node)
  const directNode = eventNode?.nodeType && String(eventNode.key || '') === key
    ? eventNode
    : null
  const node = directNode || findTreeNodePath(modelLibraryTreeData.value, key)?.at(-1)
  if (!node) return
  selectModelTreeNode(node, { focusGraph: true })
}

function handleTreeExpand(keys) {
  const industryKey = selectedIndustryId.value ? `industry-${selectedIndustryId.value}` : ''
  expandedTreeKeys.value = [
    industryKey,
    ...(Array.isArray(keys) ? keys.map(String) : []),
  ].filter(Boolean)
}

function toggleIndustryGroup(rawNode) {
  const node = resolveTreeNode(rawNode)
  if (!sameResourceId(node.industryId, selectedIndustryId.value)) {
    selectedIndustryId.value = node.industryId
    return
  }
  const key = String(node.key || '')
  if (!key) return
  const expanded = new Set(expandedTreeKeys.value.map(String))
  if (expanded.has(key)) expanded.delete(key)
  else expanded.add(key)
  expandedTreeKeys.value = [...expanded]
}

function selectModelTreeNode(rawNode, options = {}) {
  const node = resolveTreeNode(rawNode)
  if (node.nodeType === 'model-industry') {
    if (!sameResourceId(node.industryId, selectedIndustryId.value)) {
      selectedIndustryId.value = node.industryId
      return
    }
    selectedObjectId.value = null
    selectedRelationId.value = null
    selectedPropertyId.value = null
    selectedRelationGroupKey.value = ''
    selectedRelationGroupLabel.value = ''
    selectedDomainName.value = ''
    properties.value = []
    detailSelection.value = 'industry'
    graphEditTool.value = 'select'
    selectTreeKey(node.key)
    return
  }
  if (node.nodeType === 'ontology-domain') {
    selectedDomainName.value = node.domainKey || node.payload?.domain_key || node.title || ''
    selectedObjectId.value = null
    selectedRelationId.value = null
    selectedPropertyId.value = null
    selectedRelationGroupKey.value = ''
    selectedRelationGroupLabel.value = ''
    properties.value = []
    detailSelection.value = 'domain'
    graphEditTool.value = 'select'
    selectTreeKey(node.key)
    return
  }
  if (node.nodeType === 'model-object-root') {
    selectedDomainName.value = ''
    selectedObjectId.value = null
    selectedRelationId.value = null
    selectedPropertyId.value = null
    selectedRelationGroupKey.value = ''
    selectedRelationGroupLabel.value = ''
    properties.value = []
    detailSelection.value = 'object-root'
    graphEditTool.value = 'select'
    selectTreeKey(node.key)
    return
  }
  if (node.nodeType === 'ontology-object') {
    selectObject(node.payload, { treeKey: node.key, focusGraph: options.focusGraph })
    return
  }
  if (node.nodeType === 'ontology-attribute') {
    selectProperty(node.payload, node.className, { treeKey: node.key, focusGraph: options.focusGraph })
    return
  }
  if (node.nodeType === 'model-relation-root') {
    selectedDomainName.value = ''
    selectedObjectId.value = null
    selectedRelationId.value = null
    selectedPropertyId.value = null
    selectedRelationGroupKey.value = ''
    selectedRelationGroupLabel.value = ''
    properties.value = []
    detailSelection.value = 'relation-root'
    graphEditTool.value = 'select'
    selectTreeKey(node.key)
    return
  }
  if (node.nodeType === 'ontology-relation-group') {
    selectedDomainName.value = ''
    selectedObjectId.value = null
    selectedRelationId.value = null
    selectedPropertyId.value = null
    selectedRelationGroupKey.value = String(node.relationGroupKey || '').trim()
    selectedRelationGroupLabel.value = node.title || selectedRelationGroupKey.value
    properties.value = []
    detailSelection.value = 'relation-group'
    graphEditTool.value = 'select'
    selectTreeKey(node.key)
    return
  }
  if (node.nodeType === 'ontology-relation') {
    selectRelation(node.payload, { treeKey: node.key, focusGraph: options.focusGraph })
  }
}

function selectObject(obj, options = {}) {
  if (!obj) return
  selectedObjectId.value = obj.id
  properties.value = Array.isArray(obj.properties) ? obj.properties : []
  selectedRelationId.value = null
  selectedPropertyId.value = null
  selectedRelationGroupKey.value = ''
  selectedRelationGroupLabel.value = ''
  selectedDomainName.value = ''
  detailSelection.value = 'object'
  graphEditTool.value = 'select'
  selectTreeKey(options.treeKey || `object-${obj.class_name}`)
  if (options.focusGraph) {
    nextTick(() => graphRef.value?.navigateToNode?.(obj.class_name))
  }
}

function selectRelation(rel, options = {}) {
  if (!rel) return
  selectedRelationId.value = rel.id
  selectedObjectId.value = null
  selectedPropertyId.value = null
  selectedRelationGroupKey.value = ''
  selectedRelationGroupLabel.value = ''
  selectedDomainName.value = ''
  properties.value = []
  detailSelection.value = 'relation'
  graphEditTool.value = 'select'
  selectTreeKey(options.treeKey || `relation-${rel.id}`)
  if (options.focusGraph) {
    nextTick(() => graphRef.value?.navigateToRelation?.(String(rel.id)))
  }
}

function selectProperty(prop, className = '', options = {}) {
  if (!prop) return
  const owner = modelObjects.value.find(item => (
    sameResourceId(item.id, prop.model_object_id) || item.class_name === className
  ))
  if (owner) {
    selectedObjectId.value = owner.id
    properties.value = Array.isArray(owner.properties) ? owner.properties : []
  }
  selectedPropertyId.value = prop.id
  selectedRelationId.value = null
  selectedRelationGroupKey.value = ''
  selectedRelationGroupLabel.value = ''
  selectedDomainName.value = ''
  detailSelection.value = 'property'
  graphEditTool.value = 'select'
  selectTreeKey(options.treeKey || `attribute-${owner?.class_name || className}-${prop.name}`)
  if (options.focusGraph && (owner?.class_name || className)) {
    nextTick(() => graphRef.value?.navigateToNode?.(owner?.class_name || className))
  }
}

function handleGraphNodeClick(node) {
  const object = modelObjects.value.find(item => item.class_name === node?.class_name)
  if (object) selectObject(object)
}

function handleGraphRelationClick(relation) {
  const modelRelation = relationships.value.find(item => (
    String(item.id) === String(relation?.id)
    || (
      item.from_class_name === relation?.from_class
      && item.to_class_name === relation?.to_class
    )
  ))
  if (modelRelation) selectRelation(modelRelation)
}

function clearGraphSelection() {
  selectedObjectId.value = null
  selectedRelationId.value = null
  selectedPropertyId.value = null
  selectedRelationGroupKey.value = ''
  selectedRelationGroupLabel.value = ''
  selectedDomainName.value = ''
  properties.value = []
  graphLinkSourceId.value = ''
  selectedTreeKey.value = selectedIndustryId.value ? `industry-${selectedIndustryId.value}` : ''
  detailSelection.value = selectedIndustryId.value ? 'industry' : 'empty'
}

function handleGraphCanvasAddNode() {
  if (!selectedIndustryId.value) {
    message.info(t('请先选择行业'))
    graphEditTool.value = 'select'
    return
  }
  openAddObject('')
  graphEditTool.value = 'select'
}

function handleGraphAddLink(link) {
  if (link?.from && link?.to) {
    openAddRelation({ from_class_name: link.from, to_class_name: link.to })
    graphLinkSourceId.value = ''
    graphEditTool.value = 'select'
    return
  }

  const id = link?.id || link?.node?.class_name || ''
  if (!id) return
  if (!graphLinkSourceId.value) {
    graphLinkSourceId.value = id
    message.info(t('已选择关系起点，请点击另一个对象'))
    return
  }
  if (graphLinkSourceId.value === id) {
    graphLinkSourceId.value = ''
    return
  }
  openAddRelation({ from_class_name: graphLinkSourceId.value, to_class_name: id })
  graphLinkSourceId.value = ''
  graphEditTool.value = 'select'
}

function handleGraphDeleteClick(payload) {
  if (payload?.type === 'node') {
    const object = modelObjects.value.find(item => item.class_name === payload.target?.class_name)
    if (object) deleteObject(object)
    return
  }
  if (payload?.type === 'link') {
    const relation = relationships.value.find(item => (
      String(item.id) === String(payload.target?.id)
      || (
        item.from_class_name === payload.target?.from_class
        && item.to_class_name === payload.target?.to_class
      )
    ))
    if (relation) deleteRelation(relation)
  }
}

function handleGraphEditToolChange(tool) {
  graphEditTool.value = tool === 'addNode' ? 'addNode' : tool
  if (graphEditTool.value !== 'addLink') graphLinkSourceId.value = ''
}

function hasSameGraphClasses(previousClassNames = [], currentClassNames = []) {
  const previous = new Set(previousClassNames.filter(Boolean).map(String))
  const current = new Set(currentClassNames.filter(Boolean).map(String))
  return previous.size === current.size && [...current].every(name => previous.has(name))
}

async function syncWorkbenchGraphLayout(previousClassNames = []) {
  await nextTick()
  const currentClassNames = modelObjects.value.map(item => item.class_name).filter(Boolean)
  if (!currentClassNames.length || hasSameGraphClasses(previousClassNames, currentClassNames)) return
  await graphRef.value?.relayout?.({ force: false })
}

async function handleGraphRelayout() {
  await graphRef.value?.relayout?.({ force: true })
  message.success(t('已重新计算关系图谱布局'))
}

// ═══════════════════════════════════════════
// 行业 CRUD
// ═══════════════════════════════════════════

function openAddIndustry() {
  editingIndustry.value = null
  industryForm.value = { name: '', description: '' }
  showIndustryModal.value = true
}

function openEditIndustry(industry) {
  editingIndustry.value = industry
  industryForm.value = {
    name: industry.name,
    description: industry.description || '',
  }
  showIndustryModal.value = true
}

async function saveIndustry() {
  if (!industryForm.value.name.trim()) {
    message.warning(t('请输入行业名称'))
    return
  }
  savingIndustry.value = true
  try {
    if (editingIndustry.value) {
      await api.modelLibrary.updateIndustry(editingIndustry.value.id, industryForm.value)
      message.success(t('行业已更新'))
    } else {
      await api.modelLibrary.createIndustry(industryForm.value)
      message.success(t('行业已创建'))
    }
    showIndustryModal.value = false
    await fetchIndustries()
  } catch (e) {
    message.error(t('保存失败'))
  } finally {
    savingIndustry.value = false
  }
}

async function deleteIndustry(industry) {
  Modal.confirm({
    title: t('删除行业'),
    content: t('确定要删除行业「{0}」吗？将同时删除该行业下的所有对象、属性和关系。', [industry.name]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: async () => {
      try {
        await api.modelLibrary.deleteIndustry(industry.id)
        message.success(t('已删除'))
        if (sameResourceId(selectedIndustryId.value, industry.id)) {
          selectedIndustryId.value = null
          selectedObjectId.value = null
          modelObjects.value = []
          properties.value = []
          relationships.value = []
          selectedTreeKey.value = ''
          selectedDomainName.value = ''
          detailSelection.value = 'empty'
        }
        await fetchIndustries()
      } catch (e) {
        message.error(t('删除失败'))
      }
    }
  })
}

// ═══════════════════════════════════════════
// 域 CRUD
// ═══════════════════════════════════════════

function openAddDomain() {
  editingDomain.value = null
  domainForm.value = { name: '', originalName: '' }
  showDomainModal.value = true
}

function openEditDomain(domainName) {
  editingDomain.value = domainName
  domainForm.value = { name: domainName, originalName: domainName }
  showDomainModal.value = true
}

async function saveDomain() {
  if (!domainForm.value.name.trim()) {
    message.warning(t('请输入域名称'))
    return
  }
  savingDomain.value = true
  try {
    const newName = domainForm.value.name
    if (editingDomain.value) {
      // 重命名：更新该域下所有对象的 domain_name
      await api.modelLibrary.renameDomain(
        selectedIndustryId.value,
        editingDomain.value,
        newName
      )
      // 更新本地域名列表
      const idx = domainNames.value.indexOf(editingDomain.value)
      if (idx >= 0) domainNames.value[idx] = newName
      if (selectedDomainName.value === editingDomain.value) {
        selectedDomainName.value = newName
        selectedTreeKey.value = `domain-${newName}`
      }
      message.success(t('域已重命名'))
    } else {
      // 新增空域
      if (!domainNames.value.includes(newName)) {
        domainNames.value.push(newName)
      }
      message.success(t('域已创建'))
    }
    showDomainModal.value = false
    await fetchGraphSnapshot()
  } catch (e) {
    message.error(t('保存失败'))
  } finally {
    savingDomain.value = false
  }
}

async function deleteDomain(domainName) {
  const count = modelObjects.value.filter(o => o.domain_name === domainName).length
  if (count > 0) {
    message.warning(t('该域下还有 {0} 个对象，请先删除或移走它们', [count]))
    return
  }
  // 从本地列表中移除
  domainNames.value = domainNames.value.filter(d => d !== domainName)
  if (selectedDomainName.value === domainName) {
    selectedDomainName.value = ''
    selectedTreeKey.value = ''
    detailSelection.value = 'empty'
  }
  message.success(t('域已删除'))
}

// ═══════════════════════════════════════════
// 对象 CRUD
// ═══════════════════════════════════════════

function openAddObject(domainName) {
  editingObject.value = null
  objectForm.value = {
    domain_name: domainName || '',
    class_name: '',
    class_alias: '',
    nickname: '',
    description: ''
  }
  showObjectModal.value = true
}

function openAddObjectForDomain(node) {
  const treeNode = resolveTreeNode(node)
  openAddObject(treeNode.domainKey || treeNode.payload?.domain_key || '')
}

function openEditObject(obj) {
  editingObject.value = obj
  objectForm.value = {
    domain_name: obj.domain_name || '',
    class_name: obj.class_name || '',
    class_alias: obj.class_alias || '',
    nickname: obj.nickname || '',
    description: obj.description || ''
  }
  showObjectModal.value = true
}

async function saveObject() {
  if (!objectForm.value.class_name.trim()) {
    message.warning(t('请输入对象类名'))
    return
  }
  if (!objectForm.value.class_alias.trim()) {
    message.warning(t('请输入对象中文名'))
    return
  }
  savingObject.value = true
  try {
    const payload = {
      ...objectForm.value,
      industry_id: selectedIndustryId.value
    }
    if (editingObject.value) {
      await api.modelLibrary.updateObject(editingObject.value.id, payload)
      message.success(t('对象已更新'))
    } else {
      await api.modelLibrary.createObject(payload)
      message.success(t('对象已创建'))
    }
    showObjectModal.value = false
    await fetchGraphSnapshot()
  } catch (e) {
    message.error(t('保存失败'))
  } finally {
    savingObject.value = false
  }
}

async function deleteObject(obj) {
  Modal.confirm({
    title: t('删除对象'),
    content: t('确定要删除「{0}」吗？将同时删除其所有属性。', [obj.class_alias || obj.class_name]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: async () => {
      try {
        await api.modelLibrary.deleteObject(obj.id)
        message.success(t('已删除'))
        if (sameResourceId(selectedObjectId.value, obj.id)) {
          selectedObjectId.value = null
          properties.value = []
          selectedPropertyId.value = null
          detailSelection.value = 'empty'
          selectedTreeKey.value = ''
        }
        await fetchGraphSnapshot()
      } catch (e) {
        message.error(t('删除失败'))
      }
    }
  })
}

// ═══════════════════════════════════════════
// 属性 CRUD
// ═══════════════════════════════════════════

function openAddProperty() {
  editingProperty.value = null
  propertyForm.value = {
    name: '',
    alias: '',
    type: 'varchar',
    description: '',
    primary_key: false,
    required: false,
  }
  showPropertyModal.value = true
}

function openEditProperty(prop) {
  editingProperty.value = prop
  propertyForm.value = {
    name: prop.name || '',
    alias: prop.alias || '',
    type: prop.type || 'varchar',
    description: prop.description || '',
    primary_key: Boolean(prop.primary_key),
    required: Boolean(prop.required),
  }
  showPropertyModal.value = true
}

async function saveProperty() {
  if (!propertyForm.value.name.trim()) {
    message.warning(t('请输入属性名'))
    return
  }
  savingProperty.value = true
  try {
    const payload = {
      name: propertyForm.value.name,
      alias: propertyForm.value.alias,
      type: propertyForm.value.type,
      description: propertyForm.value.description,
      primary_key: Boolean(propertyForm.value.primary_key),
      required: Boolean(propertyForm.value.required),
      model_object_id: selectedObjectId.value
    }
    if (editingProperty.value) {
      await api.modelLibrary.updateProperty(editingProperty.value.id, payload)
      message.success(t('属性已更新'))
    } else {
      await api.modelLibrary.createProperty(payload)
      message.success(t('属性已创建'))
    }
    showPropertyModal.value = false
    await fetchGraphSnapshot()
  } catch (e) {
    message.error(t('保存失败'))
  } finally {
    savingProperty.value = false
  }
}

async function deleteProperty(prop) {
  Modal.confirm({
    title: t('删除属性'),
    content: t('确定要删除属性「{0}」吗？', [prop.alias || prop.name]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: async () => {
      try {
        await api.modelLibrary.deleteProperty(prop.id)
        message.success(t('已删除'))
        if (sameResourceId(selectedPropertyId.value, prop.id)) {
          selectedPropertyId.value = null
          detailSelection.value = selectedObject.value ? 'object' : 'empty'
          selectedTreeKey.value = selectedObject.value
            ? `object-${selectedObject.value.class_name}`
            : ''
        }
        await fetchGraphSnapshot()
      } catch (e) {
        message.error(t('删除失败'))
      }
    }
  })
}

// ═══════════════════════════════════════════
// 关系 CRUD
// ═══════════════════════════════════════════

function openAddRelation(initial = {}) {
  editingRelation.value = null
  relationForm.value = {
    from_class_name: initial.from_class_name || '',
    to_class_name: initial.to_class_name || '',
    relation_type: 'has_many',
    description: ''
  }
  showRelationModal.value = true
}

function openEditRelation(rel) {
  editingRelation.value = rel
  relationForm.value = {
    from_class_name: rel.from_class_name || '',
    to_class_name: rel.to_class_name || '',
    relation_type: rel.relation_type || 'has_many',
    description: rel.description || ''
  }
  showRelationModal.value = true
}

async function saveRelation() {
  if (!relationForm.value.from_class_name || !relationForm.value.to_class_name) {
    message.warning(t('请选择源和目标对象'))
    return
  }
  if (relationForm.value.from_class_name === relationForm.value.to_class_name) {
    message.warning(t('源和目标不能相同'))
    return
  }
  savingRelation.value = true
  try {
    const payload = {
      ...relationForm.value,
      industry_id: selectedIndustryId.value
    }
    if (editingRelation.value) {
      await api.modelLibrary.updateRelation(editingRelation.value.id, payload)
      message.success(t('关系已更新'))
    } else {
      await api.modelLibrary.createRelation(payload)
      message.success(t('关系已创建'))
    }
    showRelationModal.value = false
    await fetchGraphSnapshot()
  } catch (e) {
    message.error(t('保存失败'))
  } finally {
    savingRelation.value = false
  }
}

async function deleteRelation(rel) {
  confirmImpactDelete({
    title: t('删除关系'),
    subject: t('关系「{0} → {1}」', [rel.from_class_name, rel.to_class_name]),
    impacts: MODEL_LIBRARY_RELATION_DELETE_IMPACTS,
    onOk: async () => {
      try {
        await api.modelLibrary.deleteRelation(rel.id)
        message.success(t('已删除'))
        if (sameResourceId(selectedRelationId.value, rel.id)) {
          selectedRelationId.value = null
          detailSelection.value = 'empty'
          selectedTreeKey.value = ''
        }
        await fetchGraphSnapshot()
      } catch (e) {
        message.error(t('删除失败'))
        throw e
      }
    },
  })
}

function getObjectAlias(className) {
  const obj = modelObjects.value.find(o => o.class_name === className)
  return obj?.class_alias || className
}

function getRelationLabel(type) {
  const map = { has_many: '1:N', has_one: '1:1', belongs_to: 'N:1' }
  return map[type] || type
}

// ═══════════════════════════════════════════
// AI 一键生成
// ═══════════════════════════════════════════

function openGenerateModal() {
  generateIndustryName.value = ''
  generateStep.value = ''
  generateProgress.value = 0
  generateTaskId.value = null
  generating.value = false
  showGenerateModal.value = true
}

async function startGenerate() {
  const name = generateIndustryName.value.trim()
  if (!name) {
    message.warning(t('请输入行业名称'))
    return
  }
  generating.value = true
  generateStep.value = t('正在提交...')
  try {
    const res = await api.modelLibrary.generate(name)
    // 响应拦截器已解包 BaseResponse.data
    const taskId = res?.task_id
    if (!taskId) {
      message.error(t('生成任务创建失败'))
      generating.value = false
      return
    }
    generateTaskId.value = taskId
    generateStep.value = res.step || t('准备中...')
    generateProgress.value = 0
    startGeneratePolling()
  } catch (e) {
    message.error(e.message || t('生成请求失败'))
    generating.value = false
  }
}

function startGeneratePolling() {
  if (generatePollTimer) clearInterval(generatePollTimer)
  generatePollTimer = setInterval(async () => {
    try {
      const res = await api.modelLibrary.getGenerateStatus(generateTaskId.value)
      // 响应拦截器已解包 BaseResponse.data
      const data = res && typeof res === 'object' ? res : {}
      generateStep.value = data.step || t('处理中...')
      generateProgress.value = data.progress || 0

      if (data.status === 'completed') {
        clearInterval(generatePollTimer)
        generatePollTimer = null
        generating.value = false
        generateProgress.value = 100
        message.success(t('「{0}」行业模型库生成完成！', [generateIndustryName.value]))
        // 关闭弹窗，刷新列表，选中新行业
        showGenerateModal.value = false
        await fetchIndustries()
        // 如果有返回的 industry_id，自动选中
        const result = data.result
        if (result) {
          try {
            const parsed = typeof result === 'string' ? JSON.parse(result) : result
            if (parsed.industry_id) {
              selectedIndustryId.value = parsed.industry_id
            }
          } catch {}
        }
      } else if (data.status === 'failed') {
        clearInterval(generatePollTimer)
        generatePollTimer = null
        generating.value = false
        message.error(t('生成失败：{0}', [data.error || data.step || t('未知错误')]))
      }
    } catch {
      // 轮询错误不打断
    }
  }, 1500)
}

// 组件卸载时清理定时器
onBeforeUnmount(() => {
  if (generatePollTimer) clearInterval(generatePollTimer)
})

function cancelGenerate() {
  Modal.confirm({
    title: t('取消生成'),
    content: t('确定要取消 AI 生成吗？已生成的数据将被保留，但可能不完整。'),
    okText: t('确认取消'),
    cancelText: t('继续生成'),
    onOk: () => {
      if (generatePollTimer) clearInterval(generatePollTimer)
      generatePollTimer = null
      generating.value = false
      message.info(t('已取消生成'))
    }
  })
}

// ═══════════════════════════════════════════
// Watch
// ═══════════════════════════════════════════

watch(selectedIndustryId, async () => {
  selectedObjectId.value = null
  selectedRelationId.value = null
  selectedPropertyId.value = null
  selectedRelationGroupKey.value = ''
  selectedRelationGroupLabel.value = ''
  detailSelection.value = selectedIndustryId.value ? 'industry' : 'empty'
  graphEditTool.value = 'select'
  graphLinkSourceId.value = ''
  modelObjects.value = []
  relationships.value = []
  properties.value = []
  domainNames.value = []
  selectedTreeKey.value = selectedIndustryId.value ? `industry-${selectedIndustryId.value}` : ''
  expandedTreeKeys.value = selectedTreeKey.value ? [selectedTreeKey.value] : []
  selectedDomainName.value = ''
  await fetchGraphSnapshot()
})

// ═══════════════════════════════════════════
// Lifecycle
// ═══════════════════════════════════════════

onMounted(() => {
  authzStore.ensureLoaded().catch(() => {})
  fetchIndustries()
})

// Expose refresh for parent
defineExpose({ refresh: fetchIndustries })
</script>

<template>
  <div class="model-library-panel">
    <!-- ═══════════ 左栏：行业、对象、关系、属性导航 ═══════════ -->
    <div class="column column-navigator">
      <div class="column-header">
        <h3 class="column-title"> {{ $t('行业') }} </h3>
        <div
          v-if="canManageModelLibrary"
          class="column-header-actions"
        >
          <a-tooltip
            :title="$t('AI 一键生成行业模型库')"
            :mouse-enter-delay="0"
          >
            <a-button
              size="small"
              type="primary"
              ghost
              class="icon-btn"
              @click="openGenerateModal"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              ><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" /></svg>
            </a-button>
          </a-tooltip>
          <a-tooltip
            :title="$t('新增行业')"
            :mouse-enter-delay="0"
          >
            <a-button
              size="small"
              type="primary"
              class="icon-btn"
              @click="openAddIndustry"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              ><line
                x1="12"
                y1="5"
                x2="12"
                y2="19"
              /><line
                x1="5"
                y1="12"
                x2="19"
                y2="12"
              /></svg>
            </a-button>
          </a-tooltip>
        </div>
      </div>

      <!-- 行业作为对象树与关系树的根节点，整栏只有一棵资源树。 -->
      <div class="navigator-model-tree workbench-tree-panel">
        <div class="model-tree-toolbar">
          <a-input
            v-model:value="treeSearchKeyword"
            size="small"
            allow-clear
            :placeholder="$t('搜索行业、对象、关系或属性')"
            @change="expandAllVisibleTreeNodes"
          />
        </div>

        <div
          v-if="industryLoading"
          class="model-tree-loading"
        >
          <a-spin size="small" />
        </div>
        <div
          v-else
          class="model-library-resource-tree model-industry-group-list"
        >
          <section
            v-for="industry in visibleTreeData"
            :key="industry.key"
            class="model-industry-group"
            :class="{
              'is-expanded': isIndustryGroupExpanded(industry),
              'is-selected': isSelectedIndustryNode(industry),
              'is-selected-directly': selectedTreeKey === industry.key,
            }"
          >
            <div class="model-industry-group-header">
              <button
                type="button"
                class="model-industry-expand-button"
                :class="{ expanded: isIndustryGroupExpanded(industry) }"
                :aria-label="isIndustryGroupExpanded(industry) ? $t('收起行业 \u007b0\u007d', [industry.title]) : $t('展开行业 \u007b0\u007d', [industry.title])"
                :aria-expanded="isIndustryGroupExpanded(industry)"
                @click.stop="toggleIndustryGroup(industry)"
              >
                <RightOutlined class="model-industry-chevron" />
              </button>
              <button
                type="button"
                class="model-industry-identity"
                :title="industry.subtitle || industry.title"
                @click="selectModelTreeNode(industry)"
              >
                <span class="model-industry-icon">
                  <GlobalOutlined />
                </span>
                <span class="model-industry-copy">
                  <strong>{{ industry.title }}</strong>
                  <span>{{ getIndustryGroupMeta(industry) }}</span>
                </span>
              </button>
            </div>

            <div
              v-if="isIndustryGroupExpanded(industry)"
              class="model-industry-tree-body"
            >
              <div
                v-if="isSelectedIndustryNode(industry) && (objectsLoading || relationshipsLoading)"
                class="model-industry-tree-loading"
              >
                <a-spin size="small" />
              </div>
              <a-tree
                v-else-if="industry.children?.length"
                :tree-data="industry.children"
                :expanded-keys="expandedTreeKeys"
                :selected-keys="selectedTreeKeys"
                block-node
                @expand="handleTreeExpand"
                @select="handleTreeSelect"
              >
                <template #title="node">
                  <span
                    class="model-tree-node-title"
                    :class="`model-tree-node-title--${getTreeNodeType(node)}`"
                  >
                    <span class="model-tree-node-icon">
                      <FolderOpenOutlined v-if="getTreeNodeType(node) === 'ontology-domain'" />
                      <ApartmentOutlined v-else-if="['model-object-root', 'ontology-object'].includes(getTreeNodeType(node))" />
                      <FileTextOutlined v-else-if="getTreeNodeType(node) === 'ontology-attribute'" />
                      <BranchesOutlined v-else />
                    </span>
                    <span class="model-tree-node-label">
                      <span class="model-tree-main">
                        <span
                          v-if="getTreeNodeLevelLabel(node)"
                          class="model-tree-level-label"
                        >{{ getTreeNodeLevelLabel(node) }}</span>
                        <span class="model-tree-name">{{ getTreeNodeTitle(node) }}</span>
                        <em v-if="getTreeNodeSummary(node)">{{ getTreeNodeSummary(node) }}</em>
                      </span>
                      <a-tooltip
                        v-if="getTreeNodeSubtitle(node)"
                        placement="right"
                        :title="getTreeNodeSubtitle(node)"
                      >
                        <span class="model-tree-node-subtitle">{{ getTreeNodeSubtitle(node) }}</span>
                      </a-tooltip>
                    </span>
                    <span
                      v-if="canManageModelLibrary && ['model-object-root', 'ontology-domain', 'model-relation-root'].includes(getTreeNodeType(node))"
                      class="model-tree-node-actions"
                    >
                      <a-tooltip
                        v-if="getTreeNodeType(node) === 'model-object-root'"
                        :title="$t('新增业务域')"
                      >
                        <button
                          type="button"
                          class="model-tree-node-action"
                          :aria-label="$t('新增业务域')"
                          @click.stop="openAddDomain"
                        >
                          <FolderAddOutlined />
                        </button>
                      </a-tooltip>
                      <a-tooltip
                        v-else-if="getTreeNodeType(node) === 'ontology-domain'"
                        :title="$t('在此业务域新增对象')"
                      >
                        <button
                          type="button"
                          class="model-tree-node-action"
                          :aria-label="$t('新增对象')"
                          @click.stop="openAddObjectForDomain(node)"
                        >
                          <ApartmentOutlined />
                        </button>
                      </a-tooltip>
                      <a-tooltip
                        v-else-if="getTreeNodeType(node) === 'model-relation-root'"
                        :title="$t('新增关系')"
                      >
                        <button
                          type="button"
                          class="model-tree-node-action"
                          :aria-label="$t('新增关系')"
                          @click.stop="openAddRelation"
                        >
                          <BranchesOutlined />
                        </button>
                      </a-tooltip>
                    </span>
                  </span>
                </template>
              </a-tree>
              <div
                v-else
                class="model-industry-tree-empty"
              > {{ $t('暂无模型资源') }} </div>
            </div>
          </section>
          <a-empty
            v-if="!visibleTreeData.length"
            :description="treeSearchKeyword ? $t('未找到匹配资源') : $t('暂无行业，点击新增创建')"
            :image-style="{ height: '44px' }"
          />
        </div>
      </div>
    </div>

    <!-- ═══════════ 中栏：关系图谱（复用数治工作台） ═══════════ -->
    <div class="column column-canvas">
      <div class="canvas-header">
        <div>
          <h3 class="column-title">{{ selectedIndustry?.name || $t('模型关系图谱') }}</h3>
          <span class="canvas-subtitle">{{ $t('\u007b0\u007d 个对象 · \u007b1\u007d 条关系', [modelObjects.length, relationships.length]) }}</span>
        </div>
        <a-button
          v-if="selectedIndustryId"
          size="small"
          type="text"
          @click="handleGraphRelayout"
        > {{ $t('重新布局') }} </a-button>
      </div>
      <div
        v-if="selectedIndustryId"
        class="model-library-graph"
      >
        <WorkbenchRelationGraph
          ref="graphRef"
          :graph-data="graphData"
          :domains="graphData.domains"
          :highlighted-node-id="highlightedObjectName"
          :highlighted-relation-id="highlightedRelationId"
          :relation-domain-filter="detailSelection === 'domain' ? selectedDomainName : ''"
          :relation-group-filter="detailSelection === 'relation-group' ? selectedRelationGroupKey : ''"
          :get-domain-color="graphDomainColor"
          :get-domain-name="graphDomainName"
          :group-large-graphs-by-domain="true"
          :show-structure-focus-action="true"
          :structure-focus-label="$t('查看对象详情')"
          :can-edit="canManageModelLibrary"
          :edit-tool="graphEditTool"
          :link-source-id="graphLinkSourceId"
          @node-click="handleGraphNodeClick"
          @structure-focus="handleGraphNodeClick"
          @relation-click="handleGraphRelationClick"
          @canvas-click="handleGraphCanvasAddNode"
          @canvas-empty-click="clearGraphSelection"
          @add-link="handleGraphAddLink"
          @delete-target-click="handleGraphDeleteClick"
          @edit-tool-change="handleGraphEditToolChange"
          @relayout-request="handleGraphRelayout"
        />
      </div>
      <div
        v-else
        class="column-placeholder"
      > {{ $t('请先选择一个行业') }} </div>
    </div>

    <!-- ═══════════ 右栏：联动详情 ═══════════ -->
    <div class="column column-detail">
      <template v-if="detailSelection === 'industry' && selectedIndustry">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('行业') }}</span>
            <h3 class="detail-title">{{ selectedIndustry.name }}</h3>
            <code>{{ selectedIndustry.id }}</code>
          </div>
          <!-- 用户 2026-09-30：「删除行业」原先是内容区里一整条 `danger block` 大按钮（太占地方），
               挪到头部右上角与「编辑」并排（次级放在主按钮左侧）。 -->
          <div class="detail-header-actions">
            <a-button
              v-if="canManageModelLibrary"
              danger
              size="small"
              @click="deleteIndustry(selectedIndustry)"
            > {{ $t('删除') }} </a-button>
            <a-button
              v-if="canManageModelLibrary"
              type="primary"
              size="small"
              @click="openEditIndustry(selectedIndustry)"
            > {{ $t('编辑') }} </a-button>
          </div>
        </div>
        <div class="detail-content">
          <div class="detail-meta-grid">
            <div><span>{{ $t('业务域') }}</span><strong>{{ domainNames.length }}</strong></div>
            <div><span>{{ $t('对象数') }}</span><strong>{{ modelObjects.length }}</strong></div>
            <div><span>{{ $t('关系数') }}</span><strong>{{ relationships.length }}</strong></div>
          </div>
          <section class="detail-section">
            <div class="detail-section-head"><h4>{{ $t('行业说明') }}</h4></div>
            <p class="detail-description">{{ selectedIndustry.description || $t('暂无行业说明') }}</p>
          </section>
        </div>
      </template>

      <template v-else-if="detailSelection === 'domain' && selectedDomain">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('业务域') }}</span>
            <h3 class="detail-title">{{ selectedDomain.name }}</h3>
            <code>{{ selectedDomain.name }}</code>
          </div>
          <a-button
            v-if="canManageModelLibrary && selectedDomain.name !== '未分域'"
            type="primary"
            size="small"
            @click="openEditDomain(selectedDomain.name)"
          > {{ $t('编辑') }} </a-button>
        </div>
        <div class="detail-content">
          <div class="detail-meta-grid">
            <div><span>{{ $t('对象数') }}</span><strong>{{ selectedDomain.objectCount }}</strong></div>
            <div><span>{{ $t('属性数') }}</span><strong>{{ selectedDomain.propertyCount }}</strong></div>
          </div>
        </div>
      </template>

      <template v-else-if="detailSelection === 'object-root'">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('对象树') }}</span>
            <h3 class="detail-title">{{ $t('对象模型') }}</h3>
            <code>{{ selectedIndustry?.name || '' }}</code>
          </div>
        </div>
        <div class="detail-content">
          <div class="detail-meta-grid">
            <div><span>{{ $t('业务域') }}</span><strong>{{ domainNames.length }}</strong></div>
            <div><span>{{ $t('对象数') }}</span><strong>{{ modelObjects.length }}</strong></div>
            <div><span>{{ $t('属性数') }}</span><strong>{{ modelPropertyCount }}</strong></div>
          </div>
        </div>
      </template>

      <template v-else-if="detailSelection === 'relation-root'">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('关系集合') }}</span>
            <h3 class="detail-title">{{ $t('当前本体关系') }}</h3>
            <code>{{ selectedIndustry?.name || '' }}</code>
          </div>
        </div>
        <div class="detail-content">
          <div class="detail-meta-grid">
            <div><span>{{ $t('关系数') }}</span><strong>{{ relationships.length }}</strong></div>
            <div><span>{{ $t('对象数') }}</span><strong>{{ modelObjects.length }}</strong></div>
          </div>
        </div>
      </template>

      <template v-else-if="detailSelection === 'relation-group' && selectedRelationGroup">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('关系类型') }}</span>
            <h3 class="detail-title">{{ selectedRelationGroup.label }}</h3>
            <code>{{ selectedRelationGroup.key }}</code>
          </div>
        </div>
        <div class="detail-content">
          <div class="detail-meta-grid">
            <div><span>{{ $t('关系数') }}</span><strong>{{ selectedRelationGroup.relationshipCount }}</strong></div>
            <div><span>{{ $t('关联对象') }}</span><strong>{{ selectedRelationGroup.objectCount }}</strong></div>
          </div>
        </div>
      </template>

      <template v-else-if="detailSelection === 'object' && selectedObject">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('对象') }}</span>
            <h3 class="detail-title">{{ selectedObject.class_alias || selectedObject.class_name }}</h3>
            <code>{{ selectedObject.class_name }}</code>
          </div>
          <a-button
            v-if="canManageModelLibrary"
            type="primary"
            size="small"
            @click="openEditObject(selectedObject)"
          > {{ $t('编辑') }} </a-button>
        </div>
        <div class="detail-content">
          <div class="detail-meta-grid">
            <div><span>{{ $t('所属域') }}</span><strong>{{ selectedObject.domain_name || $t('未分域') }}</strong></div>
            <div><span>{{ $t('属性数') }}</span><strong>{{ properties.length }}</strong></div>
            <div><span>{{ $t('出向关系') }}</span><strong>{{ relationships.filter(r => r.from_class_name === selectedObject.class_name).length }}</strong></div>
            <div><span>{{ $t('入向关系') }}</span><strong>{{ relationships.filter(r => r.to_class_name === selectedObject.class_name).length }}</strong></div>
          </div>
          <section class="detail-section">
            <div class="detail-section-head">
              <h4>{{ $t('业务描述') }}</h4>
            </div>
            <p class="detail-description">{{ selectedObject.description || $t('暂无业务描述') }}</p>
          </section>
          <section class="detail-section object-properties-section">
            <div class="detail-section-head">
              <h4>{{ $t('属性列表') }} <span>{{ properties.length }}</span></h4>
              <a-button
                v-if="canManageModelLibrary"
                type="primary"
                size="small"
                @click="openAddProperty"
              >
                <template #icon><PlusOutlined /></template> {{ $t('新增属性') }} </a-button>
            </div>
            <div
              v-if="properties.length"
              class="object-property-list"
            >
              <div
                v-for="prop in properties"
                :key="prop.id"
                class="object-property-row"
              >
                <div class="object-property-main">
                  <strong>{{ prop.alias || prop.name }}</strong>
                  <code>{{ prop.name }}</code>
                  <p v-if="prop.description">{{ prop.description }}</p>
                </div>
                <div class="object-property-side">
                  <div class="object-property-badges">
                    <span>{{ prop.type || 'string' }}</span>
                    <span v-if="prop.primary_key">{{ $t('主键') }}</span>
                    <span v-if="prop.required">{{ $t('必填') }}</span>
                  </div>
                  <div
                    v-if="canManageModelLibrary"
                    class="object-property-actions"
                  >
                    <a-tooltip :title="$t('编辑属性')">
                      <a-button
                        type="text"
                        size="small"
                        :aria-label="$t('编辑属性')"
                        @click="openEditProperty(prop)"
                      >
                        <EditOutlined />
                      </a-button>
                    </a-tooltip>
                    <a-tooltip :title="$t('删除属性')">
                      <a-button
                        type="text"
                        size="small"
                        danger
                        :aria-label="$t('删除属性')"
                        @click="deleteProperty(prop)"
                      >
                        <DeleteOutlined />
                      </a-button>
                    </a-tooltip>
                  </div>
                </div>
              </div>
            </div>
            <a-empty
              v-else
              :description="$t('暂无属性')"
              :image-style="{ height: '40px' }"
              class="object-properties-empty"
            />
          </section>
        </div>
      </template>

      <template v-else-if="detailSelection === 'relation' && selectedRelation">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('关系') }}</span>
            <h3 class="detail-title">{{ getObjectAlias(selectedRelation.from_class_name) }} → {{ getObjectAlias(selectedRelation.to_class_name) }}</h3>
            <code>{{ selectedRelation.relation_type }}</code>
          </div>
          <a-button v-if="canManageModelLibrary" type="primary" size="small" @click="openEditRelation(selectedRelation)">{{ $t('编辑') }}</a-button>
        </div>
        <div class="detail-content">
          <div class="relation-route-card">
            <span>{{ getObjectAlias(selectedRelation.from_class_name) }}</span>
            <strong>→</strong>
            <span>{{ getObjectAlias(selectedRelation.to_class_name) }}</span>
          </div>
          <div class="detail-meta-grid">
            <div><span>{{ $t('关系类型') }}</span><strong>{{ getRelationLabel(selectedRelation.relation_type) }}</strong></div>
            <div><span>{{ $t('源对象') }}</span><strong>{{ selectedRelation.from_class_name }}</strong></div>
            <div><span>{{ $t('目标对象') }}</span><strong>{{ selectedRelation.to_class_name }}</strong></div>
          </div>
          <section class="detail-section">
            <div class="detail-section-head"><h4>{{ $t('关系描述') }}</h4></div>
            <p class="detail-description">{{ selectedRelation.description || $t('暂无关系描述') }}</p>
          </section>
        </div>
      </template>

      <template v-else-if="detailSelection === 'property' && selectedProperty">
        <div class="detail-header">
          <div>
            <span class="detail-kicker">{{ $t('属性') }}</span>
            <h3 class="detail-title">{{ selectedProperty.alias || selectedProperty.name }}</h3>
            <code>{{ selectedProperty.name }}</code>
          </div>
          <a-button v-if="canManageModelLibrary" type="primary" size="small" @click="openEditProperty(selectedProperty)">{{ $t('编辑') }}</a-button>
        </div>
        <div class="detail-content">
          <div class="detail-meta-grid">
            <div><span>{{ $t('数据类型') }}</span><strong>{{ selectedProperty.type }}</strong></div>
            <div><span>{{ $t('主键') }}</span><strong>{{ selectedProperty.primary_key ? $t('是') : $t('否') }}</strong></div>
            <div><span>{{ $t('必填') }}</span><strong>{{ selectedProperty.required ? $t('是') : $t('否') }}</strong></div>
            <div><span>{{ $t('所属对象') }}</span><strong>{{ getObjectAlias(selectedObject?.class_name || '') }}</strong></div>
          </div>
          <section class="detail-section">
            <div class="detail-section-head"><h4>{{ $t('属性描述') }}</h4></div>
            <p class="detail-description">{{ selectedProperty.description || $t('暂无属性描述') }}</p>
          </section>
          <a-button v-if="canManageModelLibrary" danger block @click="deleteProperty(selectedProperty)">{{ $t('删除属性') }}</a-button>
        </div>
      </template>

      <div
        v-else
        class="column-placeholder detail-placeholder"
      >
        <div class="detail-placeholder-icon">⌁</div>
        <strong>{{ $t('选择行业、对象、关系或属性') }}</strong>
        <span>{{ $t('当前资源详情将显示在这里') }}</span>
      </div>
    </div>

    <!-- ═══════════ 弹窗区 ═══════════ -->

    <!-- 行业弹窗 -->
    <a-modal
      v-model:open="showIndustryModal"
      :title="editingIndustry ? $t('编辑行业') : $t('新增行业')"
      :confirm-loading="savingIndustry"
      width="420px"
      @ok="saveIndustry"
    >
      <a-form layout="vertical">
        <a-form-item
          :label="$t('行业名称')"
          required
        >
          <a-input
            v-model:value="industryForm.name"
            :placeholder="$t('如：金融、医疗、零售')"
          />
        </a-form-item>
        <a-form-item :label="$t('简介')">
          <a-textarea
            v-model:value="industryForm.description"
            :rows="2"
            :placeholder="$t('行业描述')"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 域弹窗 -->
    <a-modal
      v-model:open="showDomainModal"
      :title="editingDomain ? $t('重命名域') : $t('新增域')"
      :confirm-loading="savingDomain"
      width="380px"
      @ok="saveDomain"
    >
      <a-form layout="vertical">
        <a-form-item
          :label="$t('域名称')"
          required
        >
          <a-input
            v-model:value="domainForm.name"
            :placeholder="$t('如：客户域、交易域')"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 对象弹窗 -->
    <a-modal
      v-model:open="showObjectModal"
      :title="editingObject ? $t('编辑对象') : $t('新增对象')"
      :confirm-loading="savingObject"
      width="480px"
      @ok="saveObject"
    >
      <a-form layout="vertical">
        <a-form-item :label="$t('所属域')">
          <a-select
            v-model:value="objectForm.domain_name"
            :placeholder="$t('选择或输入域名称')"
            show-search
            allow-clear
            :options="domainNameOptions"
          />
        </a-form-item>
        <a-form-item
          :label="$t('对象类名 (class_name)')"
          required
        >
          <a-input
            v-model:value="objectForm.class_name"
            :placeholder="$t('PascalCase，如 Customer')"
          />
        </a-form-item>
        <a-form-item
          :label="$t('中文名 (class_alias)')"
          required
        >
          <a-input
            v-model:value="objectForm.class_alias"
            :placeholder="$t('如：客户')"
          />
        </a-form-item>
        <a-form-item label="Nickname">
          <a-input
            v-model:value="objectForm.nickname"
            :placeholder="$t('如：erp_customer')"
          />
        </a-form-item>
        <a-form-item :label="$t('业务描述')">
          <a-textarea
            v-model:value="objectForm.description"
            :rows="2"
            :placeholder="$t('该对象的业务含义')"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 属性弹窗 -->
    <a-modal
      v-model:open="showPropertyModal"
      :title="editingProperty ? $t('编辑属性') : $t('新增属性')"
      :confirm-loading="savingProperty"
      width="440px"
      @ok="saveProperty"
    >
      <a-form layout="vertical">
        <a-form-item
          :label="$t('属性名 (name)')"
          required
        >
          <a-input
            v-model:value="propertyForm.name"
            :placeholder="$t('camelCase，如 customerName')"
          />
        </a-form-item>
        <a-form-item :label="$t('中文别名 (alias)')">
          <a-input
            v-model:value="propertyForm.alias"
            :placeholder="$t('如：客户名称')"
          />
        </a-form-item>
        <a-form-item :label="$t('类型')">
          <a-select
            v-model:value="propertyForm.type"
            :options="typeOptions.map(t => ({ label: t, value: t }))"
          />
        </a-form-item>
        <a-form-item :label="$t('描述')">
          <a-input
            v-model:value="propertyForm.description"
            :placeholder="$t('属性业务含义')"
          />
        </a-form-item>
        <a-form-item :label="$t('属性约束')">
          <div class="property-constraint-options">
            <a-checkbox v-model:checked="propertyForm.primary_key"> {{ $t('主键属性') }} </a-checkbox>
            <a-checkbox v-model:checked="propertyForm.required"> {{ $t('必填属性') }} </a-checkbox>
          </div>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 关系弹窗 -->
    <a-modal
      v-model:open="showRelationModal"
      :title="editingRelation ? $t('编辑关系') : $t('新增关系')"
      :confirm-loading="savingRelation"
      width="440px"
      @ok="saveRelation"
    >
      <a-form layout="vertical">
        <a-form-item
          :label="$t('源对象')"
          required
        >
          <a-select
            v-model:value="relationForm.from_class_name"
            :options="objectOptions"
            :placeholder="$t('选择源对象')"
            show-search
            :filter-option="(input, option) => option.label.toLowerCase().includes(input.toLowerCase())"
          />
        </a-form-item>
        <a-form-item
          :label="$t('目标对象')"
          required
        >
          <a-select
            v-model:value="relationForm.to_class_name"
            :options="objectOptions"
            :placeholder="$t('选择目标对象')"
            show-search
            :filter-option="(input, option) => option.label.toLowerCase().includes(input.toLowerCase())"
          />
        </a-form-item>
        <a-form-item :label="$t('关系类型')">
          <a-select
            v-model:value="relationForm.relation_type"
            :options="relationTypeOptions"
          />
        </a-form-item>
        <a-form-item :label="$t('描述')">
          <a-input
            v-model:value="relationForm.description"
            :placeholder="$t('关系说明')"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- AI 生成弹窗 -->
    <a-modal
      v-model:open="showGenerateModal"
      :title="$t('AI 生成行业模型库')"
      :footer="null"
      :mask-closable="!generating"
      :closable="!generating"
      width="480px"
    >
      <div class="generate-modal-body">
        <a-alert
          :message="$t('AI 将根据行业名称，利用自身知识自动生成该行业的标准本体模型库，包含业务域、对象、属性和关系。')"
          type="info"
          show-icon
          style="margin-bottom: 16px"
        />

        <template v-if="!generating">
          <a-form layout="vertical">
            <a-form-item
              :label="$t('行业名称')"
              required
              :help="$t('请输入真实的、有意义的中文行业名称（2-12个汉字）')"
            >
              <a-input
                v-model:value="generateIndustryName"
                :placeholder="$t('例如：金融、医疗、零售、物流、教育')"
                :maxlength="12"
                size="large"
                @press-enter="startGenerate"
              />
            </a-form-item>
          </a-form>
          <div style="text-align: right; margin-top: 8px">
            <a-button
              style="margin-right: 8px"
              @click="showGenerateModal = false"
            > {{ $t('取消') }} </a-button>
            <a-button
              type="primary"
              :disabled="!generateIndustryName.trim()"
              @click="startGenerate"
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                style="margin-right:4px"
              ><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" /></svg> {{ $t('开始生成') }} </a-button>
          </div>
        </template>

        <template v-else>
          <div class="generate-progress">
            <a-progress
              :percent="generateProgress"
              :status="generateProgress >= 100 ? 'success' : 'active'"
              :stroke-color="{ from: '#6366f1', to: '#10b981' }"
            />
            <div class="generate-step">
              {{ generateStep }}
            </div>
            <div class="generate-hint">
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                class="spin-icon"
              ><circle
                cx="12"
                cy="12"
                r="10"
              /><path d="M12 6v6l4 2" /></svg> {{ $t('AI 正在根据行业知识生成模型库，请耐心等待...') }} </div>
            <div style="margin-top: 16px">
              <a-button
                danger
                size="small"
                @click="cancelGenerate"
              >
                <svg
                  width="12"
                  height="12"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  style="margin-right:4px"
                ><rect
                  x="3"
                  y="3"
                  width="18"
                  height="18"
                  rx="2"
                  ry="2"
                /><line
                  x1="9"
                  y1="9"
                  x2="15"
                  y2="15"
                /><line
                  x1="15"
                  y1="9"
                  x2="9"
                  y2="15"
                /></svg> {{ $t('取消生成') }} </a-button>
            </div>
          </div>
        </template>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
/* ═══════════ 整体布局 ═══════════ */
.model-library-panel {
  display: grid;
  grid-template-columns: 320px minmax(420px, 1fr) 340px;
  height: 100%;
  overflow: hidden;
  background: #f8fafc;
}

.column {
  display: flex;
  flex-direction: column;
  border-right: 1px solid #e2e8f0;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.column:last-child {
  border-right: none;
}

/* ═══════════ 列头部 ═══════════ */
.column-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  background: #fff;
  border-bottom: 1px solid #eef2f7;
  flex-shrink: 0;
}

.column-title {
  font-size: 14px;
  font-weight: 600;
  color: #0f172a;
  margin: 0;
}

.column-header-actions {
  display: flex;
  gap: 4px;
}

.column-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 1;
  color: #94a3b8;
  font-size: 13px;
}

.column-navigator {
  background: #fff;
  overflow: hidden;
}

.column-detail {
  background: #fff;
  overflow-y: auto;
}

.column-navigator > .column-header {
  position: sticky;
  top: 0;
  z-index: 4;
}

.navigator-model-tree {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
}

.navigator-model-tree > .column-header {
  padding-top: 12px;
  padding-bottom: 12px;
}

.navigator-model-tree > .section-body {
  flex: 0 1 auto;
  max-height: 32vh;
}

.workbench-tree-panel {
  min-height: 0;
}

.model-tree-toolbar {
  padding: 8px 10px;
  border-bottom: 1px solid #f1f5f9;
}

.model-tree-loading {
  display: grid;
  flex: 1;
  min-height: 120px;
  place-items: center;
}

.model-library-resource-tree {
  --model-tree-hover-bg: rgba(79, 70, 229, 0.06);
  --model-tree-selected-bg: #eef2ff;
  --model-tree-selected-border: #a5b4fc;
  flex: 1;
  min-height: 0;
  padding: 8px 6px 14px;
  overflow: auto;
}

.model-industry-group-list {
  display: grid;
  grid-auto-rows: max-content;
  align-content: start;
  gap: 8px;
  padding: 8px;
}

.model-industry-group {
  min-width: 0;
  overflow: hidden;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #fff;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.model-industry-group:hover {
  border-color: #cbd5e1;
}

.model-industry-group.is-selected {
  border-color: #a5b4fc;
  box-shadow: 0 0 0 1px rgba(99, 102, 241, 0.08);
}

.model-industry-group-header {
  display: grid;
  min-width: 0;
  min-height: 50px;
  grid-template-columns: 22px minmax(0, 1fr);
  align-items: center;
  gap: 6px;
  padding: 6px 7px 6px 6px;
  background: #f8fafc;
}

.model-industry-group.is-expanded .model-industry-group-header {
  border-bottom: 1px solid #e2e8f0;
}

.model-industry-group.is-selected .model-industry-group-header {
  background: #f5f7ff;
}

.model-industry-group.is-selected-directly .model-industry-group-header {
  background: #eef2ff;
}

.model-industry-expand-button,
.model-tree-node-action {
  display: inline-grid;
  flex: 0 0 auto;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}

.model-industry-expand-button {
  width: 22px;
  height: 28px;
  font-size: 11px;
}

.model-industry-expand-button:hover,
.model-tree-node-action:hover {
  background: #e9edff;
  color: #4338ca;
}

.model-industry-chevron {
  transition: transform 0.16s ease;
}

.model-industry-expand-button.expanded .model-industry-chevron {
  transform: rotate(90deg);
}

.model-industry-identity {
  display: grid;
  min-width: 0;
  grid-template-columns: 24px minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.model-industry-icon {
  display: inline-grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border-radius: 6px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 13px;
}

.model-industry-copy {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.model-industry-copy strong,
.model-industry-copy span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-industry-copy strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  line-height: 18px;
}

.model-industry-copy span {
  color: #64748b;
  font-size: 11px;
  line-height: 15px;
}

.model-tree-node-action {
  width: 26px;
  height: 26px;
  font-size: 13px;
}

.model-tree-node-actions {
  display: inline-flex;
  align-items: center;
}

.model-industry-tree-body {
  min-width: 0;
  padding: 4px 4px 6px;
  background: #fff;
}

.model-industry-tree-loading,
.model-industry-tree-empty {
  display: grid;
  min-height: 54px;
  place-items: center;
  color: #94a3b8;
  font-size: 12px;
}

.model-industry-tree-body :deep(.ant-tree) {
  background: transparent;
}

.model-industry-tree-body :deep(.ant-tree-indent-unit) {
  width: 18px;
}

.model-industry-tree-body :deep(.ant-tree-switcher) {
  width: 20px;
  color: #64748b;
}

.model-library-resource-tree :deep(.ant-tree-treenode) {
  width: 100%;
  min-width: 0;
}

.model-library-resource-tree :deep(.ant-tree-node-content-wrapper) {
  display: flex;
  min-width: 0;
  max-width: 100%;
  align-items: center;
  overflow: hidden;
  border-radius: 6px;
}

.model-library-resource-tree :deep(.ant-tree-node-content-wrapper:hover) {
  background: var(--model-tree-hover-bg);
}

.model-library-resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) {
  background: var(--model-tree-selected-bg);
  box-shadow: inset 0 0 0 1px var(--model-tree-selected-border);
  color: #312e81;
  font-weight: 600;
}

.model-library-resource-tree :deep(.ant-tree-title) {
  flex: 1;
  min-width: 0;
}

.model-tree-node-title {
  display: grid;
  width: 100%;
  min-width: 0;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  gap: 6px;
  align-items: flex-start;
  padding: 2px 0;
}

.model-tree-node-title--ontology-relation {
  grid-template-columns: minmax(0, 1fr);
  padding-left: 0;
}

.model-tree-node-title--ontology-relation .model-tree-node-icon {
  display: none;
}

.model-tree-node-title--ontology-relation-group .model-tree-main {
  color: #1e293b;
  font-weight: 500;
}

.model-tree-node-title--ontology-relation .model-tree-main {
  color: #0f172a;
  font-size: 13px;
  font-weight: 400;
}

.model-tree-node-title--model-object-root,
.model-tree-node-title--model-relation-root {
  align-items: center;
  padding-top: 5px;
  padding-bottom: 5px;
}

.model-tree-node-title--model-object-root .model-tree-main,
.model-tree-node-title--model-relation-root .model-tree-main {
  color: #1e293b;
  font-weight: 600;
}

.model-tree-node-icon {
  display: inline-grid;
  width: 18px;
  height: 18px;
  place-items: center;
  color: #7c3aed;
  font-size: 13px;
  line-height: 18px;
}

.model-tree-node-title--ontology-object .model-tree-node-icon {
  color: #2563eb;
}

.model-tree-node-title--ontology-attribute .model-tree-node-icon {
  color: #64748b;
}

.model-tree-node-label {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 1px;
}

.model-tree-main,
.model-tree-node-subtitle {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-tree-main {
  display: flex;
  align-items: baseline;
  gap: 6px;
  color: #0f172a;
  font-size: 12px;
  line-height: 19px;
}

.model-tree-level-label {
  flex: 0 0 auto;
  padding: 0 4px;
  border: 1px solid #e2e8f0;
  border-radius: 3px;
  background: #f8fafc;
  color: #64748b;
  font-size: 9px;
  font-weight: 600;
  line-height: 15px;
}

.model-tree-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-tree-main em {
  flex: 0 0 auto;
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
  font-weight: 500;
}

.model-tree-node-subtitle {
  color: #64748b;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 10px;
  line-height: 15px;
}

.model-library-resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) .model-tree-main,
.model-library-resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) .model-tree-node-icon,
.model-library-resource-tree :deep(.ant-tree-node-content-wrapper.ant-tree-node-selected) .model-tree-node-subtitle {
  color: #4338ca;
}

.navigator-tree-section {
  flex: 0 0 auto;
  border-top: 1px solid #e8edf4;
}

.navigator-section-header {
  display: flex;
  align-items: center;
  min-height: 38px;
  padding: 6px 12px 6px 16px;
  color: #475569;
  font-size: 13px;
  font-weight: 600;
}

.navigator-section-header .icon-btn-sm {
  margin-left: auto;
}

.property-tree {
  padding: 4px 8px 10px 22px;
}

.property-tree-item {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  gap: 6px;
  align-items: center;
  min-height: 32px;
  padding: 5px 8px;
  border-radius: 5px;
  color: #475569;
  cursor: pointer;
}

.property-tree-item:hover {
  background: #f1f5f9;
}

.property-tree-item.active {
  background: #eef2ff;
  color: #3730a3;
}

.property-tree-icon {
  color: #94a3b8;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  font-weight: 700;
}

.property-tree-label {
  min-width: 0;
  overflow: hidden;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.property-tree-type {
  color: #94a3b8;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 10px;
}

.property-tree-loading,
.property-tree-empty {
  padding: 12px 20px 16px;
  color: #94a3b8;
  font-size: 12px;
  text-align: center;
}

.column-canvas {
  position: relative;
  background: #fff;
}

.canvas-header {
  display: flex;
  flex: 0 0 52px;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px 8px 16px;
  border-bottom: 1px solid #e2e8f0;
  background: #fff;
}

.canvas-subtitle {
  display: block;
  margin-top: 2px;
  color: #94a3b8;
  font-size: 11px;
}

.model-library-graph {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
}

.model-library-graph :deep(.relation-canvas-corner-tools) {
  top: 12px;
}

.column-detail {
  border-right: none;
}

.detail-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  /* 用户 2026-09-30：内边距 18→14 收紧；并**吸顶**，详情区滚动时「编辑/删除」始终可见。 */
  padding: 14px 14px 12px;
  border-bottom: 1px solid #eef2f7;
  position: sticky;
  top: 0;
  z-index: 3;
  background: #fff;
}

/* 头部右上角的动作区（删除 + 编辑）横排，次级按钮在左。 */
.detail-header-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 6px;
}

.detail-header > div {
  min-width: 0;
}

.detail-kicker {
  display: block;
  margin-bottom: 4px;
  color: #6366f1;
  font-size: 11px;
  font-weight: 700;
}

.detail-title {
  margin: 0 0 5px;
  color: #0f172a;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.detail-header code,
.detail-list-row code {
  display: block;
  color: #94a3b8;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  overflow-wrap: anywhere;
}

.detail-content {
  /* 用户 2026-09-30：16→14 收紧。 */
  padding: 14px;
}

.detail-meta-grid {
  /* 用户 2026-09-30：原来是 `repeat(2,1fr)` 的**带边框大格子**（每格 padding 10 + 边框 + 底），
     两行就吃掉 ~110px 高度、非常占地方。改成**一行紧凑小字**（标签灰、值深、间距 16px），
     行数不变、DOM 不变，只是不再画盒子。 */
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 16px;
}

.detail-meta-grid > div {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 12px;
}

.detail-meta-grid > div span { color: #94a3b8; }
.detail-meta-grid > div strong { color: #0f172a; font-size: 13px; font-weight: 600; }

.detail-meta-grid span,
.detail-meta-grid strong {
  display: block;
}

.detail-meta-grid span {
  margin-bottom: 3px;
  color: #94a3b8;
  font-size: 10px;
}

.detail-meta-grid strong {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.detail-section {
  /* 用户 2026-09-30：18→12 收紧。 */
  margin-top: 12px;
}

.detail-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.detail-section-head h4 {
  margin: 0;
  color: #334155;
  font-size: 13px;
  font-weight: 650;
}

.detail-description {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.object-properties-section .detail-section-head h4 {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.object-properties-section .detail-section-head h4 span {
  display: inline-grid;
  min-width: 20px;
  height: 18px;
  padding: 0 5px;
  place-items: center;
  border-radius: 9px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-weight: 600;
}

.object-property-list {
  border-top: 1px solid #e2e8f0;
}

.object-property-row {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  padding: 10px 2px;
  border-bottom: 1px solid #eef2f7;
}

.object-property-row:hover {
  background: #f8fafc;
}

.object-property-main {
  min-width: 0;
}

.object-property-main strong,
.object-property-main code,
.object-property-main p {
  display: block;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}

.object-property-main strong {
  color: #334155;
  font-size: 12px;
  font-weight: 650;
  white-space: nowrap;
}

.object-property-main code {
  margin-top: 2px;
  color: #94a3b8;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 10px;
  white-space: nowrap;
}

.object-property-main p {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 11px;
  line-height: 1.45;
  white-space: normal;
}

.object-property-side {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}

.object-property-badges,
.object-property-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 3px;
}

.object-property-badges {
  max-width: 138px;
  flex-wrap: wrap;
}

.object-property-badges span {
  padding: 1px 5px;
  border: 1px solid #e2e8f0;
  border-radius: 3px;
  background: #f8fafc;
  color: #64748b;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 9px;
  line-height: 15px;
}

.object-property-actions :deep(.ant-btn) {
  display: inline-grid;
  width: 26px;
  height: 26px;
  padding: 0;
  place-items: center;
}

.object-properties-empty {
  padding: 16px 0 4px;
}

.property-constraint-options {
  display: flex;
  align-items: center;
  gap: 20px;
}

.detail-list-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 48px;
  padding: 8px 9px;
  border-bottom: 1px solid #eef2f7;
  cursor: pointer;
}

.detail-list-row:hover {
  background: #f8fafc;
}

.detail-list-row > div {
  min-width: 0;
}

.detail-list-row strong {
  display: block;
  color: #334155;
  font-size: 12px;
  font-weight: 600;
}

.relation-route-card {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 24px minmax(0, 1fr);
  gap: 8px;
  align-items: center;
  margin-bottom: 14px;
  padding: 13px 10px;
  border: 1px solid #dbe3ef;
  border-radius: 6px;
  background: #f8fafc;
  color: #334155;
  font-size: 12px;
  text-align: center;
}

.relation-route-card span {
  min-width: 0;
  overflow-wrap: anywhere;
}

.relation-route-card strong {
  color: #6366f1;
}

.detail-placeholder {
  flex-direction: column;
  gap: 7px;
  padding: 24px;
  text-align: center;
}

.detail-placeholder strong {
  color: #475569;
  font-size: 13px;
}

.detail-placeholder span {
  max-width: 230px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
}

.detail-placeholder-icon {
  display: grid;
  width: 36px;
  height: 36px;
  place-items: center;
  border: 1px solid #dbe3ef;
  border-radius: 6px;
  background: #f8fafc;
  color: #64748b;
  font-size: 20px;
}

@media (max-width: 1280px) {
  .model-library-panel {
    grid-template-columns: 286px minmax(360px, 1fr) 310px;
  }
}

/* ═══════════ 行业列表 ═══════════ */

/* ═══════════ 域和对象 ═══════════ */
.object-tree {
  padding: 4px;
}

.domain-group {
  margin-bottom: 2px;
}

.domain-header {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  cursor: pointer;
  border-radius: 6px;
  transition: background 0.15s;
}

.domain-header:hover {
  background: #f1f5f9;
}

.domain-name {
  font-size: 13px;
  font-weight: 600;
  color: #334155;
}

.domain-count {
  font-size: 11px;
  color: #94a3b8;
  margin-left: auto;
  margin-right: 4px;
}

.domain-header-actions {
  opacity: 0;
  transition: opacity 0.15s;
}

.domain-header:hover .domain-header-actions {
  opacity: 1;
}

.domain-objects {
  padding-left: 12px;
}

.object-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px 6px 16px;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.15s;
}

.object-item:hover {
  background: #f1f5f9;
}

.object-item.active {
  background: #eef2ff;
}

.object-color {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.object-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.object-alias {
  font-size: 13px;
  font-weight: 500;
  color: #1e293b;
}

.object-name {
  font-size: 11px;
  color: #94a3b8;
  font-family: 'SF Mono', 'Monaco', 'Menlo', monospace;
}

.object-actions {
  display: flex;
  gap: 0;
  opacity: 0;
  transition: opacity 0.15s;
}

.object-item:hover .object-actions {
  opacity: 1;
}

.domain-empty {
  padding: 8px 16px;
  color: #94a3b8;
  font-size: 12px;
}

/* ═══════════ 属性表格 ═══════════ */
.props-section,
.rels-section {
  padding: 12px 16px;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.section-title {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  margin: 0;
}

.section-divider {
  height: 1px;
  background: #e2e8f0;
  margin: 0 16px;
}

.props-table {
  /* Ant Design Vue overrides */
}

.props-table :deep(.ant-table) {
  font-size: 12px;
}

.props-table :deep(.ant-table-thead > tr > th) {
  background: #f8fafc;
  color: #64748b;
  font-weight: 600;
  padding: 8px 10px;
}

.props-table :deep(.ant-table-tbody > tr > td) {
  padding: 6px 10px;
}

.props-table :deep(.ant-table-tbody > tr:hover > td) {
  background: #f8fafc;
}

.prop-name {
  font-size: 12px;
  font-family: 'SF Mono', 'Monaco', 'Menlo', monospace;
  color: #334155;
}

.prop-alias {
  font-size: 12px;
  color: #64748b;
}

.type-tag {
  font-size: 11px;
}

.row-actions {
  display: flex;
  gap: 2px;
}

/* ═══════════ 关系列表 ═══════════ */
.rels-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.rel-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  border-radius: 6px;
  transition: background 0.15s;
}

.rel-item:hover {
  background: #f1f5f9;
}

.rel-body {
  display: flex;
  align-items: center;
  gap: 8px;
}

.rel-from,
.rel-to {
  font-size: 13px;
  font-weight: 500;
  color: #334155;
}

.rel-sep {
  font-size: 12px;
  color: #94a3b8;
}

.rel-type-tag {
  font-size: 10px;
}

.rel-actions {
  display: flex;
  gap: 0;
  opacity: 0;
  transition: opacity 0.15s;
}

.rel-item:hover .rel-actions {
  opacity: 1;
}

/* ═══════════ 滚动条 ═══════════ */
.column::-webkit-scrollbar {
  width: 4px;
}

.column::-webkit-scrollbar-track {
  background: transparent;
}

.column::-webkit-scrollbar-thumb {
  background: #d1d5db;
  border-radius: 4px;
}

/* ═══════════ AI 生成弹窗 ═══════════ */
.generate-modal-body {
  padding: 4px 0;
}

.generate-progress {
  text-align: center;
  padding: 16px 0;
}

.generate-step {
  margin-top: 14px;
  font-size: 14px;
  font-weight: 500;
  color: #334155;
}

.generate-hint {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin-top: 10px;
  font-size: 12px;
  color: #94a3b8;
}

@keyframes spin {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

.spin-icon {
  animation: spin 2s linear infinite;
}

/* ═══════════ 区块标题栏 ═══════════ */
.column-objects {
  display: flex;
  flex-direction: column;
}

.section-title-bar {
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 9px 14px;
  cursor: pointer;
  transition: background 0.15s;
  user-select: none;
  font-size: 13px;
  font-weight: 500;
  color: #475569;
  border-bottom: 1px solid #eef2f7;
  flex-shrink: 0;
  background: #fff;
}

.section-title-bar:hover {
  background: #f1f5f9;
  color: #6366f1;
}

.section-title-text {
  margin-left: 2px;
}

.section-title-count {
  margin-left: 8px;
  font-size: 11px;
  color: #94a3b8;
  background: #f1f5f9;
  padding: 1px 7px;
  border-radius: 8px;
}

.section-body {
  overflow-y: auto;
  min-height: 0;
}

/* 对象模式：对象区占满中间空间，关系标题固定底部 */
.section-body.objects-body {
  flex: 1 1 auto;
}

/* 关系模式：对象体收起时，关系体占用剩余空间 */
.section-body.relations-body {
  flex: 1 1 auto;
}

.section-body .object-tree {
  padding: 4px;
}

/* ═══════════ 关系内嵌列表 ═══════════ */
.rels-list-inner {
  padding: 4px;
}

.rels-list-inner .rel-item-expanded {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 4px;
  transition: background 0.15s;
}

.rels-list-inner .rel-item-expanded:hover {
  background: #f1f5f9;
}

.rels-list-inner .rel-body-expanded {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  min-width: 0;
  flex: 1;
}

.rels-list-inner .rel-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  opacity: 1;
  flex-shrink: 0;
}

.rels-list-inner .rel-body-expanded .rel-from,
.rels-list-inner .rel-body-expanded .rel-to {
  font-weight: 500;
  color: #334155;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 90px;
}

.rels-list-inner::-webkit-scrollbar,
.section-body::-webkit-scrollbar {
  width: 3px;
}
.rels-list-inner::-webkit-scrollbar-thumb,
.section-body::-webkit-scrollbar-thumb {
  background: #d1d5db;
  border-radius: 3px;
}

/* ═══════════ 统一图标按钮 ═══════════ */
.icon-btn {
  width: 28px;
  height: 28px;
  min-width: 28px;
  padding: 0 !important;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
}

.icon-btn-sm {
  width: 24px;
  height: 24px;
  min-width: 24px;
  padding: 0 !important;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
}

.icon-btn :deep(span),
.icon-btn-sm :deep(span) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
}
</style>

<style scoped>
/* 用户 2026-09-30（资产中心 → 模型库在右栏显示不全）：
   本面板原按**整页**设计 —— `grid-template-columns: 320px minmax(420px,1fr) 340px`，
   最小总宽 1080px；作为 ~720px 的右栏标签时，实测 `.column-canvas` 右边界到 1620、
   `.column-detail` 到 1960（超出 360px，被裁掉），同时留下大片空白。

   同日二改（用户反馈"现在这样几乎完全不可用"，要求按用户视角重排）：
   上一版把三栏**纵向堆叠**（列表 260px / 图 220px+ / 详情 340px）—— 列表被压到 260px
   导致行业条目被裁成半行、关系图只剩一小块缩略图，三块都不可用。
   改为**两列主从布局**：
     · 左列 = 行业/对象导航，占满整个高度、自己滚动（条目不再被裁）；
     · 右列分两行 = 上「关系图」（拿到约 55% 高度，成为页面的主体）、下「详情」（自己滚动）。
   窄栏下这才是可用的形态：一屏内既能看到列表，也能看清图，还能读详情。 */
.model-library-panel {
  grid-template-columns: minmax(200px, 260px) minmax(0, 1fr);
  grid-template-rows: minmax(240px, 55%) minmax(0, 1fr);
  height: 100%;
  min-width: 0;
  /* 各列内部自己滚动，容器不再整页纵向滚（避免列表与详情互相把对方顶出视口）。 */
  overflow: hidden;
}
.model-library-panel .column {
  max-width: 100%;
  max-height: none;
  min-height: 0;
  border-right: none;
  border-bottom: none;
}
.model-library-panel .column-navigator {
  grid-row: 1 / span 2;
  border-right: 1px solid #e2e8f0;
}
.model-library-panel .column-canvas {
  grid-column: 2;
  grid-row: 1;
  border-bottom: 1px solid #eef2f7;
}
.model-library-panel .column-detail {
  grid-column: 2;
  grid-row: 2;
  overflow-y: auto;
}
</style>

