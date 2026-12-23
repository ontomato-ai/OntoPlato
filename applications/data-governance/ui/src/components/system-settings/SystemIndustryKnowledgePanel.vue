<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import SemanticGraph2D from '@/components/SemanticGraph2D.vue'
import { useAuthzStore } from '@/stores/authz'
import { t } from '@/i18n'

const packs = ref([])
const selectedPackId = ref(null)
const loading = ref(false)
const saving = ref(false)
const importing = ref(false)
const generating = ref(false)
const showImportModal = ref(false)
const showGenerateModal = ref(false)
const importText = ref('')
const importOverwrite = ref(false)
const activeView = ref('graph')
const importMode = ref('normal')
const generationJob = ref(null)
const packSearchKeyword = ref('')
const packDetailCache = ref({})
const packDetailLoadingMap = ref({})
const packDetailErrorMap = ref({})
const showAssetEditor = ref(false)
const editingAsset = ref(null)
const assetSaving = ref(false)

const authzStore = useAuthzStore()
/**
 * 用户 2026-10-19：资产中心对普通用户**只读开放**（后端读取接口只要求登录），
 * 但本面板的写操作全部要求 `system.user.manage`：生成 / 导入 / **导出**（`GET /packs/{id}/export`
 * 同样带该权限依赖）/ 保存 / 停用启用 / 删除素材包 / 素材增删改。
 * 这里按权限收敛写入口，普通用户不再看到"点了必然 403"的按钮；超管走 hasSystemPermission 的旁路。
 */
const canManageIndustryKnowledge = computed(() => authzStore.hasSystemPermission('system.user.manage'))

const form = reactive({
  name: '',
  industry_id: '',
  description: '',
  status: 'published',
  tagsText: '',
})

const generateForm = reactive({
  industry_id: 'retail_ecommerce',
  industry_name: '零售电商',
  scenario: '售后服务',
  pack_key: '',
  source_policy: {
    use_model_knowledge: true,
    use_existing_packs: true,
    use_uploaded_materials: false,
  },
})

const assetForm = reactive({
  asset_key: '',
  asset_type: 'object',
  title: '',
  canonical_name: '',
  summary: '',
  status: 'active',
  tagsText: '',
  payloadText: '{}',
})

const selectedPackSummary = computed(() => packs.value.find(pack => Number(pack.id) === Number(selectedPackId.value)) || null)
const selectedPack = computed(() => {
  const summary = selectedPackSummary.value
  if (!summary) return null
  const detail = packDetailCache.value[String(summary.id)]
  return detail ? { ...summary, ...detail } : summary
})
const sortedPacks = computed(() => [...packs.value].sort(comparePacksForDisplay))
const filteredPacks = computed(() => {
  const keyword = packSearchKeyword.value.trim().toLowerCase()
  if (!keyword) return sortedPacks.value
  return sortedPacks.value.filter(pack => {
    const searchable = [
      pack.name,
      pack.pack_key,
      pack.industry_id,
      pack.description,
      ...(pack.tags || []),
      pack.source_summary?.scenario,
      formatPackSourceBadge(pack),
    ].filter(Boolean).join(' ').toLowerCase()
    return searchable.includes(keyword)
  })
})
const selectedAssets = computed(() => selectedPack.value?.assets || [])
const selectedPackDetailLoading = computed(() => Boolean(
  selectedPackId.value && packDetailLoadingMap.value[String(selectedPackId.value)],
))
const selectedPackDetailLoaded = computed(() => Boolean(
  selectedPackId.value && Array.isArray(packDetailCache.value[String(selectedPackId.value)]?.assets),
))
const selectedPackDetailError = computed(() => (
  selectedPackId.value ? packDetailErrorMap.value[String(selectedPackId.value)] || '' : ''
))
const selectedAssetCounts = computed(() => {
  const counts = {}
  for (const asset of selectedAssets.value) {
    const type = asset.asset_type || 'other'
    counts[type] = (counts[type] || 0) + 1
  }
  return counts
})

const statusLabel = computed(() => {
  if (selectedPack.value?.status === 'disabled') return t('已停用')
  if (selectedPack.value?.status === 'draft') return t('草稿')
  return t('启用')
})
const viewOptions = [
  { value: 'graph', label: t('图谱视图') },
  { value: 'list', label: t('列表维护') },
]
const assetTypeOptions = [
  { label: t('候选对象'), value: 'object' },
  { label: t('候选关系'), value: 'relation' },
  { label: t('候选规则'), value: 'rule' },
  { label: t('业务术语'), value: 'term' },
  { label: t('业务流程'), value: 'flow' },
  { label: t('业务指标'), value: 'metric' },
  { label: t('码表口径'), value: 'code_set' },
  { label: t('质量约束'), value: 'quality_constraint' },
  { label: t('适用场景'), value: 'scenario' },
  { label: t('标准来源'), value: 'standard_source' },
  { label: t('候选属性'), value: 'attribute' },
]
const importModeOptions = [
  { value: 'normal', label: t('普通导入') },
  { value: 'advanced', label: t('高级 JSON') },
]
const defaultGenerationSteps = [
  { key: 'scope_planning', label: t('明确行业与场景'), status: 'pending' },
  { key: 'object_expansion', label: t('扩展候选对象'), status: 'pending' },
  { key: 'relation_attribute_expansion', label: t('补充属性与关系'), status: 'pending' },
  { key: 'rule_flow_metric_reasoning', label: t('推导规则流程指标'), status: 'pending' },
  { key: 'deep_quality_review', label: t('自检并形成草稿'), status: 'pending' },
]
const typeLabelMap = {
  object: '候选对象',
  attribute: '候选属性',
  relation: '候选关系',
  term: t('业务术语'),
  rule: t('候选规则'),
  flow: t('业务流程'),
  scenario: t('适用场景'),
  standard_source: t('标准来源'),
  metric: t('业务指标'),
  code_set: t('码表口径'),
  quality_constraint: t('质量约束'),
}
const graphTypeClassMap = {
  pack: 'community',
  object: 'object',
  attribute: 'attribute',
  relation: 'relation',
  term: 'term',
  rule: 'rule',
  flow: 'flow',
  scenario: 'scenario',
  standard_source: 'standard',
  metric: 'metric',
  code_set: 'code',
  quality_constraint: 'quality',
}

const selectedGraphNode = ref(null)
const communityDefinitions = [
  {
    key: 'subject_service',
    label: t('客户与服务主体'),
    description: t('客户、用户、员工、服务人员、组织等参与业务的核心主体。'),
  },
  {
    key: 'order_case',
    label: t('订单与业务单据'),
    description: t('订单、工单、合同、交易、案件、票据等承载业务事实的单据对象。'),
  },
  {
    key: 'resource_site',
    label: t('资源与地点'),
    description: t('商品、设备、库存、门店、地址、区域等被管理或被服务的资源。'),
  },
  {
    key: 'process_lifecycle',
    label: t('流程闭环'),
    description: t('业务流程、状态流转、生命周期节点和跨对象协作链路。'),
  },
  {
    key: 'quality_rule',
    label: t('质量与规则'),
    description: t('身份识别、状态判断、字段校验、码表口径和质量约束。'),
  },
  {
    key: 'analytics_sync',
    label: t('指标、问答与同步'),
    description: t('指标口径、分析场景、问答语义、同步发布和业务分析线索。'),
  },
]

const attachmentTypeOrder = ['attribute', 'term', 'rule', 'flow', 'metric', 'code_set', 'quality_constraint', 'scenario', 'standard_source']
const graphFullTypeOrder = ['object', 'rule', 'term', 'flow', 'metric', 'code_set', 'quality_constraint', 'scenario', 'standard_source']
const objectTypeSet = new Set(['object'])
const relationTypeSet = new Set(['relation'])
const GRAPH_CATEGORY_ASSET_LIMIT = 28
const GRAPH_OBJECT_ATTRIBUTE_LIMIT = 40
const GRAPH_OBJECT_RELATION_LIMIT = 24

const generationSteps = computed(() => {
  const steps = generationJob.value?.pipeline_steps || generationJob.value?.job?.pipeline_steps
  if (Array.isArray(steps) && steps.length) return steps
  if (!generating.value) return defaultGenerationSteps
  return defaultGenerationSteps.map((step, index) => ({
    ...step,
    status: index === 0 ? 'running' : 'pending',
  }))
})
const generationProgressPercent = computed(() => {
  if (generationJob.value?.status === 'completed') return 100
  const steps = generationSteps.value
  const completed = steps.filter(step => step.status === 'completed').length
  if (generating.value) return Math.max(12, Math.round((completed / Math.max(steps.length, 1)) * 100))
  return completed ? Math.round((completed / Math.max(steps.length, 1)) * 100) : 0
})
const generationStatusText = computed(() => {
  if (generationJob.value?.status === 'completed') {
    const count = generationJob.value?.result_summary?.asset_count || generationJob.value?.result_summary?.assetCount
    return count ? t('已生成 {0} 条候选素材，正在写入素材包列表。', [count]) : t('素材包草稿已生成。')
  }
  if (generating.value) return t('正在生成深度研究包，通常会扩展上百条候选对象、属性、关系、规则和口径。')
  return t('点击生成后会显示进度，生成完成后自动选中新素材包。')
})

const selectedReviewStatus = computed(() => {
  const summary = selectedPack.value?.source_summary || {}
  if (summary.review_status === 'admin_confirmed' || summary.human_confirmed) return t('管理员已确认')
  if (summary.source_type === 'ai_generated_industry_pack') return t('待管理员确认')
  return ''
})

const communityGroups = computed(() => {
  const groups = communityDefinitions.map(definition => ({
    ...definition,
    assets: [],
    objects: [],
    relations: [],
    attachments: [],
  }))
  const byKey = new Map(groups.map(group => [group.key, group]))
  for (const asset of selectedAssets.value) {
    const key = getAssetCommunityKey(asset)
    const group = byKey.get(key) || groups[0]
    group.assets.push(asset)
    if (objectTypeSet.has(asset.asset_type)) {
      group.objects.push(asset)
    } else if (relationTypeSet.has(asset.asset_type)) {
      group.relations.push(asset)
    } else {
      group.attachments.push(asset)
    }
  }
  return groups
})

const graphInspectorMaterialGroup = computed(() => selectedGraphNode.value?.materialGroup || null)
const graphInspectorCategoryGroup = computed(() => selectedGraphNode.value?.categoryGroup || null)

const graphAttachmentGroups = computed(() => {
  if (graphInspectorCategoryGroup.value) return []
  if (graphInspectorMaterialGroup.value) {
    const materialGroup = graphInspectorMaterialGroup.value
    return [{
      type: materialGroup.type,
      label: materialGroup.label,
      assets: materialGroup.assets,
    }]
  }
  if (graphInspectorAsset.value?.asset_type === 'object') {
    return getRelatedMaterialsForObject(graphInspectorAsset.value)
  }
  return []
})

const selectedCategoryInspectorAssets = computed(() => {
  const group = graphInspectorCategoryGroup.value || graphInspectorMaterialGroup.value
  if (!group) return []
  if (group.type === 'attribute') return [...group.assets, ...graphVirtualAttributeAssets.value]
  return group.assets || []
})

