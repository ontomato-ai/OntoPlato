<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Graph } from '@antv/x6'
import WorkbenchCanvasZoom from './components/WorkbenchCanvasZoom.vue'
import { ontologyClassMatches } from './workbenchMappingUtils'
import { knowledgeAssetStatus, resolveKnowledgeReferences } from './knowledgeAssetStatus'
import { t } from '@/i18n'

const props = defineProps({
  knowledgeAssets: { type: Object, default: () => ({}) },
  ontologyData: { type: Object, default: () => ({}) },
  focusedAssetType: { type: String, default: '' },
  focusedAssetKey: { type: String, default: '' },
})

const emit = defineEmits(['open-detail'])

const knowledgeX6Ref = ref(null)
const knowledgeMindmapZoom = ref(1)
const selectedKnowledgeNodeId = ref('')
const collapsedKnowledgeMindmapNodeIds = ref(new Set())
let knowledgeX6Graph = null

const KNOWLEDGE_MINDMAP_DEFAULT_ZOOM = 1
const KNOWLEDGE_MINDMAP_MIN_ZOOM = 0.5
const KNOWLEDGE_MINDMAP_MAX_ZOOM = 1.6
const KNOWLEDGE_MINDMAP_ROOT_X = 64
const KNOWLEDGE_MINDMAP_ROOT_Y = 320
const KNOWLEDGE_MINDMAP_LAYER_GAP = 64
const KNOWLEDGE_MINDMAP_SIBLING_GAP = 18

const typeMeta = {
  object: { title: t('对象'), group: 'objects', tone: 'blue', color: '#2563eb' },
  term: { title: t('术语'), group: 'terms', tone: 'violet', color: '#7c3aed' },
  rule: { title: t('规则'), group: 'rules', tone: 'amber', color: '#d97706' },
  relation: { title: t('关系'), group: 'relations', tone: 'cyan', color: '#0891b2' },
  flow: { title: t('业务流程'), group: 'flows', tone: 'green', color: '#059669' },
}

const questionMeta = { title: t('业务问题'), group: 'questions', tone: 'rose', color: '#e11d48' }

const assetRows = computed(() => {
  const rows = []
  for (const [assetType, meta] of Object.entries(typeMeta)) {
    for (const item of props.knowledgeAssets?.[meta.group] || []) {
      const row = createKnowledgeAssetRow(item, assetType, meta)
      if (row) rows.push(row)
    }
  }
  return rows
})

const canonicalRows = computed(() => buildCanonicalKnowledgeRows(
  props.knowledgeAssets?.canonicalEntities || props.knowledgeAssets?.canonical_entities || [],
))

const knowledgeRows = computed(() => [
  ...canonicalRows.value,
  ...assetRows.value,
])

const questionRows = computed(() => (props.knowledgeAssets?.questions || [])
  .map(item => createKnowledgeAssetRow(item, 'question', questionMeta))
  .filter(Boolean))

const focusedKnowledgeAssetType = computed(() => props.focusedAssetType || '')
const knowledgeMindmapTree = computed(() => buildKnowledgeMindmapTree())
const x6MindmapModel = computed(() => buildX6MindmapModel(knowledgeMindmapTree.value))

watch(x6MindmapModel, async () => {
  await nextTick()
  renderKnowledgeMindmap()
}, { immediate: true, deep: true })

watch(() => [props.knowledgeAssets, props.ontologyData, props.focusedAssetType, props.focusedAssetKey], () => {
  if (props.focusedAssetKey && props.focusedAssetKey !== selectedKnowledgeNodeId.value) {
    selectedKnowledgeNodeId.value = props.focusedAssetKey
  }
  applyKnowledgeTreeFocus()
}, { deep: true })

watch(() => [selectedKnowledgeNodeId.value, props.focusedAssetKey], async () => {
  await nextTick()
  if (knowledgeX6Ref.value && x6MindmapModel.value?.nodes?.length) {
    renderKnowledgeMindmap()
  }
})

onMounted(() => {
  nextTick(() => renderKnowledgeMindmap())
})

onBeforeUnmount(() => {
  destroyKnowledgeMindmap()
})

function buildKnowledgeMindmapTree() {
  return buildProjectKnowledgeMindmapTree(assetRows.value, canonicalRows.value)
}

function buildProjectKnowledgeMindmapTree(rows = [], canonicalEntities = []) {
  const groups = Object.entries(typeMeta)
    .map(([assetType, meta]) => {
      const typeRows = rows.filter(row => row.assetType === assetType)
      if (!typeRows.length) return null
      return createMindmapGroupNode(
        `group-type-${assetType}`,
        assetType,
        meta.title,
        t('知识资产分类'),
        '',
        typeRows.slice(0, 8).map(row => createAssetMindmapNode(row, 'overview')),
      )
    })
    .filter(Boolean)
  const canonicalGroup = canonicalEntities.length
    ? createMindmapGroupNode(
        'group-canonical-entities',
        'canonical',
        t('融合主实体'),
        t('项目语义主干'),
        '',
        canonicalEntities.map(row => createAssetMindmapNode(row, 'canonical')),
      )
    : null
  return {
    id: 'knowledge-root',
    type: 'root',
    data: {
      role: 'root',
      label: t('知识资产'),
      kind: '',
      detail: '',
    },
    children: [canonicalGroup, ...groups].filter(Boolean),
  }
}

function buildAssetEvidenceMindmapTree(row = {}) {
  return {
    id: 'knowledge-asset-root',
    type: 'root',
    data: {
      role: 'asset-root',
      label: row.title || t('知识资产'),
      kind: row.typeLabel || t('知识资产'),
      detail: row.referenceStatusLabel || '',
      row,
    },
    children: [
      createMindmapGroupNode('group-sources', 'sources', t('来源依据'), t('从哪里来'), t('文档、表字段、会话或人工录入'),
        buildAssetEvidenceBranchNodes(row)),
      createMindmapGroupNode('group-related', 'related', t('相关知识'), t('和谁有关'), t('概念、术语、关系、规则或流程'),
        buildAssetRelatedBranchNodes(row)),
      createMindmapGroupNode('group-reference', 'reference', t('本体引用'), t('引用事实'), t('当前素材实际引用的本体目标'),
        buildAssetOntologyBranchNodes(row)),
      createMindmapGroupNode('group-questions', 'questions', t('业务问题'), t('能回答什么'), t('可回答、部分可答与缺口'),
        buildBusinessQuestionMindmapNodes(row)),
    ].filter(node => node.children.length),
  }
}

function createMindmapGroupNode(id, groupKey, label, kind, detail, children = []) {
  return {
    id,
    type: 'group',
    data: {
      role: 'group',
      groupKey,
      label,
      kind,
      detail,
    },
    children,
  }
}

function createAssetMindmapNode(row = {}, branch = 'asset') {
  return {
    id: `${branch}-${normalizeGraphKey(row.key || row.title)}`,
    type: 'asset',
    data: {
      role: 'knowledge-asset',
      groupKey: row.assetType,
      label: row.title,
      kind: row.status?.effectiveLabel || '',
      detail: row.status?.adoptionSummary || '',
      row,
    },
    children: row.assetType === 'object' && branch === 'overview'
      ? buildCandidateObjectAttributeNodes(row)
      : [],
  }
}