const showGraphCategorySubgraph = computed(() => Boolean(
  (graphInspectorCategoryGroup.value || graphInspectorMaterialGroup.value)
  && selectedCategoryInspectorAssets.value.length,
))

const categorySubgraphTitle = computed(() => {
  const group = graphInspectorCategoryGroup.value || graphInspectorMaterialGroup.value
  if (!group) return t('素材子图谱')
  return t('{0}子图谱', [group.label])
})

const categorySubgraphAssets = computed(() => {
  const limit = graphInspectorCategoryGroup.value?.type === 'object' ? 96 : 72
  return selectedCategoryInspectorAssets.value.slice(0, limit)
})

const categorySubgraphRelationEdges = computed(() => {
  const objectAssets = categorySubgraphAssets.value.filter(asset => asset.asset_type === 'object')
  if (objectAssets.length < 2) return []
  return selectedAssets.value
    .filter(asset => asset.asset_type === 'relation')
    .map((relation, relationIndex) => {
      const endpoints = getRelationEndpoints(relation)
      const sourceAsset = findObjectAssetByName(objectAssets, endpoints.source)
      const targetAsset = findObjectAssetByName(objectAssets, endpoints.target)
      if (!sourceAsset || !targetAsset || isSameAsset(sourceAsset, targetAsset)) return null
      return {
        id: `category-subgraph-relation-${relation.id || relation.asset_key || relationIndex}`,
        sourceKey: getGraphAssetStableKey(sourceAsset),
        targetKey: getGraphAssetStableKey(targetAsset),
        label: relationPredicateLabel(relation),
      }
    })
    .filter(Boolean)
})

const categorySubgraphRelationAwarePositions = computed(() => {
  return buildRelationAwareSubgraphPositions(categorySubgraphAssets.value, categorySubgraphRelationEdges.value)
})

const categorySubgraphNodes = computed(() => {
  const assets = categorySubgraphAssets.value
  return assets.map((asset, index) => {
    const relationAwarePosition = categorySubgraphRelationAwarePositions.value.get(getGraphAssetStableKey(asset))
    const x = relationAwarePosition?.x ?? 0
    const y = relationAwarePosition?.y ?? 0
    return {
      id: `category-subgraph-${getGraphAssetNodeId(asset, index)}`,
      label: asset.title,
      title: asset.title,
      summary: asset.summary || t('暂无说明'),
      type: asset.asset_type,
      typeLabel: typeLabelMap[asset.asset_type] || asset.asset_type,
      level: 'leaf',
      targetX: x,
      targetY: y,
      layerRadius: Math.hypot(x, y),
      asset,
      childCount: getGraphAssetChildCount(asset),
    }
  })
})

const categorySubgraphEdges = computed(() => {
  const nodes = categorySubgraphNodes.value
  if (!nodes.length || !categorySubgraphRelationEdges.value.length) return []
  const nodeByAssetKey = new Map(nodes.map(node => [getGraphAssetStableKey(node.asset), node]))
  return categorySubgraphRelationEdges.value
    .map(edge => {
      const sourceNode = nodeByAssetKey.get(edge.sourceKey)
      const targetNode = nodeByAssetKey.get(edge.targetKey)
      if (!sourceNode || !targetNode || sourceNode.id === targetNode.id) return null
      return {
        id: edge.id,
      source: sourceNode.id,
      target: targetNode.id,
      kind: 'semantic_relation',
        label: edge.label,
      }
    })
    .filter(Boolean)
})

const selectedObjectAttributeRows = computed(() => {
  if (graphInspectorMaterialGroup.value || graphInspectorCategoryGroup.value) return []
  if (graphInspectorAsset.value?.asset_type === 'object') {
    return [{
      object: graphInspectorAsset.value,
      attributes: assetDetailItems(graphInspectorAsset.value),
    }]
  }
  if (graphInspectorAsset.value?.asset_type === 'attribute' && graphInspectorAsset.value?.parentObject) {
    return [{
      object: graphInspectorAsset.value.parentObject,
      attributes: assetDetailItems(graphInspectorAsset.value.parentObject),
    }]
  }
  return []
})

const selectedRelatedRelationRows = computed(() => {
  if (graphInspectorMaterialGroup.value || graphInspectorCategoryGroup.value) return []
  const relations = selectedAssets.value.filter(asset => asset.asset_type === 'relation')
  const objectAsset = graphInspectorAsset.value?.asset_type === 'object'
    ? graphInspectorAsset.value
    : graphInspectorAsset.value?.parentObject || null
  if (!objectAsset) return []
  return relations
    .filter(asset => assetMatchesObject(asset, objectAsset))
    .map(asset => ({
      asset,
      endpoints: getRelationEndpoints(asset),
      predicate: relationPredicateLabel(asset),
    }))
})

const graphVirtualAttributeAssets = computed(() => {
  return selectedAssets.value
    .filter(asset => asset.asset_type === 'object')
    .flatMap(objectAsset => assetDetailItems(objectAsset).map((name, index) => ({
      id: `virtual-attribute-${objectAsset.id || objectAsset.asset_key || 'object'}-${index}`,
      asset_key: `virtual_attribute_${objectAsset.id || objectAsset.asset_key || 'object'}_${index}`,
      asset_type: 'attribute',
      title: name,
      canonical_name: name,
      summary: t('来自「{0}」的候选属性。', [objectAsset.title]),
      payload: {
        name,
        display_name: name,
        object_title: objectAsset.title,
        object_key: objectAsset.asset_key,
      },
      status: 'virtual',
      virtual: true,
      parentObject: objectAsset,
    })))
})

const graphAssetsForFullView = computed(() => [
  ...selectedAssets.value,
  ...graphVirtualAttributeAssets.value,
])

const graphCategoryAssets = computed(() => selectedAssets.value)

const graphSelectedCategoryType = computed(() => {
  if (graphInspectorCategoryGroup.value?.type) return graphInspectorCategoryGroup.value.type
  if (graphInspectorAsset.value?.asset_type === 'attribute' && graphInspectorAsset.value?.parentObject) return 'object'
  if (graphInspectorAsset.value?.asset_type) return graphInspectorAsset.value.asset_type
  return null
})

const graphVisibleAssets = computed(() => {
  if (graphInspectorCategoryGroup.value || graphInspectorMaterialGroup.value) return []
  const selectedAsset = graphInspectorAsset.value
  if (selectedAsset?.asset_type === 'object') {
    const relatedRelations = selectedAssets.value
      .filter(asset => asset.asset_type === 'relation' && assetMatchesObject(asset, selectedAsset))
      .slice(0, GRAPH_OBJECT_RELATION_LIMIT)
    const relatedObjects = getRelationEndpointObjects(relatedRelations)
    const attributes = graphVirtualAttributeAssets.value
      .filter(asset => asset.parentObject && isSameAsset(asset.parentObject, selectedAsset))
      .slice(0, GRAPH_OBJECT_ATTRIBUTE_LIMIT)
    return uniqueGraphAssets([selectedAsset, ...relatedObjects, ...attributes])
  }
  if (selectedAsset?.asset_type === 'attribute' && selectedAsset.parentObject) {
    return uniqueGraphAssets([selectedAsset.parentObject, selectedAsset])
  }
  if (selectedAsset?.asset_type === 'relation') {
    const endpoints = getRelationEndpoints(selectedAsset)
    const relatedObjects = selectedAssets.value
      .filter(asset => asset.asset_type === 'object')
      .filter(asset => assetMatchesName(asset, endpoints.source) || assetMatchesName(asset, endpoints.target))
    return uniqueGraphAssets([selectedAsset, ...relatedObjects])
  }
  if (selectedAsset?.asset_type) {
    return uniqueGraphAssets([
      selectedAsset,
      ...selectedAssets.value
        .filter(asset => asset.asset_type === selectedAsset.asset_type)
        .slice(0, GRAPH_CATEGORY_ASSET_LIMIT - 1),
    ])
  }

  const selectedType = graphSelectedCategoryType.value
  if (!selectedType) return []
  return graphCategoryAssets.value
    .filter(asset => asset.asset_type === selectedType)
    .slice(0, GRAPH_CATEGORY_ASSET_LIMIT)
})

const graphRenderingHint = computed(() => {
  if (!graphSelectedCategoryType.value) return t('聚合展示')
  const group = graphFullTypeGroups.value.find(item => item.type === graphSelectedCategoryType.value)
  const total = group?.displayCount || group?.assets.length || 0
  if (graphInspectorCategoryGroup.value || graphInspectorMaterialGroup.value) return t('右侧查看 {0} 条', [total])
  const visible = graphVisibleAssets.value.length
  return visible < total ? t('已展开 {0}/{1}', [visible, total]) : t('已展开当前类别')
})

const graphFullTypeGroups = computed(() => {
  return graphFullTypeOrder
    .map((type, orderIndex) => ({
      type,
      orderIndex,
      label: typeLabelMap[type] || type,
      assets: graphCategoryAssets.value.filter(asset => asset.asset_type === type),
      displayCount: graphCategoryAssets.value.filter(asset => asset.asset_type === type).length,
    }))
    .filter(group => group.assets.length || group.displayCount)
})

const graphNodes = computed(() => {
  if (!selectedPack.value) return []
  const nodes = []
  const totalGroups = Math.max(graphFullTypeGroups.value.length, 1)
  const categoryAngleByType = new Map()
  const visibleAssetCounts = graphVisibleAssets.value.reduce((counts, asset) => {
    const type = asset.virtual && asset.parentObject ? 'attribute' : asset.asset_type
    counts.set(type, (counts.get(type) || 0) + 1)
    return counts
  }, new Map())
  const visibleAssetIndexes = new Map()

  nodes.push({
    id: 'pack-center',
    label: selectedPack.value?.name || t('知识素材包'),
    title: selectedPack.value?.name || t('行业知识素材包'),
    summary: selectedPack.value?.description || t('行业候选语义素材'),
    type: 'pack',
    level: 'center',
    layerRadius: 0,
    childCount: graphFullTypeGroups.value.length,
  })

  graphFullTypeGroups.value.forEach((group, groupIndex) => {
    const angle = getGraphCategoryAngle(groupIndex, totalGroups)
    categoryAngleByType.set(group.type, angle)
    const position = getGraphPolarPosition(angle, 145)
    nodes.push({
      id: getGraphCategoryNodeId(group.type),
      label: group.label,
      title: group.label,
      summary: t('{0} 条{1}', [group.displayCount || group.assets.length, group.label]),
      type: group.type,
      typeLabel: t('素材类别'),
      level: 'category',
      layerRadius: 145,
      angle,
      targetX: position.x,
      targetY: position.y,
      groupIndex,
      categoryGroup: group,
      childCount: group.displayCount || group.assets.length,
    })
  })

  graphVisibleAssets.value.forEach((asset, assetIndex) => {
    const assetType = asset.virtual && asset.parentObject ? 'attribute' : asset.asset_type
    const localIndex = visibleAssetIndexes.get(assetType) || 0
    visibleAssetIndexes.set(assetType, localIndex + 1)
    const parentCategoryId = asset.virtual && asset.parentObject
      ? null
      : getGraphCategoryNodeId(asset.asset_type)
    const angle = getGraphAssetAngle(asset, {
      index: localIndex,
      count: visibleAssetCounts.get(assetType) || 1,
      categoryAngleByType,
    })
    const position = getGraphPolarPosition(angle, getGraphAssetLayerRadius(asset))
    nodes.push({
      id: getGraphAssetNodeId(asset, assetIndex),
      label: asset.title,
      title: asset.title,
      summary: asset.summary || t('暂无说明'),
      type: asset.asset_type,
      typeLabel: typeLabelMap[asset.asset_type] || asset.asset_type,
      level: 'leaf',
      layerRadius: getGraphAssetLayerRadius(asset),
      angle,
      targetX: position.x,
      targetY: position.y,
      asset,
      parentCategoryId,
      childCount: getGraphAssetChildCount(asset),
    })
  })

  return nodes
})

const graphEdges = computed(() => {
  const links = []
  const nodes = graphNodes.value
  const objectNodes = nodes.filter(node => node.asset?.asset_type === 'object')
  const nodeByAssetId = new Map(nodes.filter(node => node.asset).map(node => [String(node.asset.id || node.asset.asset_key), node]))

  graphFullTypeGroups.value.forEach(group => {
    links.push({
      id: `pack-category-${group.type}`,
      source: 'pack-center',
      target: getGraphCategoryNodeId(group.type),
      kind: 'contains',
    })
  })

  nodes
    .filter(node => node.level === 'leaf' && node.parentCategoryId)
    .forEach(node => {
      links.push({
        id: `category-asset-${node.parentCategoryId}-${node.id}`,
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
        id: `object-attribute-${parent.id}-${node.id}`,
        source: parent.id,
        target: node.id,
        kind: 'material_context',
      })
    })

  selectedAssets.value.filter(asset => asset.asset_type === 'relation').forEach((relation, relationIndex) => {
    const endpoints = getRelationEndpoints(relation)
    const sourceNode = findObjectNodeByName(objectNodes, endpoints.source)
    const targetNode = findObjectNodeByName(objectNodes, endpoints.target)
    if (!sourceNode || !targetNode || sourceNode.id === targetNode.id) return
    links.push({
      id: `relation-${relation.id || relation.asset_key || relationIndex}`,
      source: sourceNode.id,
      target: targetNode.id,
      kind: 'semantic_relation',
      label: relationPredicateLabel(relation),
    })
  })
  return links
})

const graphInspectorAsset = computed(() => {
  if (selectedGraphNode.value?.asset) return selectedGraphNode.value.asset
  return null
})
const showGraphInspector = computed(() => Boolean(
  selectedGraphNode.value?.level === 'center'
  || graphInspectorAsset.value,
))

const importPreview = computed(() => {
  let parsed = null
  try {
    parsed = importText.value.trim() ? JSON.parse(importText.value) : null
  } catch (error) {
    return {
      valid: false,
      message: t('内容还没有解析成功，请上传系统导出的素材包文件，或检查粘贴内容是否完整。'),
      counts: {},
      total: 0,
    }
  }
  const assets = Array.isArray(parsed?.assets) ? parsed.assets : []
  const counts = assets.reduce((acc, asset) => {
    const type = asset.asset_type || 'other'
    acc[type] = (acc[type] || 0) + 1
    return acc
  }, {})
  return {
    valid: Boolean(parsed?.pack && assets.length),
    message: parsed?.pack
      ? t('将导入「{0}」，包含 {1} 条行业素材。', [parsed.pack.name || parsed.pack.pack_key || t('未命名素材包'), assets.length])
      : t('上传或粘贴后，这里会展示解析出的对象、属性、关系、规则、术语、流程、指标、码表、质量约束和适用场景。'),
    counts,
    total: assets.length,
  }
})

onMounted(() => {
  fetchPacks()
})

async function fetchPacks() {
  loading.value = true
  try {
    const res = await api.industryKnowledge.listPacks({ summary_only: true })
    const rows = Array.isArray(res?.packs) ? res.packs : []
    packs.value = rows
    if (selectedPackId.value && !rows.some(pack => Number(pack.id) === Number(selectedPackId.value))) {
      selectedPackId.value = null
    }
    syncFormFromSelected()
  } catch (error) {
    message.error(error?.message || t('获取行业知识素材包失败'))
  } finally {
    loading.value = false
  }
}

function selectPack(pack) {
  selectedPackId.value = pack.id
  selectedGraphNode.value = null
  syncFormFromSelected()
  void ensurePackDetail(pack.id)
}

async function ensurePackDetail(packId, options = {}) {
  const key = String(packId || '')
  if (!key) return null
  if (!options.force && packDetailCache.value[key]?.assets) return packDetailCache.value[key]
  if (packDetailLoadingMap.value[key]) return null
  packDetailLoadingMap.value = { ...packDetailLoadingMap.value, [key]: true }
  packDetailErrorMap.value = { ...packDetailErrorMap.value, [key]: '' }
  try {
    const detail = await api.industryKnowledge.getPack(packId)
    const summary = packs.value.find(pack => Number(pack.id) === Number(packId)) || {}
    const normalized = { ...summary, ...(detail || {}) }
    packDetailCache.value = { ...packDetailCache.value, [key]: normalized }
    if (Number(selectedPackId.value) === Number(packId)) {
      syncFormFromSelected()
    }
    return normalized
  } catch (error) {
    packDetailErrorMap.value = {
      ...packDetailErrorMap.value,
      [key]: error?.message || '素材包详情加载失败',
    }
    return null
  } finally {
    packDetailLoadingMap.value = { ...packDetailLoadingMap.value, [key]: false }
  }
}

function pickDefaultPack(rows) {
  return [...(rows || [])].sort(comparePacksForDisplay)[0] || null
}

function comparePacksForDisplay(left, right) {
  const leftDisabled = left.status === 'disabled' ? 1 : 0
  const rightDisabled = right.status === 'disabled' ? 1 : 0
  if (leftDisabled !== rightDisabled) return leftDisabled - rightDisabled
  const leftRank = sourceRank(left)
  const rightRank = sourceRank(right)
  if (leftRank !== rightRank) return leftRank - rightRank
  const leftCreatedAt = new Date(left.created_at || left.updated_at || 0).getTime() || 0
  const rightCreatedAt = new Date(right.created_at || right.updated_at || 0).getTime() || 0
  if (leftCreatedAt !== rightCreatedAt) return rightCreatedAt - leftCreatedAt
  return Number(right.asset_count || right.assets?.length || 0) - Number(left.asset_count || left.assets?.length || 0)
}

function sourceRank(pack) {
  const summary = pack?.source_summary || {}
  if (summary.source_type === 'ai_generated_industry_pack' && !summary.human_confirmed) return 0
  if (summary.generation_method === 'ai_assisted_baseline') return 1
  if (summary.source_type === 'builtin_curated') return 2
  if (summary.source_type === 'builtin_package') return 3
  if (summary.source_type === 'external_ontology') return 4
  return 4
}

function syncFormFromSelected() {
  const pack = selectedPack.value
  if (!pack) {
    form.name = ''
    form.industry_id = ''
    form.description = ''
    form.status = 'published'
    form.tagsText = ''
    return
  }
  form.name = pack.name || ''
  form.industry_id = pack.industry_id || ''
  form.description = pack.description || ''
  form.status = pack.status || 'published'
  form.tagsText = (pack.tags || []).join('，')
}

function parseTags(text) {
  return String(text || '')
    .split(/[，,\s]+/)
    .map(item => item.trim())
    .filter(Boolean)
}

function formatPackSourceBadge(pack) {
  const summary = pack?.source_summary || {}
  if (summary.generation_method === 'ai_assisted_baseline') return t('AI 辅助生成')
  if (summary.source_type === 'ai_generated_industry_pack') return summary.human_confirmed ? t('管理员已确认') : t('待确认')
  if (summary.source_type === 'external_ontology') return t('外部图谱')
  if (summary.source_type === 'builtin_package') return t('内置包')
  if (summary.source_type === 'builtin_curated') return t('人工整理')
  return t('素材包')
}

function assetPayload(asset = {}) {
  return asset?.payload && typeof asset.payload === 'object' ? asset.payload : {}
}