function buildCandidateObjectAttributeNodes(row = {}) {
  const attributes = normalizeCandidateObjectAttributes(row.payload)
  return attributes.map((attr, index) => {
    const flags = [
      attr.is_identifier ? t('主键') : '',
      attr.is_required ? t('必填') : '',
    ].filter(Boolean)
    return createInfoMindmapNode(
      `candidate-object-attribute-${normalizeGraphKey(row.key)}-${normalizeGraphKey(attr.name || index)}`,
      attr.name || t('属性{0}', [index + 1]),
      t('属性'),
      [attr.type, flags.join(' / '), attr.description].filter(Boolean).join(' · '),
      row,
      'attribute',
    )
  })
}

function normalizeCandidateObjectAttributes(item = {}) {
  const rows = Array.isArray(item.attributes)
    ? item.attributes
    : Array.isArray(item.properties)
      ? item.properties
      : []
  return rows.map(attr => ({
    name: attr.display_name || attr.displayName || attr.name || attr.field_name || attr.fieldName || '',
    type: attr.data_type || attr.dataType || attr.type || '',
    is_identifier: Boolean(attr.is_identifier || attr.is_primary_key || attr.is_pk),
    is_required: Boolean(attr.is_required || attr.required),
    description: attr.definition || attr.description || '',
  })).filter(attr => attr.name)
}

function createInfoMindmapNode(id, label, kind = '', detail = '', row = null, role = 'info') {
  return {
    id,
    type: 'info',
    data: {
      role,
      label: compactMindmapText(label, 34),
      kind,
      detail: compactMindmapText(detail, 48),
      row,
    },
    children: [],
  }
}

function buildAssetPreviewChildNodes(row = {}) {
  return [
    createInfoMindmapNode(
      `preview-source-${normalizeGraphKey(row.sourceLabel || row.title)}`,
      formatKnowledgeSourceLabel(row),
      t('来源依据'),
      row.summary || t('可回到来源核对依据'),
      row,
      'evidence',
    ),
    createInfoMindmapNode(
      `preview-reference-${normalizeGraphKey(row.title)}`,
      resolveKnowledgePreviewReferenceLabel(row),
      t('本体引用'),
      resolveKnowledgePreviewReferenceDetail(row),
      row,
      'ontology',
    ),
    createInfoMindmapNode(
      `preview-question-${normalizeGraphKey(row.title)}`,
      resolveKnowledgePreviewQuestionLabel(row),
      t('业务问题'),
      resolveKnowledgePreviewQuestionDetail(row),
      row,
      'question-partial',
    ),
  ]
}

function resolveKnowledgePreviewReferenceLabel(row = {}) {
  const targets = row.status?.targets || []
  const first = targets[0]
  if (first) return compactMindmapText(first.targetKey, 18)
  return t('暂无落点')
}

function resolveKnowledgePreviewReferenceDetail(row = {}) {
  const targets = row.status?.targets || []
  if (!targets.length) return t('还没有本体引用它，仍是候选')
  const labels = uniqueStrings(targets.map(target => target.targetTypeLabel)).join(' / ')
  return t('{0}：共 {1} 处落点', [labels, targets.length])
}

function resolveKnowledgePreviewQuestionLabel(row = {}) {
  const relatedQuestions = questionRows.value.filter(question => isQuestionRelatedToRow(question, row))
  if (relatedQuestions.length) return compactMindmapText(relatedQuestions[0].title, 18)
  return t('待关联问题')
}

function resolveKnowledgePreviewQuestionDetail(row = {}) {
  const relatedQuestions = questionRows.value.filter(question => isQuestionRelatedToRow(question, row))
  if (relatedQuestions.length) return t('{0} 个业务问题相关', [relatedQuestions.length])
  return t('可补充问题锚点')
}

function buildAssetEvidenceBranchNodes(row = {}) {
  const nodes = []
  if (hasRealEvidenceSource(row)) {
    nodes.push(createInfoMindmapNode(
      `source-${normalizeGraphKey(row.sourceLabel)}`,
      formatKnowledgeSourceLabel(row),
      t('来源'),
      row.summary || t('作为当前知识的抽取依据'),
      row,
      'evidence',
    ))
  }
  const evidenceRefs = normalizeGraphList(row.payload?.evidence_refs || row.payload?.evidenceRefs)
  for (const ref of evidenceRefs.slice(0, 6)) {
    nodes.push(createInfoMindmapNode(
      `evidence-${normalizeGraphKey(displayValue(ref))}`,
      displayValue(ref),
      t('依据片段'),
      t('可回到来源查看'),
      row,
      'evidence',
    ))
  }
  if (!nodes.length) {
    nodes.push(createInfoMindmapNode('source-empty', t('暂无明确来源'), t('待补依据'), t('建议补充文档、字段或会话依据'), row, 'gap'))
  }
  return nodes
}

function buildAssetRelatedBranchNodes(row = {}) {
  const nodes = []
  const entityIndex = buildKnowledgeEntityIndex(knowledgeRows.value)
  const relatedLabels = resolveKnowledgeRelatedConceptLabels(row)
  for (const label of relatedLabels.slice(0, 8)) {
    const matchedRows = Array.from(entityIndex.get(normalizeKnowledgeEntityName(label)) || [])
      .map(key => knowledgeRows.value.find(item => item.key === key))
      .filter(Boolean)
      .filter(item => item.key !== row.key)
    if (matchedRows.length) {
      nodes.push(...matchedRows.slice(0, 3).map(item => createAssetMindmapNode(item, 'related')))
    } else {
      nodes.push(createInfoMindmapNode(`related-${normalizeGraphKey(label)}`, label, t('相关概念'), t('当前没有对应的知识实体'), row))
    }
  }
  if (row.assetType === 'relation') {
    for (const label of [resolveKnowledgeRelationSubject(row.payload), resolveKnowledgeRelationObject(row.payload)].filter(Boolean)) {
      nodes.push(createInfoMindmapNode(`relation-end-${normalizeGraphKey(label)}`, label, t('关系两端'), t('关系连接的业务概念'), row))
    }
  }
  nodes.push(...buildAssetInfluenceBranchNodes(row))
  return uniqueMindmapNodes(nodes).slice(0, 10)
}