function assetDetailItems(asset = {}) {
  const payload = assetPayload(asset)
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

function getGraphAssetChildCount(asset = {}) {
  const detailCount = assetDetailItems(asset).length
  if (asset.asset_type !== 'object') return detailCount
  const relationCount = selectedAssets.value
    .filter(item => item.asset_type === 'relation' && assetMatchesObject(item, asset))
    .length
  return detailCount + relationCount
}

function assetRelationText(asset = {}) {
  const payload = assetPayload(asset)
  if (asset.asset_type !== 'relation') return ''
  const subject = payload.subject || payload.source || payload.from || ''
  const object = payload.object || payload.target || payload.to || ''
  const predicate = payload.predicate || payload.relation_type || t('关联')
  return [subject, predicate, object].filter(Boolean).join(' → ')
}

function getRelatedMaterialsForObject(objectAsset) {
  if (!objectAsset) return []
  return attachmentTypeOrder
    .filter(type => !['attribute', 'term', 'standard_source'].includes(type))
    .map(type => ({
      type,
      label: typeLabelMap[type] || type,
      assets: selectedAssets.value.filter(asset => asset.asset_type === type && assetMatchesObject(asset, objectAsset)),
    }))
    .filter(group => group.assets.length)
}

function relationPredicateLabel(asset = {}) {
  const payload = assetPayload(asset)
  return payload.predicate || payload.relation_type || asset.title || t('关联')
}

function assetMatchesObject(asset = {}, objectAsset = {}) {
  const objectNames = getAssetNameCandidates(objectAsset)
  if (!objectNames.length) return false

  if (asset.asset_type === 'relation') {
    const endpoints = getRelationEndpoints(asset)
    const endpointNames = [endpoints.source, endpoints.target].map(normalizeGraphName).filter(Boolean)
    if (endpointNames.some(name => objectNames.some(candidate => (
      name === candidate || name.includes(candidate) || candidate.includes(name)
    )))) {
      return true
    }
  }

  const haystack = normalizeGraphName([
    asset.title,
    asset.summary,
    asset.asset_key,
    JSON.stringify(assetPayload(asset)),
  ].filter(Boolean).join(' '))
  if (!haystack) return false
  return objectNames.some(name => haystack.includes(name) || name.includes(haystack))
}

function isSameAsset(left = {}, right = {}) {
  const leftId = left.id || left.asset_key
  const rightId = right.id || right.asset_key
  return Boolean(leftId && rightId && String(leftId) === String(rightId))
}

function assetMatchesName(asset = {}, name = '') {
  const normalized = normalizeGraphName(name)
  if (!normalized) return false
  return getAssetNameCandidates(asset).some(candidate => (
    candidate === normalized || candidate.includes(normalized) || normalized.includes(candidate)
  ))
}

function uniqueGraphAssets(assets = []) {
  const seen = new Set()
  return assets.filter(asset => {
    if (!asset) return false
    const key = `${asset.asset_type || 'asset'}:${asset.id || asset.asset_key || asset.title}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function getRelationEndpointObjects(relations = []) {
  if (!relations.length) return []
  return selectedAssets.value
    .filter(asset => asset.asset_type === 'object')
    .filter(objectAsset => relations.some(relation => {
      const endpoints = getRelationEndpoints(relation)
      return assetMatchesName(objectAsset, endpoints.source) || assetMatchesName(objectAsset, endpoints.target)
    }))
}

function getInspectorRelatedMaterials(community) {
  const objectAsset = graphInspectorAsset.value?.asset_type === 'object' ? graphInspectorAsset.value : null
  const materials = community?.attachments || []
  if (!objectAsset) return materials
  return materials.filter(asset => assetMatchesObject(asset, objectAsset))
}

function getAssetPayload(asset) {
  return asset?.payload && typeof asset.payload === 'object' ? asset.payload : {}
}

function stringifyAssetForClassify(asset) {
  const payload = getAssetPayload(asset)
  return [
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
}

function getAssetCommunityKey(asset) {
  const text = stringifyAssetForClassify(asset)
  const type = asset?.asset_type
  if (type === 'rule' || type === 'code_set' || type === 'quality_constraint' || /规则|校验|质量|码表|口径|约束|一致性|完整性/.test(text)) {
    return 'quality_rule'
  }
  if (type === 'metric' || type === 'scenario' || /指标|分析|问答|语义|同步|发布|报表|看板|应用/.test(text)) {
    return 'analytics_sync'
  }
  if (type === 'flow' || /流程|生命周期|状态|流转|审批|履约|售后|处理|闭环/.test(text)) {
    return 'process_lifecycle'
  }
  if (/订单|工单|合同|交易|案件|票据|保单|账单|发票|支付|结算|赔付/.test(text)) {
    return 'order_case'
  }
  if (/商品|产品|设备|资产|库存|门店|地点|地址|区域|仓库|资源|物料/.test(text)) {
    return 'resource_site'
  }
  if (/客户|用户|会员|客服|员工|人员|主体|组织|企业|供应商|患者|医生|账户/.test(text)) {
    return 'subject_service'
  }
  if (type === 'relation') return 'process_lifecycle'
  return 'subject_service'
}

function getGraphAssetNodeId(asset, index = 0) {
  return `asset-${asset?.id || asset?.asset_key || `${asset?.asset_type || 'item'}-${index}`}`
}

function getGraphAssetStableKey(asset = {}) {
  return String(asset.id || asset.asset_key || asset.title || asset.canonical_name || '')
}

function getGraphCategoryNodeId(type) {
  return `category-${type || 'other'}`
}

function getGraphAssetLayerRadius(asset = {}) {
  if (asset.asset_type === 'object') return 245
  if (asset.asset_type === 'relation') return 285
  if (asset.asset_type === 'attribute') return 360
  if (asset.asset_type === 'rule' || asset.asset_type === 'quality_constraint') return 330
  if (asset.asset_type === 'flow' || asset.asset_type === 'term') return 310
  return 340
}

function getGraphCategoryAngle(index = 0, total = 1) {
  const step = (Math.PI * 2) / Math.max(total, 1)
  return -Math.PI / 2 + index * step
}

function getGraphPolarPosition(angle, radius) {
  return {
    x: Math.cos(angle) * radius,
    y: Math.sin(angle) * radius,
  }
}

function getGraphAssetAngle(asset = {}, options = {}) {
  const { index = 0, count = 1, categoryAngleByType = new Map() } = options
  const assetType = asset.virtual && asset.parentObject ? 'attribute' : asset.asset_type
  const baseAngle = asset.parentObject
    ? getGraphAssetAngle(asset.parentObject, {
      index: 0,
      count: 1,
      categoryAngleByType,
    })
    : (categoryAngleByType.get(assetType) ?? -Math.PI / 2)
  const spread = asset.asset_type === 'attribute' ? Math.PI / 5 : Math.PI / 3.4
  if (count <= 1) return baseAngle
  const normalizedIndex = index - (count - 1) / 2
  const step = Math.min(spread / Math.max(count - 1, 1), Math.PI / 22)
  return baseAngle + normalizedIndex * step
}

function normalizeGraphName(value) {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/候选|对象|实体|表|类/g, '')
    .replace(/[\s_:\-（）()【】[\]{}"'“”‘’]/g, '')
}

function getAssetNameCandidates(asset) {
  const payload = getAssetPayload(asset)
  const aliases = Array.isArray(payload.aliases) ? payload.aliases : []
  return [
    asset?.title,
    asset?.asset_key,
    payload.name,
    payload.canonical_name,
    payload.object_name,
    payload.entity_name,
    ...aliases,
  ].filter(Boolean).map(normalizeGraphName).filter(Boolean)
}

function getRelationEndpoints(asset) {
  const payload = getAssetPayload(asset)
  return {
    source: payload.subject || payload.source || payload.from || payload.source_object || payload.from_object || payload.head || '',
    target: payload.object || payload.target || payload.to || payload.target_object || payload.to_object || payload.tail || '',
  }
}

function findObjectNodeByName(nodes, name) {
  const normalized = normalizeGraphName(name)
  if (!normalized) return null
  return nodes.find(node => getAssetNameCandidates(node.asset).some(candidate => {
    return candidate === normalized || candidate.includes(normalized) || normalized.includes(candidate)
  })) || null
}

function findObjectAssetByName(assets, name) {
  const normalized = normalizeGraphName(name)
  if (!normalized) return null
  return assets.find(asset => getAssetNameCandidates(asset).some(candidate => {
    return candidate === normalized || candidate.includes(normalized) || normalized.includes(candidate)
  })) || null
}

function buildGridSubgraphPositions(assets = [], options = {}) {
  const columns = options.columns || Math.max(4, Math.min(8, Math.ceil(Math.sqrt(Math.max(assets.length, 1)))))
  const gapX = options.gapX || 112
  const gapY = options.gapY || 86
  const rows = Math.max(Math.ceil(assets.length / columns), 1)
  return new Map(assets.map((asset, index) => {
    const column = index % columns
    const row = Math.floor(index / columns)
    return [getGraphAssetStableKey(asset), {
      x: (column - (columns - 1) / 2) * gapX,
      y: (row - (rows - 1) / 2) * gapY,
    }]
  }))
}

function buildRelationAwareSubgraphPositions(assets = [], edges = []) {
  if (!edges.length) return buildGridSubgraphPositions(assets)

  const positions = new Map()
  const assetByKey = new Map(assets.map(asset => [getGraphAssetStableKey(asset), asset]))
  const adjacency = new Map()
  for (const edge of edges) {
    if (!assetByKey.has(edge.sourceKey) || !assetByKey.has(edge.targetKey)) continue
    if (!adjacency.has(edge.sourceKey)) adjacency.set(edge.sourceKey, new Set())
    if (!adjacency.has(edge.targetKey)) adjacency.set(edge.targetKey, new Set())
    adjacency.get(edge.sourceKey).add(edge.targetKey)
    adjacency.get(edge.targetKey).add(edge.sourceKey)
  }

  const connectedKeys = [...adjacency.keys()]
  const degree = key => adjacency.get(key)?.size || 0
  const visited = new Set()
  const components = []

  connectedKeys
    .sort((left, right) => degree(right) - degree(left))
    .forEach(startKey => {
      if (visited.has(startKey)) return
      const queue = [startKey]
      const component = []
      visited.add(startKey)
      while (queue.length) {
        const key = queue.shift()
        component.push(key)
        for (const nextKey of adjacency.get(key) || []) {
          if (visited.has(nextKey)) continue
          visited.add(nextKey)
          queue.push(nextKey)
        }
      }
      components.push(component.sort((left, right) => degree(right) - degree(left)))
    })

  const primaryComponent = components.shift() || []
  const primaryRadius = Math.min(250, Math.max(128, primaryComponent.length * 15))
  primaryComponent.forEach((key, index) => {
    const angle = -Math.PI / 2 + (Math.PI * 2 * index) / Math.max(primaryComponent.length, 1)
    const radial = index === 0 && primaryComponent.length > 4 ? 0 : primaryRadius
    positions.set(key, {
      x: Math.cos(angle) * radial,
      y: Math.sin(angle) * radial,
    })
  })

  let orbitIndex = 0
  components
    .sort((left, right) => right.length - left.length)
    .forEach(component => {
      const componentRadius = Math.min(96, Math.max(54, component.length * 16))
      const orbitAngle = -Math.PI / 2 + (Math.PI * 2 * orbitIndex) / Math.max(components.length, 1)
      const centerX = Math.cos(orbitAngle) * 360
      const centerY = Math.sin(orbitAngle) * 210
      component.forEach((key, index) => {
        const angle = -Math.PI / 2 + (Math.PI * 2 * index) / Math.max(component.length, 1)
        positions.set(key, {
          x: centerX + Math.cos(angle) * componentRadius,
          y: centerY + Math.sin(angle) * componentRadius,
        })
      })
      orbitIndex += 1
    })

  const isolatedAssets = assets.filter(asset => !positions.has(getGraphAssetStableKey(asset)))
  const isolatedRadius = Math.min(430, Math.max(275, primaryRadius + 135))
  const isolatedCount = isolatedAssets.length
  isolatedAssets.forEach((asset, index) => {
    const angle = -Math.PI / 2 + (Math.PI * 2 * index) / Math.max(isolatedCount, 1)
    const ring = index % 2 === 0 ? isolatedRadius : isolatedRadius + 72
    positions.set(getGraphAssetStableKey(asset), {
      x: Math.cos(angle) * ring,
      y: Math.sin(angle) * ring,
    })
  })

  return positions
}

async function savePack() {
  if (!selectedPack.value) return
  const packId = selectedPack.value.id
  if (!form.name.trim()) {
    message.warning(t('请填写素材包名称'))
    return
  }
  saving.value = true
  try {
    await api.industryKnowledge.updatePack(packId, {
      name: form.name.trim(),
      industry_id: form.industry_id.trim() || null,
      description: form.description.trim() || null,
      status: form.status,
      tags: parseTags(form.tagsText),
    })
    message.success(t('行业知识素材包已保存'))
    await fetchPacks()
    await ensurePackDetail(packId, { force: true })
  } catch (error) {
    message.error(error?.message || t('保存失败'))
  } finally {
    saving.value = false
  }
}

async function togglePackStatus() {
  if (!selectedPack.value) return
  const packId = selectedPack.value.id
  const nextStatus = selectedPack.value.status === 'published' ? 'disabled' : 'published'
  saving.value = true
  try {
    await api.industryKnowledge.updatePack(packId, { status: nextStatus })
    message.success(nextStatus === 'disabled' ? t('已停用') : t('已启用'))
    await fetchPacks()
    await ensurePackDetail(packId, { force: true })
  } catch (error) {
    message.error(error?.message || t('操作失败'))
  } finally {
    saving.value = false
  }
}

function confirmDeletePack() {
  if (!selectedPack.value) return
  Modal.confirm({
    title: t('删除素材包'),
    content: t('删除后「{0}」不会再出现在资产中心，已绑定项目会停止引用这份行业素材。', [selectedPack.value.name]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: deleteSelectedPack,
  })
}

async function deleteSelectedPack() {
  if (!selectedPack.value) return
  try {
    await api.industryKnowledge.deletePack(selectedPack.value.id)
    message.success(t('行业知识素材包已删除'))
    const deletedId = String(selectedPack.value.id)
    const nextCache = { ...packDetailCache.value }
    delete nextCache[deletedId]
    packDetailCache.value = nextCache
    selectedPackId.value = null
    selectedGraphNode.value = null
    await fetchPacks()
    const nextPack = pickDefaultPack(packs.value)
    if (nextPack) selectPack(nextPack)
  } catch (error) {
    message.error(error?.message || t('删除失败'))
  }
}

function openAssetEditor(asset = null) {
  editingAsset.value = asset
  assetForm.asset_key = asset?.asset_key || ''
  assetForm.asset_type = asset?.asset_type || 'object'
  assetForm.title = asset?.title || ''
  assetForm.canonical_name = asset?.canonical_name || asset?.title || ''
  assetForm.summary = asset?.summary || ''
  assetForm.status = asset?.status || 'active'
  assetForm.tagsText = (asset?.tags || []).join('，')
  assetForm.payloadText = JSON.stringify(assetPayload(asset), null, 2)
  showAssetEditor.value = true
}

async function submitAssetEditor() {
  if (!selectedPack.value) return
  if (!assetForm.asset_key.trim() || !assetForm.asset_type.trim() || !assetForm.title.trim()) {
    message.warning(t('请填写素材标识、类型和名称'))
    return
  }
  let payload
  try {
    payload = assetForm.payloadText.trim() ? JSON.parse(assetForm.payloadText) : {}
  } catch (error) {
    message.warning(t('结构化内容需要是有效 JSON'))
    return
  }
  const requestPayload = {
    asset_key: assetForm.asset_key.trim(),
    asset_type: assetForm.asset_type,
    title: assetForm.title.trim(),
    canonical_name: assetForm.canonical_name.trim() || assetForm.title.trim(),
    summary: assetForm.summary.trim() || null,
    payload,
    status: assetForm.status,
    tags: parseTags(assetForm.tagsText),
  }
  assetSaving.value = true
  try {
    if (editingAsset.value?.id) {
      await api.industryKnowledge.updateAsset(selectedPack.value.id, editingAsset.value.id, requestPayload)
      message.success(t('行业素材已更新'))
    } else {
      await api.industryKnowledge.createAsset(selectedPack.value.id, requestPayload)
      message.success(t('行业素材已新增'))
    }
    showAssetEditor.value = false
    await fetchPacks()
    await ensurePackDetail(selectedPack.value.id, { force: true })
  } catch (error) {
    message.error(error?.message || t('保存素材失败'))
  } finally {
    assetSaving.value = false
  }
}

function confirmDeleteAsset(asset) {
  if (!selectedPack.value || !asset?.id) return
  Modal.confirm({
    title: t('删除素材'),
    content: t('确认删除「{0}」？删除后这条素材不会再参与图谱和项目引用。', [asset.title]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: () => deleteAsset(asset),
  })
}

async function deleteAsset(asset) {
  if (!selectedPack.value || !asset?.id) return
  try {
    await api.industryKnowledge.deleteAsset(selectedPack.value.id, asset.id)
    message.success(t('行业素材已删除'))
    if (graphInspectorAsset.value?.id === asset.id) selectedGraphNode.value = null
    await fetchPacks()
    await ensurePackDetail(selectedPack.value.id, { force: true })
  } catch (error) {
    message.error(error?.message || t('删除素材失败'))
  }
}

function handleGraphNodeClick(node) {
  if (isSameGraphNodeSelected(node)) {
    selectedGraphNode.value = null
    return
  }
  selectedGraphNode.value = node
}

function resetGraphFocus() {
  selectedGraphNode.value = null
}

function isSameGraphNodeSelected(node) {
  if (!node || !selectedGraphNode.value) return false
  return String(selectedGraphNode.value.id || '') === String(node.id || '')
}

function handleCategorySubgraphNodeClick(node) {
  if (node?.asset) selectInspectorAsset(node.asset)
}

function selectInspectorObject(asset) {
  if (!asset) return
  selectedGraphNode.value = {
    asset,
    id: getGraphAssetNodeId(asset, 0),
    label: asset.title,
    title: asset.title,
    type: asset.asset_type,
    level: 'leaf',
  }
}

function selectInspectorAsset(asset) {
  if (!asset) return
  if (asset.asset_type === 'object') {
    selectInspectorObject(asset)
    return
  }
  selectedGraphNode.value = {
    asset,
    id: getGraphAssetNodeId(asset, 0),
    label: asset.title,
    title: asset.title,
    type: asset.asset_type,
    level: 'leaf',
  }
}

function isSelectedInspectorObject(asset) {
  if (!asset || graphInspectorAsset.value?.asset_type !== 'object') return false
  return String(graphInspectorAsset.value.id || graphInspectorAsset.value.asset_key) === String(asset.id || asset.asset_key)
}

async function exportSelectedPack() {
  if (!selectedPack.value) return
  try {
    const payload = await api.industryKnowledge.exportPack(selectedPack.value.id)
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${selectedPack.value.pack_key || 'industry-knowledge-pack'}-${selectedPack.value.version || '1.0'}.json`
    link.click()
    URL.revokeObjectURL(url)
  } catch (error) {
    message.error(error?.message || t('导出失败'))
  }
}

function openImportModal() {
  importText.value = ''
  importOverwrite.value = false
  showImportModal.value = true
}

function openGenerateModal() {
  generationJob.value = null
  showGenerateModal.value = true
}

async function handleImportFile(event) {
  const file = event?.target?.files?.[0]
  if (!file) return
  importText.value = await file.text()
  event.target.value = ''
}

async function submitImport() {
  let parsed
  try {
    parsed = JSON.parse(importText.value)
  } catch (error) {
    message.warning(t('请粘贴或上传有效的 JSON 素材包'))
    return
  }
  importing.value = true
  try {
    const result = await api.industryKnowledge.importPack({
      package: parsed,
      overwrite: importOverwrite.value,
    })
    message.success(result?.mode === 'updated' ? t('行业知识素材包已更新') : t('行业知识素材包已导入'))
    showImportModal.value = false
    await fetchPacks()
    if (result?.pack?.id) {
      selectedPackId.value = result.pack.id
      syncFormFromSelected()
      await ensurePackDetail(result.pack.id, { force: true })
    }
  } catch (error) {
    message.error(error?.message || t('导入失败'))
  } finally {
    importing.value = false
  }
}

async function submitGeneratePack() {
  if (!generateForm.industry_name.trim()) {
    message.warning(t('请填写行业名称'))
    return
  }
  generating.value = true
  generationJob.value = {
    status: 'running',
    pipeline_steps: defaultGenerationSteps.map((step, index) => ({
      ...step,
      status: index === 0 ? 'running' : 'pending',
    })),
    result_summary: {},
  }
  try {
    const result = await api.industryKnowledge.generatePack({
      industry_id: generateForm.industry_id.trim() || null,
      industry_name: generateForm.industry_name.trim(),
      scenario: generateForm.scenario.trim() || null,
      pack_key: generateForm.pack_key.trim() || null,
      source_policy: { ...generateForm.source_policy },
    })
    generationJob.value = result?.job || null
    if (result?.job?.job_key) {
      const jobResult = await api.industryKnowledge.getGenerationJob(result.job.job_key)
      generationJob.value = jobResult?.job || result.job
    }
    message.success(t('行业知识素材包草稿已生成'))
    showGenerateModal.value = false
    await fetchPacks()
    if (result?.pack?.id) {
      selectedPackId.value = result.pack.id
      activeView.value = 'graph'
      syncFormFromSelected()
      await ensurePackDetail(result.pack.id, { force: true })
    }
  } catch (error) {
    message.error(error?.message || t('生成失败'))
  } finally {
    generating.value = false
  }
}

function confirmToggleStatus() {
  if (!selectedPack.value) return
  if (selectedPack.value.status === 'published') {
    Modal.confirm({
      title: t('停用行业知识素材包'),
      content: t('停用后项目不能再新增绑定这个素材包，已绑定项目仍保留历史记录。'),
      okText: t('停用'),
      cancelText: t('取消'),
      onOk: togglePackStatus,
    })
    return
  }
  if (selectedPack.value.source_summary?.source_type === 'ai_generated_industry_pack' && !selectedPack.value.source_summary?.human_confirmed) {
    Modal.confirm({
      title: t('确认启用 AI 生成素材包'),
      content: t('启用表示管理员已确认这份候选草稿适合进入项目复用。启用后项目可以绑定使用，但建模仍以项目资料和数据依据优先。'),
      okText: t('确认启用'),
      cancelText: t('取消'),
      onOk: togglePackStatus,
    })
    return
  }
  togglePackStatus()
}
</script>

<template>
  <div class="industry-pack-panel">
    <aside class="pack-list">
      <div class="pack-list-header">
        <div>
          <h3>{{ $t('行业知识素材') }}</h3>
          <span>{{ $t('\u007b0\u007d 个素材包', [packs.length]) }}</span>
        </div>
        <div
          v-if="canManageIndustryKnowledge"
          class="pack-list-actions"
        >
          <a-button
            size="small"
            @click="openGenerateModal"
          > {{ $t('AI 生成素材包') }} </a-button>
          <a-button
            size="small"
            type="primary"
            @click="openImportModal"
          > {{ $t('导入') }} </a-button>
        </div>
      </div>
      <div class="pack-list-filter">
        <a-input
          v-model:value="packSearchKeyword"
          allow-clear
          size="small"
          :placeholder="$t('搜索行业、场景或素材包')"
        />
      </div>

      <a-spin
        class="pack-list-spin"
        :spinning="loading"
      >
        <div
          v-if="filteredPacks.length"
          class="pack-items"
        >
          <button
            v-for="pack in filteredPacks"
            :key="pack.id"
            class="pack-item"
            :class="{ active: Number(selectedPackId) === Number(pack.id), disabled: pack.status === 'disabled' }"
            type="button"
            @click="selectPack(pack)"
          >
            <span class="pack-name">{{ pack.name }}</span>
            <span class="pack-meta">
              {{ $t('\u007b0\u007d · \u007b1\u007d 条素材', [pack.industry_id || $t('通用'), pack.asset_count || pack.assets?.length || 0]) }} <em>{{ formatPackSourceBadge(pack) }}</em>
            </span>
          </button>
        </div>
        <div
          v-else
          class="empty-state"
        >
          {{ packs.length ? $t('没有匹配的素材包') : $t('暂无行业知识素材包') }}
        </div>
      </a-spin>
    </aside>

    <main
      v-if="selectedPack"
      class="pack-detail"
    >
      <div class="detail-toolbar">
        <div>
          <h2>{{ selectedPack.name }}</h2>
          <p>{{ $t('行业素材只作为建模前候选参考，正式本体仍以项目资料、数据和业务问题为准。') }}</p>
        </div>
        <div class="toolbar-actions">
          <a-segmented
            v-model:value="activeView"
            :options="viewOptions"
          />
          <a-button
            v-if="canManageIndustryKnowledge"
            @click="exportSelectedPack"
          > {{ $t('导出') }} </a-button>
          <a-button
            v-if="canManageIndustryKnowledge"
            :loading="saving"
            @click="confirmToggleStatus"
          >
            {{ selectedPack.status === 'published' ? $t('停用') : $t('启用') }}
          </a-button>
          <a-button
            v-if="canManageIndustryKnowledge"
            type="primary"
            :loading="saving"
            @click="savePack"
          > {{ $t('保存') }} </a-button>
          <a-button
            v-if="canManageIndustryKnowledge"
            danger
            @click="confirmDeletePack"
          > {{ $t('删除素材包') }} </a-button>
        </div>
      </div>

      <div
        v-if="selectedPackDetailError"
        class="pack-detail-loading pack-detail-loading--error"
      >
        <strong>{{ $t('素材包详情加载失败') }}</strong>
        <span>{{ selectedPackDetailError }}</span>
        <a-button
          size="small"
          @click="ensurePackDetail(selectedPackId, { force: true })"
        > {{ $t('重试') }} </a-button>
      </div>

      <div
        v-else-if="selectedPackDetailLoading || !selectedPackDetailLoaded"
        class="pack-detail-loading"
      >
        <a-skeleton
          active
          :paragraph="{ rows: 8 }"
        />
        <span>{{ $t('正在加载素材包内容和素材图谱...') }}</span>
      </div>

      <div
        v-else-if="activeView === 'graph'"
        class="graph-layout"
        :class="{ 'graph-layout--wide': !showGraphInspector }"
      >
        <section
          class="knowledge-graph-canvas"
          :class="{ 'knowledge-graph-canvas--split': showGraphCategorySubgraph }"
        >
          <div class="graph-pathbar">
            <div class="graph-pathbar-main">
              <span>{{ $t('行业知识素材') }}</span>
              <strong>{{ graphRenderingHint }}</strong>
              <span>{{ $t('\u007b0\u007d 个节点 · \u007b1\u007d 条连线', [graphNodes.length, graphEdges.length]) }}</span>
            </div>
            <button
              v-if="selectedGraphNode"
              type="button"
              class="graph-reset-button"
              @click="resetGraphFocus"
            > {{ $t('收起') }} </button>
          </div>
          <div class="graph-legend">
            <span class="legend-dot legend-dot--community">{{ $t('素材类别') }}</span>
            <span class="legend-dot legend-dot--object">{{ $t('候选对象') }}</span>
            <span class="legend-dot legend-dot--material">{{ $t('语义素材') }}</span>
          </div>
          <SemanticGraph2D
            class="industry-semantic-graph"
            :nodes="graphNodes"
            :links="graphEdges"
            :type-label-map="typeLabelMap"
            label-mode="compact"
            @node-click="handleGraphNodeClick"
          />
          <div
            v-if="showGraphCategorySubgraph"
            class="graph-subgraph-panel"
          >
            <div class="graph-subgraph-head">
              <div>
                <span>{{ $t('展开视图') }}</span>
                <strong>{{ categorySubgraphTitle }}</strong>
              </div>
              <button
                class="graph-subgraph-close"
                type="button"
                @click="resetGraphFocus"
              > {{ $t('收起') }} </button>
            </div>
            <SemanticGraph2D
              class="graph-subgraph-canvas"
              :nodes="categorySubgraphNodes"
              :links="categorySubgraphEdges"
              :type-label-map="typeLabelMap"
              label-mode="names"
              @node-click="handleCategorySubgraphNodeClick"
            />
            <div class="graph-subgraph-summary">
              <span>{{ $t('\u007b0\u007d 条素材', [selectedCategoryInspectorAssets.length]) }}</span>
              <span>{{ $t('\u007b0\u007d 个节点', [categorySubgraphNodes.length]) }}</span>
              <span>{{ $t('\u007b0\u007d 条关系', [categorySubgraphEdges.length]) }}</span>
            </div>
          </div>
          <div
            v-if="!showGraphInspector && !showGraphCategorySubgraph"
            class="graph-empty-guide"
          >
            <strong>{{ $t('点击任意节点查看明细') }}</strong>
            <span>{{ $t('首屏聚合展示素材包和大类。点击大类在右侧查看内容，点击对象继续查看属性和关联关系。') }}</span>
          </div>
        </section>
        <aside
          v-if="showGraphInspector"
          class="graph-inspector"
        >
          <button
            class="graph-inspector-close"
            type="button"
            @click="resetGraphFocus"
          > {{ $t('收起') }} </button>
          <template v-if="selectedGraphNode?.level === 'center'">
            <span class="inspector-type">{{ $t('行业知识素材包') }}</span>
            <h3>{{ selectedPack.name }}</h3>
            <p>{{ selectedPack.description || $t('行业素材只作为建模前候选参考，正式本体仍以项目资料、数据和业务问题为准。') }}</p>
            <div class="community-stats">
              <span>{{ $t('\u007b0\u007d 条素材', [selectedAssets.length]) }}</span>
              <span>{{ $t('\u007b0\u007d 个对象属性', [graphVirtualAttributeAssets.length]) }}</span>
              <span>{{ $t('\u007b0\u007d 类素材', [graphFullTypeGroups.length]) }}</span>
            </div>
          </template>
          <template v-else-if="graphInspectorAsset">
            <span class="inspector-type">{{ typeLabelMap[graphInspectorAsset.asset_type] || graphInspectorAsset.asset_type }}</span>
            <h3>{{ graphInspectorAsset.title }}</h3>
            <p>{{ graphInspectorAsset.summary || $t('暂无说明') }}</p>
            <div
              v-if="graphInspectorAsset.parentObject"
              class="asset-relation-line"
            > {{ $t('所属对象：\u007b0\u007d', [graphInspectorAsset.parentObject.title]) }}
            </div>
            <div
              v-if="graphInspectorAsset.asset_type === 'relation'"
              class="asset-relation-line"
            >
              {{ assetRelationText(graphInspectorAsset) }}
            </div>
            <div
              v-if="assetDetailItems(graphInspectorAsset).length"
              class="asset-detail-chips"
            >
              <span
                v-for="item in assetDetailItems(graphInspectorAsset).slice(0, 18)"
                :key="`${graphInspectorAsset.id || graphInspectorAsset.asset_key}-${item}`"
              >
                {{ item }}
              </span>
              <em v-if="assetDetailItems(graphInspectorAsset).length > 18">{{ $t('还有 \u007b0\u007d 项', [assetDetailItems(graphInspectorAsset).length - 18]) }}</em>
            </div>
          </template>
          <template v-else>
            <h3>{{ $t('素材包说明') }}</h3>
            <p>{{ selectedPack.description || $t('暂无说明') }}</p>
          </template>
          <div
            v-if="selectedObjectAttributeRows.length"
            class="inspector-block object-attribute-panel"
          >
            <strong>{{ graphInspectorAsset?.asset_type === 'object' ? $t('对象属性') : $t('对象与属性') }}</strong>
            <div
              v-for="row in selectedObjectAttributeRows"
              :key="row.object.id || row.object.asset_key"
              class="object-attribute-group"
              :class="{ selected: isSelectedInspectorObject(row.object) }"
              role="button"
              tabindex="0"
              @click="selectInspectorObject(row.object)"
              @keydown.enter.prevent="selectInspectorObject(row.object)"
            >
              <div class="object-attribute-title">
                <span>{{ row.object.title }}</span>
                <em>{{ $t('\u007b0\u007d 个属性', [row.attributes.length]) }}</em>
              </div>
              <div class="object-attribute-list">
                <span
                  v-for="item in row.attributes.slice(0, 16)"
                  :key="`${row.object.id || row.object.asset_key}-${item}`"
                >
                  {{ item }}
                </span>
                <em v-if="row.attributes.length > 16">{{ $t('还有 \u007b0\u007d 项', [row.attributes.length - 16]) }}</em>
              </div>
            </div>
          </div>
          <div
            v-if="selectedRelatedRelationRows.length"
            class="inspector-block relation-panel"
          >
            <strong>{{ graphInspectorAsset?.asset_type === 'object' || graphInspectorAsset?.parentObject ? $t('关联关系') : $t('关系明细') }}</strong>
            <div class="relation-list">
              <div
                v-for="row in selectedRelatedRelationRows.slice(0, 12)"
                :key="row.asset.id || row.asset.asset_key"
                class="relation-card"
              >
                <div>
                  <span>{{ row.endpoints.source || $t('对象') }}</span>
                  <b>{{ row.predicate }}</b>
                  <span>{{ row.endpoints.target || $t('对象') }}</span>
                </div>
                <p>{{ row.asset.summary || row.asset.title }}</p>
              </div>
              <em v-if="selectedRelatedRelationRows.length > 12">{{ $t('还有 \u007b0\u007d 条关系', [selectedRelatedRelationRows.length - 12]) }}</em>
            </div>
          </div>
          <div
            v-if="graphAttachmentGroups.length"
            class="inspector-block material-detail-panel"
          >
            <strong>{{ graphInspectorMaterialGroup || graphInspectorCategoryGroup ? $t('素材明细') : graphInspectorAsset?.asset_type === 'object' ? $t('相关规则、流程与指标') : $t('主题规则、流程与指标') }}</strong>
            <div
              v-for="group in graphAttachmentGroups"
              :key="group.type"
              class="material-detail-group"
            >
              <div class="material-detail-title">
                <span>{{ group.label }}</span>
                <em>{{ $t('\u007b0\u007d 条', [group.assets.length]) }}</em>
              </div>
              <article
                v-for="asset in group.assets.slice(0, 6)"
                :key="asset.id || asset.asset_key"
                class="material-detail-card"
              >
                <strong>{{ asset.title }}</strong>
                <p>{{ asset.summary || $t('暂无说明') }}</p>
                <div
                  v-if="assetDetailItems(asset).length"
                  class="material-detail-chips"
                >
                  <span
                    v-for="item in assetDetailItems(asset).slice(0, 6)"
                    :key="`${asset.id || asset.asset_key}-${item}`"
                  >
                    {{ item }}
                  </span>
                  <em v-if="assetDetailItems(asset).length > 6">{{ $t('还有 \u007b0\u007d 项', [assetDetailItems(asset).length - 6]) }}</em>
                </div>
              </article>
              <span
                v-if="group.assets.length > 6"
                class="attachment-more"
              >{{ $t('还有 \u007b0\u007d 条', [group.assets.length - 6]) }}</span>
            </div>
          </div>
          <div class="inspector-block">
            <strong>{{ $t('建模使用边界') }}</strong>
            <span>{{ $t('行业素材只提供建模参考。正式本体仍需结合项目资料、业务问题、Schema 和样本依据确认。') }}</span>
          </div>
          <div class="inspector-block">
            <strong>{{ $t('适合查看什么') }}</strong>
            <span>{{ $t('从中心素材包向外看完整行业语义：第一圈是素材类别，外圈是具体对象、属性、关系、规则、流程、术语、指标、码表、质量约束和适用场景。点击任意节点可在这里查看明细。') }}</span>
          </div>
        </aside>
      </div>

      <div
        v-else-if="activeView === 'list'"
        class="detail-grid"
      >
        <section class="edit-section">
          <h3>{{ $t('基础信息') }}</h3>
          <a-form layout="vertical">
            <a-form-item :label="$t('名称')">
              <a-input
                v-model:value="form.name"
                :disabled="!canManageIndustryKnowledge"
              />
            </a-form-item>
            <a-form-item :label="$t('行业标识')">
              <a-input
                v-model:value="form.industry_id"
                :disabled="!canManageIndustryKnowledge"
                :placeholder="$t('如 retail、finance、manufacturing')"
              />
            </a-form-item>
            <a-form-item :label="$t('状态')">
              <a-select
                v-model:value="form.status"
                :disabled="!canManageIndustryKnowledge"
                :options="[
                  { label: $t('草稿'), value: 'draft' },
                  { label: $t('启用'), value: 'published' },
                  { label: $t('停用'), value: 'disabled' },
                ]"
              />
            </a-form-item>
            <a-form-item :label="$t('标签')">
              <a-input
                v-model:value="form.tagsText"
                :disabled="!canManageIndustryKnowledge"
                :placeholder="$t('用逗号分隔')"
              />
            </a-form-item>
            <a-form-item :label="$t('说明')">
              <a-textarea
                v-model:value="form.description"
                :disabled="!canManageIndustryKnowledge"
                :rows="3"
              />
            </a-form-item>
          </a-form>
        </section>

        <section class="assets-section">
          <div class="asset-list-head">
            <div class="asset-summary">
              <span class="status-pill">{{ statusLabel }}</span>
              <span
                v-for="(count, type) in selectedAssetCounts"
                :key="type"
              >{{ typeLabelMap[type] || type }} {{ count }}</span>
            </div>
            <a-button
              v-if="canManageIndustryKnowledge"
              size="small"
              type="primary"
              @click="openAssetEditor()"
            > {{ $t('新增素材') }} </a-button>
          </div>
          <div class="asset-list">
            <div
              v-for="asset in selectedAssets"
              :key="asset.id || asset.asset_key"
              class="asset-row"
            >
              <span class="asset-type">{{ typeLabelMap[asset.asset_type] || asset.asset_type }}</span>
              <div class="asset-main">
                <strong>{{ asset.title }}</strong>
                <p>{{ asset.summary || $t('暂无说明') }}</p>
                <div
                  v-if="assetRelationText(asset)"
                  class="asset-relation-line"
                >
                  {{ assetRelationText(asset) }}
                </div>
                <div
                  v-if="assetDetailItems(asset).length"
                  class="asset-detail-chips"
                >
                  <span
                    v-for="item in assetDetailItems(asset).slice(0, 12)"
                    :key="`${asset.id || asset.asset_key}-${item}`"
                  >
                    {{ item }}
                  </span>
                  <em v-if="assetDetailItems(asset).length > 12"> {{ $t('还有 \u007b0\u007d 项', [assetDetailItems(asset).length - 12]) }} </em>
                </div>
              </div>
              <span class="asset-status">{{ asset.status === 'disabled' ? $t('停用') : $t('可用') }}</span>
              <div
                v-if="canManageIndustryKnowledge"
                class="asset-actions"
              >
                <a-button
                  size="small"
                  type="link"
                  @click="openAssetEditor(asset)"
                > {{ $t('编辑') }} </a-button>
                <a-button
                  size="small"
                  type="link"
                  danger
                  @click="confirmDeleteAsset(asset)"
                > {{ $t('删除') }} </a-button>
              </div>
            </div>
          </div>
        </section>
      </div>

    </main>

    <main
      v-else
      class="pack-detail empty-detail"
    > {{ $t('请选择一个行业知识素材包') }} </main>

    <a-modal
      v-model:open="showImportModal"
      :title="$t('导入行业知识素材包')"
      width="720px"
      :confirm-loading="importing"
      :ok-text="$t('导入')"
      :cancel-text="$t('取消')"
      @ok="submitImport"
    >
      <div class="import-guide">
        <strong>{{ $t('导入方式') }}</strong>
        <a-segmented
          v-model:value="importMode"
          :options="importModeOptions"
        />
        <p>{{ $t('普通导入适合上传平台导出的素材包文件；高级 JSON 只用于系统集成或实施人员维护。') }}</p>
      </div>
      <div class="import-toolbar">
        <label class="file-import">
          <span>{{ $t('上传素材包文件') }}</span>
          <input
            type="file"
            accept="application/json,.json"
            @change="handleImportFile"
          >
        </label>
        <a-checkbox v-model:checked="importOverwrite"> {{ $t('同键同版本时覆盖') }} </a-checkbox>
      </div>
      <div class="import-preview">
        <strong>{{ $t('解析预览') }}</strong>
        <p>{{ importPreview.message }}</p>
        <div class="import-preview-tags">
          <span
            v-for="(count, type) in importPreview.counts"
            :key="type"
          >
            {{ typeLabelMap[type] || type }} {{ count }}
          </span>
          <span v-if="!importPreview.total">{{ $t('等待上传或粘贴') }}</span>
        </div>
      </div>
      <a-textarea
        v-model:value="importText"
        :rows="importMode === 'advanced' ? 12 : 7"
        :placeholder="importMode === 'advanced' ? $t('粘贴行业知识素材包 JSON 内容') : $t('也可以粘贴平台导出的素材包文件内容，系统会先解析预览，再导入。')"
      />
    </a-modal>

    <a-modal
      v-model:open="showAssetEditor"
      :title="editingAsset ? $t('编辑行业素材') : $t('新增行业素材')"
      width="680px"
      :confirm-loading="assetSaving"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      @ok="submitAssetEditor"
    >
      <a-form
        class="asset-editor-form"
        layout="vertical"
      >
        <div class="asset-editor-grid">
          <a-form-item :label="$t('素材标识')">
            <a-input
              v-model:value="assetForm.asset_key"
              :placeholder="$t('如 object_customer')"
            />
          </a-form-item>
          <a-form-item :label="$t('素材类型')">
            <a-select
              v-model:value="assetForm.asset_type"
              :options="assetTypeOptions"
            />
          </a-form-item>
        </div>
        <div class="asset-editor-grid">
          <a-form-item :label="$t('名称')">
            <a-input v-model:value="assetForm.title" />
          </a-form-item>
          <a-form-item :label="$t('规范名称')">
            <a-input
              v-model:value="assetForm.canonical_name"
              :placeholder="$t('默认同名称')"
            />
          </a-form-item>
        </div>
        <div class="asset-editor-grid">
          <a-form-item :label="$t('状态')">
            <a-select
              v-model:value="assetForm.status"
              :options="[
                { label: $t('可用'), value: 'active' },
                { label: $t('停用'), value: 'disabled' },
              ]"
            />
          </a-form-item>
          <a-form-item :label="$t('标签')">
            <a-input
              v-model:value="assetForm.tagsText"
              :placeholder="$t('用逗号分隔')"
            />
          </a-form-item>
        </div>
        <a-form-item :label="$t('摘要')">
          <a-textarea
            v-model:value="assetForm.summary"
            :rows="2"
          />
        </a-form-item>
        <a-form-item :label="$t('结构化内容 JSON')">
          <a-textarea
            v-model:value="assetForm.payloadText"
            :rows="8"
            :placeholder="$t('例如 \u007b\u0022attributes\u0022:[\u007b\u0022name\u0022:\u0022customerId\u0022,\u0022display_name\u0022:\u0022客户ID\u0022\u007d]\u007d')"
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="showGenerateModal"
      :title="$t('AI 生成素材包')"
      width="760px"
      :confirm-loading="generating"
      :ok-text="$t('生成草稿')"
      :cancel-text="$t('取消')"
      @ok="submitGeneratePack"
    >
      <div class="generate-modal-layout">
        <section class="generate-section">
          <h4>{{ $t('生成目标') }}</h4>
          <div class="generate-form-grid">
            <a-form-item :label="$t('行业名称')">
              <a-input
                v-model:value="generateForm.industry_name"
                :placeholder="$t('如零售电商、金融、制造')"
              />
            </a-form-item>
            <a-form-item :label="$t('行业标识')">
              <a-input
                v-model:value="generateForm.industry_id"
                :placeholder="$t('如 retail_ecommerce')"
              />
            </a-form-item>
            <a-form-item :label="$t('行业场景')">
              <a-input
                v-model:value="generateForm.scenario"
                :placeholder="$t('如售后服务、客户运营')"
              />
            </a-form-item>
          </div>
          <a-form-item :label="$t('素材包标识')">
            <a-input
              v-model:value="generateForm.pack_key"
              :placeholder="$t('可不填，系统会按行业和场景生成')"
            />
          </a-form-item>
        </section>

        <section class="generate-section">
          <h4>{{ $t('生成范围') }}</h4>
          <p class="deep-generation-hint">{{ $t('固定生成深度研究包，会自动扩展对象、属性、关系、规则、流程和指标，生成后先作为候选草稿。') }}</p>
          <div class="source-policy-grid">
            <a-checkbox v-model:checked="generateForm.source_policy.use_model_knowledge"> {{ $t('使用模型行业知识') }} </a-checkbox>
            <a-checkbox v-model:checked="generateForm.source_policy.use_existing_packs"> {{ $t('参考已有行业包') }} </a-checkbox>
            <a-checkbox v-model:checked="generateForm.source_policy.use_uploaded_materials"> {{ $t('结合上传材料') }} </a-checkbox>
          </div>
          <p>{{ $t('管理员确认后可供项目绑定使用；项目建模仍以用户资料、数据来源和业务问题优先。') }}</p>
        </section>

        <section class="generate-section">
          <h4>{{ $t('生成流水线') }}</h4>
          <a-progress
            :percent="generationProgressPercent"
            :status="generating ? 'active' : generationJob?.status === 'completed' ? 'success' : 'normal'"
            size="small"
          />
          <p>{{ generationStatusText }}</p>
          <div class="generation-pipeline">
            <span
              v-for="step in generationSteps"
              :key="step.key"
              :class="{ completed: step.status === 'completed', running: step.status === 'running' }"
            >
              {{ step.label }}
            </span>
          </div>
        </section>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.industry-pack-panel {
  display: grid;
  grid-template-columns: 280px 1fr;
  height: 100%;
  min-height: 0;
  background: #f8fafc;
}

.pack-list {
  border-right: 1px solid #e2e8f0;
  background: #fff;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.pack-list-header {
  padding: 14px 16px;
  border-bottom: 1px solid #eef2f7;
  display: grid;
  grid-template-columns: 1fr;
  gap: 12px;
}

.pack-list-header h3,
.detail-toolbar h2,
.edit-section h3 {
  margin: 0;
}

.pack-list-header h3 {
  font-size: 14px;
  color: #0f172a;
}

.pack-list-header span,
.pack-meta,
.detail-toolbar p,
.asset-main p {
  color: #64748b;
  font-size: 12px;
}

.pack-meta em {
  margin-left: 6px;
  font-style: normal;
  color: #475569;
}

.pack-list-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-start;
}

.pack-list-filter {
  flex: 0 0 auto;
  padding: 10px 14px;
  border-bottom: 1px solid #eef2f7;
  background: #fff;
}

.pack-list :deep(.ant-spin-nested-loading) {
  min-height: 0;
  flex: 1 1 auto;
  overflow: hidden;
}

.pack-list :deep(.ant-spin-container) {
  height: 100%;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.pack-items {
  min-height: 0;
  flex: 1 1 auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  overflow-y: auto;
  scrollbar-gutter: stable;
}

.pack-item {
  border: 0;
  background: transparent;
  text-align: left;
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.pack-item:hover {
  background: #f1f5f9;
}

.pack-item.active {
  background: #eef2ff;
  box-shadow: inset 0 0 0 1px #c7d2fe;
}

.pack-item.disabled {
  opacity: 0.62;
}

.pack-name {
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
}

.pack-detail {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.pack-detail-loading {
  min-height: 0;
  flex: 1 1 auto;
  display: grid;
  align-content: center;
  gap: 12px;
  padding: 32px;
  color: #64748b;
  font-size: 13px;
}

.pack-detail-loading--error {
  justify-items: start;
}

.pack-detail-loading--error strong {
  color: #0f172a;
  font-size: 14px;
}

.detail-toolbar {
  flex-shrink: 0;
  background: #fff;
  border-bottom: 1px solid #eef2f7;
  padding: 14px 18px;
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
}

.detail-toolbar h2 {
  font-size: 16px;
  color: #0f172a;
}

.detail-toolbar p {
  margin: 4px 0 0;
}

.toolbar-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  flex-shrink: 0;
}

.graph-layout {
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 260px;
  gap: 12px;
  padding: 14px;
  overflow: hidden;
}

.graph-layout--wide {
  grid-template-columns: minmax(0, 1fr);
}

.knowledge-graph-canvas {
  position: relative;
  min-height: calc(100vh - 210px);
  overflow: hidden;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background:
    linear-gradient(rgba(148, 163, 184, .10) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, .10) 1px, transparent 1px),
    #ffffff;
  background-size: 24px 24px;
}

.graph-pathbar {
  position: absolute;
  top: 12px;
  left: 12px;
  right: 82px;
  z-index: 3;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border: 1px solid rgba(226, 232, 240, 0.94);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 8px 20px rgba(15, 23, 42, 0.06);
}

.graph-pathbar-main {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  color: #64748b;
  font-size: 12px;
}

.graph-pathbar-main strong {
  color: #0f172a;
  font-size: 13px;
}

.graph-reset-button {
  flex: 0 0 auto;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #dbe4f0;
  border-radius: 6px;
  background: #f8fafc;
  color: #475569;
  cursor: pointer;
  font-size: 12px;
}

.graph-reset-button:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.graph-legend {
  position: absolute;
  top: 58px;
  left: 12px;
  z-index: 3;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-width: calc(100% - 24px);
}

.legend-dot {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: rgba(255, 255, 255, .9);
  color: #475569;
  font-size: 11px;
}

.legend-dot::before {
  content: '';
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: #64748b;
}

.industry-semantic-graph {
  position: absolute;
  inset: 0;
  z-index: 1;
  padding-top: 36px;
}

.knowledge-graph-canvas--split .industry-semantic-graph {
  right: 68%;
  left: -4%;
  width: auto;
}

.graph-subgraph-panel {
  position: absolute;
  top: 70px;
  right: 18px;
  bottom: 18px;
  left: 36%;
  z-index: 4;
  overflow: hidden;
  border: 1px solid rgba(203, 213, 225, 0.9);
  border-radius: 10px;
  background:
    linear-gradient(rgba(148, 163, 184, .08) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, .08) 1px, transparent 1px),
    #ffffff;
  background-size: 24px 24px;
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.08);
}