function buildAssetOntologyBranchNodes(row = {}) {
  const nodes = []
  const classes = Array.isArray(props.ontologyData?.classes) ? props.ontologyData.classes : []
  const relationships = Array.isArray(props.ontologyData?.relationships) ? props.ontologyData.relationships : []
  // 落点来自 ontology_knowledge_references（后端随资产回传）：它是事实，不猜、不按名字匹配
  for (const target of (row.status?.targets || []).slice(0, 10)) {
    const isRelation = target.targetType === 'relation' || target.targetType === 'relationship'
    const matched = isRelation
      ? (relationships.find(item => relationIdentity(item) === target.targetKey) || {})
      : (classes.find(item => ontologyClassMatches(item, target.targetKey)) || {})
    const label = isRelation
      ? (matched.edge_alias || matched.name_zh || matched.edge_name || target.targetKey)
      : (matched.class_alias || matched.alias || matched.name_zh || target.targetKey)
    nodes.push(createInfoMindmapNode(
      `ontology-target-${normalizeGraphKey(`${target.targetType}-${target.targetKey}`)}`,
      label,
      target.targetTypeLabel || t('本体落点'),
      target.referenceRoleLabel || t('作为本体依据'),
      row,
      'ontology',
    ))
  }
  for (const hint of normalizeGraphList(row.mappingHints).slice(0, 4)) {
    nodes.push(createInfoMindmapNode(`mapping-${normalizeGraphKey(displayValue(hint))}`, displayValue(hint), t('影响字段映射'), t('可能进入字段绑定'), row, 'mapping'))
  }
  if (!nodes.length) nodes.push(createInfoMindmapNode('reference-empty', t('仍是候选'), t('本体落点'), t('还没有被本体引用；可让 AI 基于该资产建模，或在页面中手动调整'), row, 'gap'))
  return nodes
}

function buildAssetInfluenceBranchNodes(row = {}) {
  const nodes = []
  for (const rule of normalizeGraphList(row.usedByRules).slice(0, 4)) {
    nodes.push(createInfoMindmapNode(`rule-${normalizeGraphKey(displayValue(rule))}`, displayValue(rule), t('影响规则'), t('被规则使用'), row, 'rule'))
  }
  for (const flow of normalizeGraphList(row.referencedByFlows).slice(0, 4)) {
    nodes.push(createInfoMindmapNode(`flow-${normalizeGraphKey(displayValue(flow))}`, displayValue(flow), t('支撑业务流程'), t('被流程引用'), row, 'flow'))
  }
  return nodes
}

function buildBusinessQuestionMindmapNodes(row = {}) {
  const questions = questionRows.value.filter(question => isQuestionRelatedToRow(question, row))
  const nodes = questions.slice(0, 6).map(question => {
    const status = normalizeQuestionStatus(resolveQuestionStatus(question.payload))
    const statusText = questionStatusLabel(status)
    return {
      ...createAssetMindmapNode(question, `question-${status}`),
      data: {
        ...createAssetMindmapNode(question, `question-${status}`).data,
        kind: statusText,
        detail: question.summary || statusText,
        groupKey: status,
      },
      children: [
        ...resolveBusinessQuestionRequirements(question.payload).slice(0, 4).map(requirement => createInfoMindmapNode(
          `question-requirement-${normalizeGraphKey(question.key)}-${normalizeGraphKey(requirement.label)}`,
          requirement.label,
          requirement.typeLabel,
          requirement.supported ? t('可回答') : t('部分可答'),
          question,
          requirement.supported ? 'question-supported' : 'question-partial',
        )),
        ...resolveBusinessQuestionGapNodes(question.payload).slice(0, 4).map(gap => createInfoMindmapNode(
          `question-gap-${normalizeGraphKey(question.key)}-${normalizeGraphKey(gap.label)}`,
          gap.label,
          gap.type,
          t('补齐后重新验证'),
          question,
          'gap',
        )),
      ],
    }
  })
  if (!nodes.length) nodes.push(createInfoMindmapNode('question-empty', t('暂无关联业务问题'), t('待验证'), t('建立问题引用后会显示支撑链路'), row, 'question-partial'))
  return nodes
}

function renderKnowledgeMindmap() {
  if (!x6MindmapModel.value?.nodes?.length || !knowledgeX6Ref.value) {
    destroyKnowledgeMindmap()
    return
  }
  if (initializeDefaultKnowledgeCollapse()) {
    nextTick(() => renderKnowledgeMindmap())
    return
  }
  if (!knowledgeX6Graph) knowledgeX6Graph = createKnowledgeX6Graph()
  knowledgeX6Graph.resetCells([
    ...x6MindmapModel.value.nodes.map(node => knowledgeX6Graph.createNode(createKnowledgeX6Node(node))),
    ...x6MindmapModel.value.edges.map(edge => knowledgeX6Graph.createEdge(createKnowledgeX6Edge(edge))),
  ])
  nextTick(() => {
    knowledgeX6Graph?.resize?.()
    setKnowledgeMindmapZoom(KNOWLEDGE_MINDMAP_DEFAULT_ZOOM)
    const focusedNodeId = resolveFocusedKnowledgeMindmapNodeId()
    fitKnowledgeMindmapView(focusedNodeId)
  })
}

function initializeDefaultKnowledgeCollapse() {
  if (props.focusedAssetKey || props.focusedAssetType) return false
  if (collapsedKnowledgeMindmapNodeIds.value.size) return false
  collapsedKnowledgeMindmapNodeIds.value = new Set(
    x6MindmapModel.value.nodes
      .filter(node => node.depth === 1 && node.id !== 'group-type-object' && Number(node.originalChildrenCount || 0) > 0)
      .map(node => node.id),
  )
  return true
}

function destroyKnowledgeMindmap() {
  if (!knowledgeX6Graph) return
  knowledgeX6Graph.dispose?.()
  knowledgeX6Graph = null
}

function zoomKnowledgeMindmap(step) {
  setKnowledgeMindmapZoom(knowledgeMindmapZoom.value + step)
}

function resetKnowledgeMindmapZoom() {
  setKnowledgeMindmapZoom(KNOWLEDGE_MINDMAP_DEFAULT_ZOOM)
  fitKnowledgeMindmapView()
}

function setKnowledgeMindmapZoom(value) {
  const nextZoom = clampNumber(value, KNOWLEDGE_MINDMAP_MIN_ZOOM, KNOWLEDGE_MINDMAP_MAX_ZOOM)
  knowledgeMindmapZoom.value = nextZoom
  knowledgeX6Graph?.zoomTo(nextZoom, { absolute: true })
}

function fitKnowledgeMindmapView(focusedNodeId = '') {
  if (focusedNodeId) {
    const node = knowledgeX6Graph?.getCellById?.(focusedNodeId)
    if (node) {
      knowledgeX6Graph?.centerCell?.(node)
      return
    }
  }
  knowledgeX6Graph?.centerContent()
  knowledgeX6Graph?.positionContent('left', { padding: { left: 64, right: 80, top: 72, bottom: 72 } })
  knowledgeX6Graph?.translateBy(64, 0)
}

function createKnowledgeX6Graph() {
  const nextGraph = new Graph({
    container: knowledgeX6Ref.value,
    autoResize: true,
    background: { color: 'transparent' },
    grid: false,
    panning: true,
    interacting: { nodeMovable: false, edgeMovable: false, magnetConnectable: false },
    mousewheel: {
      enabled: true,
      modifiers: [],
      factor: 1.18,
      minScale: KNOWLEDGE_MINDMAP_MIN_ZOOM,
      maxScale: KNOWLEDGE_MINDMAP_MAX_ZOOM,
      zoomAtMousePosition: true,
    },
    connecting: {
      router: { name: 'normal' },
      connector: { name: 'smooth', args: { direction: 'H' } },
      anchor: 'center',
      connectionPoint: 'boundary',
    },
  })
  nextGraph.on('node:click', ({ node, e }) => {
    const action = e?.target?.getAttribute?.('data-action')
    if (action === 'toggle') {
      toggleKnowledgeMindmapNode(node.id)
      return
    }
    handleKnowledgeMindmapNodeSelect(node.getData()?.bizPayload || {})
  })
  nextGraph.on('scale', ({ sx }) => {
    knowledgeMindmapZoom.value = clampNumber(sx, KNOWLEDGE_MINDMAP_MIN_ZOOM, KNOWLEDGE_MINDMAP_MAX_ZOOM)
  })
  return nextGraph
}

function handleKnowledgeMindmapNodeSelect(data = {}) {
  const row = data.row
  if (!row) {
    if (data.role === 'group' && data.groupKey === 'canonical') {
      selectedKnowledgeNodeId.value = 'group-canonical-entities'
      emit('open-detail', {
        type: 'knowledge-group',
        key: 'knowledge-canonical-entities',
        title: t('融合主实体'),
        kind: '项目语义主干',
        defaultDrawerTab: 'detail',
        payload: {
          assetType: 'canonical',
          rows: canonicalRows.value.map(item => item.payload),
        },
      })
      return
    }
    if (data.role === 'group' && data.groupKey && typeMeta[data.groupKey]) {
      selectedKnowledgeNodeId.value = `group-type-${data.groupKey}`
      emit('open-detail', {
        type: 'knowledge-group',
        key: `knowledge-${typeMeta[data.groupKey].group}`,
        title: typeMeta[data.groupKey].title,
        kind: '知识资产分类',
        defaultDrawerTab: 'detail',
        payload: {
          assetType: data.groupKey,
          rows: assetRows.value.filter(item => item.assetType === data.groupKey).map(item => item.payload),
        },
      })
    }
    return
  }
  selectedKnowledgeNodeId.value = row.key
  openAsset(row)
}

function applyKnowledgeTreeFocus() {
  const assetType = focusedKnowledgeAssetType.value
  const assetKey = props.focusedAssetKey
  if (assetType && !typeMeta[assetType]) return
  if (assetType && !assetKey) {
    const focusedGroupId = `group-type-${assetType}`
    selectedKnowledgeNodeId.value = `group-type-${assetType}`
    collapsedKnowledgeMindmapNodeIds.value = buildCollapsedKnowledgeMindmapNodeSet(focusedGroupId)
    nextTick(() => {
      renderKnowledgeMindmap()
      fitKnowledgeMindmapView(focusedGroupId)
    })
    return
  }
  if (assetKey) {
    selectedKnowledgeNodeId.value = assetKey
    const focusedGroupId = assetType ? `group-type-${assetType}` : ''
    if (focusedGroupId) {
      collapsedKnowledgeMindmapNodeIds.value = buildCollapsedKnowledgeMindmapNodeSet(focusedGroupId)
      nextTick(() => {
        renderKnowledgeMindmap()
        fitKnowledgeMindmapView(assetKey)
      })
    }
  }
}

function buildCollapsedKnowledgeMindmapNodeSet(openGroupId = '') {
  const collapsedIds = []
  if (canonicalRows.value.length && openGroupId !== 'group-canonical-entities') {
    collapsedIds.push('group-canonical-entities')
  }
  for (const [assetType] of Object.entries(typeMeta)) {
    const groupId = `group-type-${assetType}`
    if (groupId !== openGroupId) collapsedIds.push(groupId)
  }
  return new Set(collapsedIds)
}

function resolveFocusedKnowledgeMindmapNodeId() {
  if (selectedKnowledgeNodeId.value) {
    const matchedNode = x6MindmapModel.value.nodes.find(node => node.id === selectedKnowledgeNodeId.value || node.data?.row?.key === selectedKnowledgeNodeId.value)
    if (matchedNode) return matchedNode.id
  }
  if (focusedKnowledgeAssetType.value) {
    if (props.focusedAssetKey) {
      const matchedNode = x6MindmapModel.value.nodes.find(node => node.data?.row?.key === props.focusedAssetKey)
      if (matchedNode) return matchedNode.id
    }
    return `group-type-${focusedKnowledgeAssetType.value}`
  }
  return ''
}

function toggleKnowledgeMindmapNode(nodeId = '') {
  const target = findMindmapNode(knowledgeMindmapTree.value, nodeId)
  if (!target?.children?.length) return
  const nextCollapsed = new Set(collapsedKnowledgeMindmapNodeIds.value)
  if (nextCollapsed.has(nodeId)) nextCollapsed.delete(nodeId)
  else nextCollapsed.add(nodeId)
  collapsedKnowledgeMindmapNodeIds.value = nextCollapsed
  renderKnowledgeMindmap()
}

function buildX6MindmapModel(tree = null) {
  if (!tree) return { nodes: [], edges: [] }
  const layoutTree = cloneMindmapTree(tree)
  const laidOutTree = layoutKnowledgeMindmapTree(layoutTree)
  const nodes = []
  const edges = []
  collectKnowledgeMindmapCells(laidOutTree, nodes, edges)
  return { nodes, edges }
}

function cloneMindmapTree(node = null) {
  if (!node) return null
  const data = node.data || {}
  const collapsed = collapsedKnowledgeMindmapNodeIds.value.has(node.id)
  return {
    ...node,
    direction: 'right',
    data: { ...data, collapsed },
    children: collapsed ? [] : (node.children || []).map(child => cloneMindmapTree(child)).filter(Boolean),
    originalChildrenCount: (node.children || []).length,
  }
}

function layoutKnowledgeMindmapTree(root = null) {
  if (!root) return null
  assignKnowledgeMindmapSizes(root)
  assignKnowledgeMindmapSubtreeHeight(root)
  placeKnowledgeMindmapNode(root, KNOWLEDGE_MINDMAP_ROOT_X, KNOWLEDGE_MINDMAP_ROOT_Y)
  return root
}

function assignKnowledgeMindmapSizes(node) {
  const size = knowledgeMindmapNodeSize(node)
  node.width = size.width
  node.height = size.height
  ;(node.children || []).forEach(assignKnowledgeMindmapSizes)
}

function assignKnowledgeMindmapSubtreeHeight(node) {
  if (!node.children?.length) {
    node.subtreeHeight = node.height
    return node.subtreeHeight
  }
  const childrenHeight = node.children.reduce((total, child, index) => {
    return total + assignKnowledgeMindmapSubtreeHeight(child) + (index ? KNOWLEDGE_MINDMAP_SIBLING_GAP : 0)
  }, 0)
  node.subtreeHeight = Math.max(node.height, childrenHeight)
  return node.subtreeHeight
}