.graph-subgraph-head {
  position: absolute;
  top: 10px;
  left: 10px;
  right: 10px;
  z-index: 5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border: 1px solid rgba(226, 232, 240, 0.94);
  border-radius: 8px;
  background: #ffffff;
}

.graph-subgraph-head div {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.graph-subgraph-head span,
.graph-subgraph-summary span {
  color: #64748b;
  font-size: 12px;
}

.graph-subgraph-head strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.graph-subgraph-close {
  flex: 0 0 auto;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #dbe4f0;
  border-radius: 6px;
  background: #f8fafc;
  color: #475569;
  cursor: pointer;
  font-size: 12px;
}

.graph-subgraph-close:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.graph-subgraph-canvas {
  position: absolute;
  inset: 0;
  z-index: 1;
  padding-top: 44px;
}

.graph-subgraph-summary {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 5;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.graph-subgraph-summary span {
  padding: 3px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #ffffff;
}

.graph-empty-guide {
  position: absolute;
  left: 18px;
  bottom: 18px;
  z-index: 3;
  max-width: 360px;
  display: grid;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid rgba(226, 232, 240, 0.94);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.06);
}

.graph-empty-guide strong {
  color: #0f172a;
  font-size: 13px;
}

.graph-empty-guide span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.55;
}

.legend-dot--community::before {
  background: #2563eb;
}