function placeKnowledgeMindmapNode(node, x, centerY) {
  node.x = x
  node.y = centerY - node.height / 2
  if (!node.children?.length) return
  let cursorY = centerY - node.subtreeHeight / 2
  for (const child of node.children) {
    const childCenterY = cursorY + child.subtreeHeight / 2
    placeKnowledgeMindmapNode(child, x + node.width + KNOWLEDGE_MINDMAP_LAYER_GAP, childCenterY)
    cursorY += child.subtreeHeight + KNOWLEDGE_MINDMAP_SIBLING_GAP
  }
}

function collectKnowledgeMindmapCells(node, nodes, edges, parent = null, depth = 0) {
  node.depth = depth
  nodes.push(node)
  if (parent) {
    edges.push({
      id: `knowledge-edge-${parent.id}-${node.id}`,
      source: parent.id,
      target: node.id,
      groupKey: node.data?.groupKey || parent.data?.groupKey || '',
      role: node.data?.role || '',
    })
  }
  ;(node.children || []).forEach(child => collectKnowledgeMindmapCells(child, nodes, edges, node, depth + 1))
}

function createKnowledgeX6Node(node = {}) {
  const data = node.data || {}
  const style = knowledgeMindmapNodeStyle(node)
  const hasChildren = Number(node.originalChildrenCount || 0) > 0
  const isCollapsed = data.collapsed === true
  const isSelected = data.row?.key === selectedKnowledgeNodeId.value
  const toggleX = node.width - 18
  const toggleLabelText = isCollapsed ? String(node.originalChildrenCount || '') : ''
  const config = {
    id: node.id,
    shape: 'rect',
    x: node.x,
    y: node.y,
    width: node.width,
    height: node.height,
    zIndex: 2,
    data: {
      bizPayload: data,
      direction: 'right',
    },
    attrs: {
      body: {
        fill: style.fill,
        stroke: style.stroke,
        strokeWidth: style.strokeWidth,
        rx: style.radius,
        ry: style.radius,
        refWidth: '100%',
        refHeight: '100%',
        filter: style.filter,
      },
      label: {
        text: knowledgeMindmapNodeText(node),
        fill: style.color,
        fontSize: style.fontSize,
        fontWeight: style.fontWeight,
        refX: style.labelX,
        refY: '50%',
        textAnchor: 'start',
        textVerticalAnchor: 'middle',
        lineHeight: 18,
        textWrap: {
          width: node.width - style.labelX - (hasChildren ? 34 : 14),
          height: node.height - 8,
          ellipsis: true,
        },
      },
    },
    markup: [
      { tagName: 'rect', selector: 'body' },
      { tagName: 'text', selector: 'label' },
    ],
  }
  if (hasChildren) {
    config.attrs.toggleBackground = {
      cx: toggleX,
      cy: node.height / 2,
      r: 12,
      fill: '#ffffff',
      stroke: style.toggleStroke,
      strokeWidth: 1.5,
      cursor: 'pointer',
      class: 'knowledge-mindmap-toggle',
      'data-action': 'toggle',
    }
    config.attrs.toggleIconHorizontal = {
      x1: toggleX - 5.5,
      y1: node.height / 2,
      x2: toggleX + 5.5,
      y2: node.height / 2,
      stroke: toggleLabelText ? 'transparent' : style.toggleColor,
      strokeWidth: 1.9,
      strokeLinecap: 'round',
      cursor: 'pointer',
      class: 'knowledge-mindmap-toggle',
      'data-action': 'toggle',
    }
    config.attrs.toggleIconVertical = {
      x1: toggleX,
      y1: node.height / 2 - 5.5,
      x2: toggleX,
      y2: node.height / 2 + 5.5,
      stroke: 'transparent',
      strokeWidth: 1.9,
      strokeLinecap: 'round',
      cursor: 'pointer',
      class: 'knowledge-mindmap-toggle',
      'data-action': 'toggle',
    }
    config.attrs.toggleLabel = {
      text: toggleLabelText,
      refX: toggleX,
      refY: node.height / 2,
      fill: style.toggleColor,
      fontSize: node.originalChildrenCount > 9 ? 9 : 10,
      fontWeight: 700,
      textAnchor: 'middle',
      textVerticalAnchor: 'middle',
      cursor: 'pointer',
      class: 'knowledge-mindmap-toggle',
      'data-action': 'toggle',
    }
    config.markup.push(
      { tagName: 'circle', selector: 'toggleBackground' },
      { tagName: 'line', selector: 'toggleIconHorizontal' },
      { tagName: 'line', selector: 'toggleIconVertical' },
      { tagName: 'text', selector: 'toggleLabel' },
    )
  }
  return config
}

function createKnowledgeX6Edge(edge = {}) {
  const style = knowledgeMindmapEdgeStyle(edge)
  return {
    id: edge.id,
    source: { cell: edge.source, anchor: { name: 'right' }, connectionPoint: 'boundary' },
    target: { cell: edge.target, anchor: { name: 'left' }, connectionPoint: 'boundary' },
    zIndex: 1,
    attrs: {
      line: {
        stroke: style.stroke,
        strokeWidth: 2,
        targetMarker: null,
        strokeLinecap: 'round',
      },
    },
    connector: { name: 'smooth', args: { direction: 'H' } },
    router: { name: 'normal' },
  }
}

function knowledgeMindmapNodeText(node = {}) {
  const data = node.data || {}
  if (node.type === 'root') return compactMindmapText(data.label || t('知识'), 8)
  if (node.type === 'group') return compactNodeText('', compactMindmapText(data.label, 18), data.kind)
  if (node.type === 'asset') return compactMindmapText(data.label, 28)
  if (data.role === 'attribute') return compactMindmapText(data.label || data.detail || t('属性'), 30)
  return compactNodeText(data.kind, compactMindmapText(data.label || data.detail, 30), data.detail)
}

function knowledgeMindmapNodeSize(node = {}) {
  const textLength = displayValue(knowledgeMindmapNodeText(node)).length
  if (node.type === 'root') return { width: 150, height: 48 }
  if (node.type === 'group') return { width: 154, height: 40 }
  if (node.type === 'asset') return { width: 272, height: textLength > 26 ? 60 : 46 }
  if (node.type === 'info') return { width: Math.min(360, Math.max(188, textLength * 8 + 40)), height: textLength > 42 ? 48 : 34 }
  return { width: 180, height: 40 }
}

function knowledgeMindmapNodeStyle(node = {}) {
  const data = node.data || {}
  const isSelected = node.id === selectedKnowledgeNodeId.value || data.row?.key === selectedKnowledgeNodeId.value
  if (node.type === 'root') {
    return {
      fill: '#4f46e5',
      color: '#ffffff',
      stroke: '#4f46e5',
      strokeWidth: 1,
      radius: 8,
      fontSize: 17,
      fontWeight: 'bold',
      labelX: 18,
      toggleStroke: '#c7d2fe',
      toggleColor: '#4f46e5',
      filter: 'drop-shadow(0 10px 22px rgba(79, 70, 229, 0.2))',
    }
  }
  if (node.type === 'group') {
    const groupStyle = knowledgeMindmapGroupStyle(data.groupKey)
    return {
      fill: isSelected ? '#eef2ff' : groupStyle.fill,
      color: groupStyle.color,
      stroke: isSelected ? '#818cf8' : groupStyle.stroke,
      strokeWidth: isSelected ? 1.8 : 1.2,
      radius: 8,
      fontSize: 15,
      fontWeight: 'bold',
      labelX: 14,
      toggleStroke: groupStyle.stroke,
      toggleColor: groupStyle.color,
      filter: isSelected ? 'drop-shadow(0 0 0 3px rgba(129, 140, 248, 0.18))' : undefined,
    }
  }
  const roleStyle = knowledgeMindmapRoleStyle(data.role, data.groupKey)
  return {
    fill: isSelected ? '#eef2ff' : roleStyle.fill,
    color: roleStyle.color,
    stroke: isSelected ? '#818cf8' : roleStyle.stroke,
    strokeWidth: isSelected ? 1.8 : 1,
    radius: 8,
    fontSize: 13,
    fontWeight: 'bold',
    labelX: 14,
    toggleStroke: roleStyle.stroke,
    toggleColor: roleStyle.color,
    filter: isSelected ? 'drop-shadow(0 0 0 3px rgba(129, 140, 248, 0.18))' : undefined,
  }
}

function knowledgeMindmapGroupStyle(groupKey = '') {
  const map = {
    pending: { fill: '#f8fafc', stroke: '#cbd5e1', color: '#475569' },
    accepted: { fill: '#f0fdfa', stroke: '#99f6e4', color: '#0f766e' },
    conflict: { fill: '#fff7f7', stroke: '#fecaca', color: '#b91c1c' },
    sources: { fill: '#f8fafc', stroke: '#cbd5e1', color: '#475569' },
    related: { fill: '#eff6ff', stroke: '#bfdbfe', color: '#1d4ed8' },
    reference: { fill: '#f0fdfa', stroke: '#99f6e4', color: '#0f766e' },
    questions: { fill: '#fff1f2', stroke: '#fecdd3', color: '#be123c' },
    object: { fill: '#eff6ff', stroke: '#bfdbfe', color: '#1d4ed8' },
  }
  return map[groupKey] || { fill: '#f8faff', stroke: '#c7d2fe', color: '#4338ca' }
}

function knowledgeMindmapRoleStyle(role = '', groupKey = '') {
  const map = {
    evidence: { fill: '#ffffff', stroke: '#dbe3f0', color: '#334155' },
    ontology: { fill: '#f0fdfa', stroke: '#99f6e4', color: '#0f766e' },
    mapping: { fill: '#faf5ff', stroke: '#ddd6fe', color: '#6d28d9' },
    attribute: { fill: '#f8fafc', stroke: '#cbd5e1', color: '#475569' },
    rule: { fill: '#fffbeb', stroke: '#fde68a', color: '#92400e' },
    flow: { fill: '#f0fdf4', stroke: '#bbf7d0', color: '#047857' },
    gap: { fill: '#fff7f7', stroke: '#fecaca', color: '#b91c1c' },
    'question-supported': { fill: '#ecfdf5', stroke: '#86efac', color: '#047857' },
    'question-partial': { fill: '#fff7ed', stroke: '#fed7aa', color: '#b45309' },
  }
  return map[role] || knowledgeMindmapGroupStyle(groupKey)
}

function knowledgeMindmapEdgeStyle(edge = {}) {
  const map = {
    sources: '#94a3b8',
    related: '#93c5fd',
    reference: '#5eead4',
    questions: '#fda4af',
    conflict: '#fca5a5',
    accepted: '#5eead4',
    pending: '#cbd5e1',
  }
  return { stroke: map[edge.groupKey] || map[edge.role] || '#a5b4fc' }
}

function findMindmapNode(node = null, nodeId = '') {
  if (!node) return null
  if (node.id === nodeId) return node
  for (const child of node.children || []) {
    const found = findMindmapNode(child, nodeId)
    if (found) return found
  }
  return null
}

function compactNodeText(kind = '', label = '', detail = '') {
  return [kind, label, detail].filter(Boolean).join('\n')
}

function compactMindmapText(value = '', maxLength = 32) {
  const text = displayValue(value).replace(/\s+/g, ' ').trim()
  if (!text) return ''
  return text.length <= maxLength ? text : `${text.slice(0, Math.max(0, maxLength - 1))}…`
}

function buildKnowledgeEntityIndex(rows = []) {
  const index = new Map()
  for (const row of rows) {
    for (const label of resolveKnowledgeEntityLabels(row)) {
      const normalized = normalizeKnowledgeEntityName(label)
      if (!normalized) continue
      if (!index.has(normalized)) index.set(normalized, new Set())
      index.get(normalized).add(row.key)
    }
  }
  return index
}

function resolveAssetTitle(item = {}, assetType = '') {
  if (assetType === 'term') return item.term || item.name || item.displayName || item.display_name || ''
  if (assetType === 'relation') {
    const subject = resolveKnowledgeRelationSubject(item)
    const object = resolveKnowledgeRelationObject(item)
    const predicate = item.predicate || item.name || item.displayName || item.display_name || ''
    return subject && object && predicate ? `${subject} ${predicate} ${object}` : predicate
  }
  if (assetType === 'question') return item.question || item.question_text || item.title || item.name || ''
  return item.displayName || item.display_name || item.canonicalName || item.canonical_name || item.name || item.rule_name || item.flow_name || item.title || ''
}

function resolveSourceLabel(item = {}) {
  const source = item.source || item.source_name || item.document_name || item.datasource_name || item.evidence_source || ''
  if (source) return String(source)
  const kind = item.source_kind || item.sourceKind || ''
  if (kind === 'datasource') return item.table_name || item.tableName || item.datasource_label || ''
  if (kind === 'document') return item.file_name || item.fileName || item.document_title || ''
  return ''
}

function formatKnowledgeSourceLabel(row = {}) {
  const label = row.sourceLabel || ''
  if (label && !isTechnicalEvidenceText(label)) return label
  const sourceKind = String(row.payload?.source_kind || row.payload?.sourceKind || '').toLowerCase()
  if (sourceKind.includes('document') || sourceKind.includes('file')) return t('上传文档')
  if (sourceKind.includes('datasource') || sourceKind.includes('table') || row.payload?.datasource_id) return t('数据来源结构识别')
  return t('AI 知识抽取')
}

function isTechnicalEvidenceText(value = '') {
  return /(?:datasource|table|column|FK|referenced_by|evidence_refs|source_ref|schema|crm_|__|\[object Object\])/i.test(String(value || ''))
}

function hasRealEvidenceSource(row = {}) {
  return Boolean(String(row.sourceLabel || '').trim())
}

function resolveReferenceStatusLabel(item = {}) {
  // 状态是唯一对外口径（已废弃 > 已采纳 > 候选）：不再另外造一套「已引用/未引用」说法
  return knowledgeAssetStatus(item).effectiveLabel
}