.legend-dot--object::before {
  background: #4f46e5;
}

.legend-dot--relation::before {
  background: #0891b2;
}

.legend-dot--material::before {
  background: #ea580c;
}

.legend-dot--attachment::before {
  background: #64748b;
}

.legend-dot--attribute::before {
  background: #f0fdf4;
}

.legend-dot--rule::before {
  background: #fff7ed;
}

.legend-dot--term::before {
  background: #fdf2f8;
}

.legend-dot--flow::before {
  background: #f5f3ff;
}

.legend-dot--scenario::before {
  background: #eff6ff;
}

.legend-dot--standard::before {
  background: #f8fafc;
}

.legend-dot--metric::before {
  background: #ecfdf5;
}

.legend-dot--code::before {
  background: #fefce8;
}

.legend-dot--quality::before {
  background: #fef2f2;
}

.graph-inspector {
  position: relative;
  min-height: 0;
  max-height: calc(100vh - 210px);
  display: grid;
  align-content: start;
  gap: 12px;
  overflow-y: auto;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
  padding: 14px;
}

.graph-inspector-close {
  position: absolute;
  top: 10px;
  right: 10px;
  height: 24px;
  padding: 0 9px;
  border: 1px solid #dbe4f0;
  border-radius: 6px;
  background: #f8fafc;
  color: #475569;
  cursor: pointer;
  font-size: 12px;
}