function resolveKnowledgeMappingHints(item = {}) {
  return normalizeGraphList(
    item.mappingHints
      || item.mapping_hints
      || item.field_mapping_hints
      || item.suggested_mappings
      || item.ontologyReferences?.mappingHints
      || item.ontologyReferences?.mapping_hints
      || item.field_mapping_hint,
  )
}

function resolveKnowledgeRuleRefs(item = {}) {
  return normalizeGraphList(
    item.usedByRules
      || item.used_by_rules
      || item.rule_refs
      || item.related_rules
      || item.ontologyReferences?.usedByRules
      || item.ontologyReferences?.used_by_rules,
  )
}

function resolveKnowledgeFlowRefs(item = {}) {
  return normalizeGraphList(
    item.referencedByFlows
      || item.referenced_by_flows
      || item.flow_refs
      || item.related_flows
      || item.ontologyReferences?.referencedByFlows
      || item.ontologyReferences?.referenced_by_flows,
  )
}

function resolveKnowledgeEntityLabels(row = {}) {
  const item = row.payload || {}
  return normalizeGraphList([
    row.title,
    item.name,
    item.displayName,
    item.display_name,
    item.canonicalName,
    item.canonical_name,
    item.term,
    item.english_name,
    item.name_en,
    ...(Array.isArray(item.aliases) ? item.aliases : []),
    ...(Array.isArray(item.synonyms) ? item.synonyms : []),
  ])
}

function resolveKnowledgeRelatedConceptLabels(row = {}) {
  const item = row.payload || {}
  const refs = row.ontologyReferences || {}
  return normalizeGraphList([
    resolveKnowledgeRelationSubject(item),
    resolveKnowledgeRelationObject(item),
    item.related_object_name,
    item.relatedObjectName,
    item.related_concept,
    item.relatedConcept,
    item.object_name,
    item.objectName,
    item.entity_name,
    item.entityName,
    item.target_object_name,
    item.targetObjectName,
    item.targetLabel,
    item.target_label,
    item.applicable_scope,
    item.scope,
    ...(Array.isArray(item.related_objects) ? item.related_objects : []),
    ...(Array.isArray(item.relatedObjects) ? item.relatedObjects : []),
    ...(Array.isArray(item.input_objects) ? item.input_objects : []),
    ...(Array.isArray(item.output_objects) ? item.output_objects : []),
    ...(Array.isArray(item.participants) ? item.participants : []),
    ...(Array.isArray(refs.classNames) ? refs.classNames : []),
    ...(Array.isArray(refs.class_names) ? refs.class_names : []),
  ])
}

function resolveKnowledgeRelationSubject(item = {}) {
  return item.subject_object_name
    || item.subjectObjectName
    || item.subject_name
    || item.subject
    || item.source_object_name
    || ''
}

function resolveKnowledgeRelationObject(item = {}) {
  return item.object_object_name
    || item.objectObjectName
    || item.object_name
    || item.object
    || item.target_object_name
    || ''
}

function isQuestionRelatedToRow(question = {}, row = {}) {
  const labels = resolveKnowledgeRelatedConceptLabels(question)
  const rowLabels = resolveKnowledgeEntityLabels(row).map(normalizeKnowledgeEntityName)
  return labels.some(label => rowLabels.includes(normalizeKnowledgeEntityName(label)))
    || normalizeGraphList([question.ontologyReferences?.classNames, question.ontologyReferences?.class_names]).some(label => rowLabels.includes(normalizeKnowledgeEntityName(label)))
}

function resolveBusinessQuestionRequirements(item = {}) {
  const refs = item.ontologyReferences || item.ontology_references || {}
  const sources = [
    { typeLabel: t('所需对象'), values: [item.required_objects, item.requiredObjects, refs.classNames, refs.class_names] },
    { typeLabel: t('所需属性'), values: [item.required_attributes, item.requiredAttributes] },
    { typeLabel: t('所需关系'), values: [item.required_relationships, item.requiredRelationships, item.required_relations, item.requiredRelations, refs.relationKey, refs.relation_key] },
    { typeLabel: t('所需字段映射'), values: [item.required_source_fields, item.requiredSourceFields, item.required_mappings, item.requiredMappings] },
    { typeLabel: t('所需规则'), values: [item.required_rules, item.requiredRules, item.required_metrics, item.requiredMetrics] },
  ]
  return sources.flatMap(source => source.values.flatMap(value => normalizeGraphList(value)).map(value => ({
    typeLabel: source.typeLabel,
    label: displayValue(value),
    supported: isBusinessQuestionRequirementSupported(value, refs),
  }))).filter(item => item.label)
}

function resolveBusinessQuestionGapNodes(item = {}) {
  const gapSources = [
    [t('缺对象'), item.missing_objects || item.missingObjects || item.missing_entities || item.missingEntities],
    [t('缺属性'), item.missing_attributes || item.missingAttributes],
    [t('缺关系'), item.missing_relationships || item.missingRelationships || item.missing_relations || item.missingRelations],
    [t('缺字段映射'), item.missing_mappings || item.missingMappings || item.missing_source_fields || item.missingSourceFields],
    [t('缺规则'), item.missing_rules || item.missingRules],
    [t('缺依据'), item.missing_evidence || item.missingEvidence],
  ]
  return gapSources.flatMap(([type, value]) => normalizeGraphList(value).map(item => ({ type, label: displayValue(item) }))).filter(item => item.label)
}

function isBusinessQuestionRequirementSupported(value, refs = {}) {
  const label = normalizeKnowledgeEntityName(displayValue(value))
  if (!label) return false
  return normalizeGraphList([refs.classNames, refs.class_names, refs.relationKey, refs.relation_key, refs.targets])
    .some(item => normalizeKnowledgeEntityName(displayValue(item?.targetKey || item?.target_key || item)) === label)
}

function resolveQuestionStatus(question = {}) {
  return question.validation_status
    || question.validationStatus
    || question.latestValidation?.validation_status
    || question.latestValidation?.validationStatus
    || 'not_validated'
}

function normalizeQuestionStatus(status = '') {
  const value = String(status || '').toLowerCase()
  if (value === 'answerable' || value === 'supported') return 'answerable'
  // 后端词表：partially_answerable / ambiguous 都是"有路径但有缺口"，统一落"部分可答"，
  // 与抽屉、业务问题列表同一口径（2026-10-24 修：旧实现把 ambiguous 误落成未验证）。
  if (value === 'partially_answerable' || value === 'partial' || value === 'ambiguous') return 'partial'
  if (value === 'not_answerable' || value === 'unanswerable' || value === 'missing' || value === 'failed') return 'not-answerable'
  return 'not-validated'
}

function questionStatusLabel(status = '') {
  const labels = {
    answerable: t('可回答'),
    partial: t('部分可答'),
    'not-answerable': t('不可回答'),
    'not-validated': t('未验证'),
  }
  return labels[status] || labels['not-validated']
}

function openAsset(row = {}) {
  if (row.assetType === 'question') {
    const questionId = row.payload?.question_id || row.payload?.questionId || row.payload?.id || row.title
    emit('open-detail', {
      type: 'business-question',
      key: row.key,
      title: row.title,
      kind: '业务问题',
      summary: row.summary,
      defaultDrawerTab: 'detail',
      questionId,
      payload: row.payload,
    })
    return
  }
  emit('open-detail', {
    type: 'knowledge-asset',
    key: row.key,
    title: row.title,
    kind: row.typeLabel,
    summary: row.summary,
    defaultDrawerTab: 'detail',
    payload: row.payload,
    knowledgeAssetType: row.assetType,
    ontologyReferences: row.ontologyReferences,
  })
}

function createKnowledgeAssetRow(item = {}, assetType = '', meta = {}) {
  const title = resolveAssetTitle(item, assetType)
  if (!title) return null
  return {
    key: `knowledge:${assetType}:${item.id || item.question_id || item.questionId || title}`,
    assetType,
    typeLabel: meta.title,
    tone: meta.tone,
    color: meta.color,
    title,
    summary: item.definition || item.description || item.sourceSummary || item.source_summary || item.evidence_summary || item.question_text || item.question || '',
    confidence: Number(item.confidence || item.score || 0),
    sourceLabel: resolveSourceLabel(item),
    referenceStatusLabel: resolveReferenceStatusLabel(item),
    payload: item,
    status: knowledgeAssetStatus(item),
    ontologyReferences: resolveKnowledgeReferences(item, item.ontologyReferences || item.ontology_references || {}),
    mappingHints: resolveKnowledgeMappingHints(item),
    usedByRules: resolveKnowledgeRuleRefs(item),
    referencedByFlows: resolveKnowledgeFlowRefs(item),
  }
}

function buildCanonicalKnowledgeRows(canonicalEntities = []) {
  return (Array.isArray(canonicalEntities) ? canonicalEntities : [])
    .map((entity, index) => {
      const assetType = String(entity.entity_type || entity.entityType || 'object').trim().toLowerCase()
      const meta = typeMeta[assetType] || { title: t('融合主实体'), tone: 'violet', color: '#4f46e5' }
      const title = entity.display_name || entity.displayName || entity.canonical_name || entity.canonicalName
      if (!title) return null
      const canonicalEntityId = entity.id || entity.canonical_entity_id || entity.canonicalEntityId || `row-${index}`
      const mergedAssetIds = Array.isArray(entity.merged_asset_ids)
        ? entity.merged_asset_ids
        : Array.isArray(entity.mergedAssetIds)
          ? entity.mergedAssetIds
          : []
      return {
        key: `knowledge:canonical:${canonicalEntityId}`,
        nodeType: 'canonical-entity',
        canonicalEntityId,
        canonicalEntity: entity,
        assetType,
        typeLabel: t('融合主实体'),
        tone: meta.tone,
        color: meta.color,
        title,
        summary: entity.merge_reason || entity.mergeReason || '',
        confidence: Number(entity.confidence || 0),
        sourceLabel: '',
        referenceStatusLabel: mergedAssetIds.length ? t('融合 {0} 项素材', [mergedAssetIds.length]) : t('融合主实体'),
        payload: entity,
        ontologyReferences: {},
        mappingHints: [],
        usedByRules: [],
        referencedByFlows: [],
      }
    })
    .filter(Boolean)
}

function relayoutKnowledgeGraph() {
  resetKnowledgeMindmapZoom()
}

function fitKnowledgeGraph() {
  resetKnowledgeMindmapZoom()
}

function normalizeGraphList(value) {
  if (!value) return []
  if (Array.isArray(value)) return value.flatMap(item => normalizeGraphList(item)).filter(Boolean)
  if (typeof value === 'object') return Object.values(value).filter(Boolean)
  return [value].filter(Boolean)
}

function normalizeGraphKey(value = '') {
  return String(value || '')
    .trim()
    .replace(/\s+/g, '_')
    .replace(/[^\w\u4e00-\u9fa5.-]/g, '_')
    .slice(0, 80) || 'unknown'
}

function normalizeKnowledgeEntityName(value = '') {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[【】"'“”‘’()[\]{}]/g, '')
    .replace(/\s+/g, '')
}

function uniqueMindmapNodes(nodes = []) {
  const seen = new Set()
  return nodes.filter(node => {
    if (!node?.id || seen.has(node.id)) return false
    seen.add(node.id)
    return true
  })
}

function uniqueStrings(values = []) {
  return Array.from(new Set((values || []).map(value => String(value || '').trim()).filter(Boolean)))
}

function displayValue(value) {
  if (typeof value === 'string') return value
  return value?.label || value?.name || value?.title || value?.targetKey || value?.target_key || String(value || '')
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

function clampNumber(value, min, max) {
  const numberValue = Number(value)
  if (!Number.isFinite(numberValue)) return min
  return Math.min(max, Math.max(min, Number(numberValue.toFixed(2))))
}

defineExpose({
  fitKnowledgeGraph,
  relayoutKnowledgeGraph,
})
</script>

<template>
  <div class="knowledge-graph knowledge-mindmap">
    <!-- 顶栏由上层知识资产工作区统一渲染（视图 TAB 居中，不重复显示模块名），此处不再重复展示标题栏 -->
    <WorkbenchCanvasZoom
      :value="knowledgeMindmapZoom"
      :disabled="!knowledgeRows.length"
      :top="12"
      floating
      @zoom-out="zoomKnowledgeMindmap(-0.1)"
      @reset="resetKnowledgeMindmapZoom"
      @zoom-in="zoomKnowledgeMindmap(0.1)"
    />

    <div
      v-if="!knowledgeRows.length"
      class="knowledge-graph-empty"
    >
      <span>{{ $t('知识资产导图') }}</span>
      <strong>{{ $t('还没有可展示的知识资产') }}</strong>
      <p>{{ $t('上传文档或基于数据来源提取知识后，这里会按原地展开的方式组织为可理解的导图。') }}</p>
    </div>

    <div
      v-else
      ref="knowledgeX6Ref"
      class="knowledge-x6-mindmap"
    />
  </div>
</template>

<style scoped>
.knowledge-graph {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background:
    linear-gradient(#eef2f7 1px, transparent 1px),
    linear-gradient(90deg, #eef2f7 1px, transparent 1px),
    #fbfcff;
  background-size: 28px 28px;
}

.knowledge-x6-mindmap {
  width: 100%;
  min-height: 0;
  flex: 1;
  cursor: grab;
}

.knowledge-x6-mindmap:active {
  cursor: grabbing;
}

.knowledge-x6-mindmap :deep(.x6-node) {
  cursor: pointer;
}

.knowledge-x6-mindmap :deep(.knowledge-mindmap-toggle) {
  cursor: pointer;
}

.knowledge-graph-empty {
  height: 100%;
  min-height: 420px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 36px;
  text-align: center;
}

.knowledge-graph-empty span {
  color: #4f46e5;
  font-size: 12px;
  font-weight: 800;
}

.knowledge-graph-empty strong {
  color: #0f172a;
  font-size: 18px;
}

.knowledge-graph-empty p {
  max-width: 560px;
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 22px;
}
</style>