.graph-inspector-close:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4338ca;
}

.graph-inspector h3 {
  margin: 0;
  color: #0f172a;
  font-size: 14px;
}

.graph-inspector p,
.inspector-block span,
.import-guide p,
.import-preview p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}

.inspector-block {
  display: grid;
  gap: 5px;
  padding-top: 12px;
  border-top: 1px solid #f1f5f9;
}

.community-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.community-stats span,
.inspector-type {
  width: fit-content;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  padding: 3px 8px;
  font-size: 12px;
}

.object-attribute-panel,
.relation-panel,
.material-detail-panel {
  gap: 10px;
}

.object-attribute-group {
  display: grid;
  gap: 7px;
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  cursor: pointer;
}

.object-attribute-group:hover,
.object-attribute-group:focus-visible {
  border-color: #c7d2fe;
  background: #f8fbff;
  outline: none;
}

.object-attribute-group.selected {
  border-color: #a5b4fc;
  background: #eef2ff;
}

.object-attribute-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.object-attribute-title span {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  font-weight: 760;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.object-attribute-title em {
  flex: 0 0 auto;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
}

.object-attribute-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.object-attribute-list span,
.object-attribute-list em {
  max-width: 100%;
  min-height: 24px;
  padding: 4px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #ffffff;
  color: #475569;
  font-size: 12px;
  font-style: normal;
  line-height: 15px;
}

.relation-list,
.material-detail-group {
  display: grid;
  gap: 8px;
}

.relation-card,
.material-detail-card {
  display: grid;
  gap: 5px;
  padding: 9px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.relation-card div {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 6px;
}

.relation-card span,
.relation-card b {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.relation-card span {
  color: #334155;
  font-size: 12px;
}

.relation-card b {
  padding: 2px 7px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 11px;
  font-weight: 700;
}

.relation-card p,
.material-detail-card p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.55;
}

.relation-list > em {
  color: #94a3b8;
  font-size: 12px;
  font-style: normal;
}

.material-detail-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.material-detail-title span {
  color: #334155;
  font-size: 12px;
  font-weight: 700;
}

.material-detail-title em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
}

.material-detail-card strong {
  color: #0f172a;
  font-size: 12px;
}

.material-detail-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.material-detail-chips span,
.material-detail-chips em {
  max-width: 100%;
  overflow: hidden;
  padding: 2px 7px;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.attachment-more {
  color: #94a3b8;
  font-size: 12px;
}

.inspector-block strong,
.import-guide strong,
.import-preview strong {
  color: #0f172a;
  font-size: 13px;
}

.detail-grid {
  min-height: 0;
  display: grid;
  grid-template-columns: 360px 1fr;
  overflow: hidden;
}

.edit-section {
  background: #fff;
  border-right: 1px solid #e2e8f0;
  padding: 16px;
  overflow-y: auto;
}

.edit-section h3 {
  font-size: 14px;
  margin-bottom: 14px;
  color: #0f172a;
}

.assets-section {
  padding: 14px 16px;
  overflow-y: auto;
}

.asset-list-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.asset-summary {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.asset-summary span,
.asset-type,
.asset-status {
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  padding: 3px 9px;
  font-size: 12px;
}

.asset-summary .status-pill {
  background: #eef2ff;
  color: #4338ca;
}

.asset-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.asset-row {
  display: grid;
  grid-template-columns: 88px 1fr 52px 88px;
  gap: 10px;
  align-items: start;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.asset-main {
  min-width: 0;
}

.asset-main strong {
  display: block;
  color: #0f172a;
  font-size: 13px;
}

.asset-main p {
  margin: 4px 0 0;
  line-height: 1.5;
}

.asset-actions {
  display: flex;
  justify-content: flex-end;
  gap: 2px;
}

.asset-actions :deep(.ant-btn-link) {
  height: 24px;
  padding: 0 3px;
  font-size: 12px;
}

.asset-editor-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
}

.asset-relation-line {
  width: fit-content;
  max-width: 100%;
  margin-top: 7px;
  padding: 4px 8px;
  overflow: hidden;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.asset-detail-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 8px;
}

.asset-detail-chips span,
.asset-detail-chips em {
  max-width: 180px;
  overflow: hidden;
  padding: 2px 7px;
  border-radius: 999px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.asset-detail-chips em {
  color: #94a3b8;
}

.empty-state,
.empty-detail {
  display: flex;
  align-items: center;
  justify-content: center;
  color: #94a3b8;
  font-size: 13px;
}

.import-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
  gap: 12px;
}

.import-guide,
.import-preview {
  display: grid;
  gap: 8px;
  margin-bottom: 12px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.import-guide {
  grid-template-columns: auto auto 1fr;
  align-items: center;
}

.import-guide p {
  justify-self: end;
}

.import-preview-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.import-preview-tags span {
  padding: 2px 8px;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 12px;
}

.file-import {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  cursor: pointer;
  color: #334155;
  font-size: 13px;
}

.file-import input {
  display: none;
}

.generate-modal-layout {
  display: grid;
  gap: 12px;
}

.generate-section {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.generate-section h4 {
  margin: 0;
  color: #0f172a;
  font-size: 13px;
}

.generate-section p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}

.deep-generation-hint {
  padding: 8px 10px;
  border-radius: 6px;
  background: #fff;
  border: 1px solid #e2e8f0;
}

.generate-form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
}

.source-policy-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 12px;
}

.generation-pipeline {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.generation-pipeline span {
  padding: 4px 9px;
  border-radius: 999px;
  border: 1px solid #e2e8f0;
  background: #fff;
  color: #475569;
  font-size: 12px;
}

.generation-pipeline span.completed {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #3730a3;
}

.generation-pipeline span.running {
  border-color: #bfdbfe;
  background: #eff6ff;
  color: #1d4ed8;
}

@media (max-width: 1280px) {
  .detail-toolbar {
    align-items: stretch;
    flex-direction: column;
  }

  .toolbar-actions {
    justify-content: flex-start;
  }

  .graph-layout {
    grid-template-columns: 1fr;
  }

  .graph-inspector {
    max-height: 220px;
  }
}
</style>
