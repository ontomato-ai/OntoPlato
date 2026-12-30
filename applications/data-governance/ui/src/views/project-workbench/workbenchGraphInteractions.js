import { t } from '@/i18n'
export function createWorkbenchGraphInteractions(context = {}) {
  const {
    activeRailTab,
    activeWorkbenchGraphView,
    buildRelationKey,
    buildStructureFocusFromTreeNode,
    editDrawerOpen,
    editingWorkbenchTarget,
    findOntologyAttributeTreeNode,
    findOntologyObjectTreeNode,
    findSourceTableTreeNode,
    findSourceFieldTreeNode,
    findNodePathInTree,
    expandTreeNodePath,
    scrollTreeNodeIntoView,
    inspectorTab,
    inspectorTabKeys,
    lastKnownWorkbenchGraphView,
    openRightContextPanel,
    pendingStructureFocus,
    resourcePanelOpen,
    relationDomainFilter,
    revealResourcePane,
    resolveNodeType,
    openObjectIdentityRuleEditor,
    selectedKnowledgeReferenceClassNames,
    selectedOntologyRelationGroupKey,
    selectedOntologyRelationKey,
    selectedTreeKey,
    selectedTreeNode,
    selectedWorkbenchResource,
    nextTick = callback => callback?.(),
    treeIndex,
    showTransientKnowledgeGraphTab,
    attributeSourceFocus,
    structureFocus,
    structureFocusRevision,
  } = context

  function clearAttributeSourceFocus() {
    if (attributeSourceFocus) attributeSourceFocus.value = null
  }

  function applyStructureFocus(focus) {
    structureFocus.value = focus
      ? { ...focus, _focusRevision: ++structureFocusRevision.value }
      : null
  }

  function handleTreeSelect(keys) {
    if (!keys.length) return
    const key = keys[0]
    const node = treeIndex.value.get(key)
    if (!node) return
    selectTreeNode(node)
  }

  function selectTreeNode(node) {
    if (!node?.key) return
    if (attributeSourceFocus?.value?.fields?.length) {
      const isFocusedSource = attributeSourceFocus.value.fields.some(field => field.key === node.key)
      if (!isFocusedSource) attributeSourceFocus.value = null
    }
    selectedWorkbenchResource.value = null
    selectedTreeKey.value = node.key
    selectedTreeNode.value = node
    const nextFocus = buildStructureFocusFromTreeNode(node)
    pendingStructureFocus.value = nextFocus
    const nodeType = node.nodeType || resolveNodeType(node)
    // 点数据来源/本体树的属性只显示右侧「本体属性详情」浮框；映射规则统一在手动建模画布查看。
    syncOntologyGraphFromTreeSelection(node, nodeType)
    syncSourceGraphFromTreeSelection(node)
    syncRelationGraphFromTreeSelection(node)
    syncKnowledgeGraphFromTreeSelection(node, nextFocus)
    // 用户 2026-09-30（拍板"全删"）：原 questions（业务问题 / 问题验证）老页面已下线，
    // 这里的分支与 `syncQuestionWorkbenchFromTreeSelection` 一并移除。
    // 知识资产分类详情没有实际内容：选中分类节点时不再弹出右侧详情浮框
    if (activeRailTab.value === 'knowledge' && nodeType === 'knowledge-group') {
      resourcePanelOpen.value = false
      return
    }
    // 业务域节点点击只用于联动过滤关系图谱（按域过滤画布），不打开右侧详情浮框：
    // 域详情信息密度低，对象清单在树中已可见，浮框内容与树重复。
    if (activeRailTab.value === 'objects' && nodeType === 'ontology-domain') {
      resourcePanelOpen.value = false
      return
    }
    if (activeRailTab.value === 'objects' && nodeType === 'ontology-attribute') {
      inspectorTab.value = 'detail'
      resourcePanelOpen.value = true
      return
    }
    // 数据来源树选中节点的定位类动作：资源栏若被用户收起，先展开，否则定位结果看不见
    if (activeRailTab.value === 'data') revealResourcePane?.()
    openRightContextPanel(node.defaultDrawerTab)
  }

  function syncSourceGraphFromTreeSelection(node = {}) {
    if (activeRailTab.value !== 'data') return
    const nodeType = node.nodeType || resolveNodeType(node)
    if (nodeType === 'table' || nodeType === 'field') {
      selectedWorkbenchResource.value = null
      activeWorkbenchGraphView.value = 'source'
      lastKnownWorkbenchGraphView.value = 'source'
    }
  }

  function syncOntologyGraphFromTreeSelection(node, nodeType) {
    if (activeRailTab.value !== 'objects') return
    const resolvedNodeType = nodeType || node?.nodeType || resolveNodeType(node)
    const nextFocus = buildStructureFocusFromTreeNode(node || {})
    if (resolvedNodeType === 'ontology-domain') {
      relationDomainFilter.value = String(node.domainKey || '')
      selectedOntologyRelationKey.value = ''
      selectedOntologyRelationGroupKey.value = ''
      selectedWorkbenchResource.value = null
      activeWorkbenchGraphView.value = 'relation'
      lastKnownWorkbenchGraphView.value = 'relation'
      return
    }
    if (resolvedNodeType === 'ontology-object') {
      relationDomainFilter.value = undefined
      selectedOntologyRelationKey.value = ''
      selectedOntologyRelationGroupKey.value = ''
      selectedWorkbenchResource.value = null
      activeWorkbenchGraphView.value = 'relation'
      lastKnownWorkbenchGraphView.value = 'relation'
      return
    }
    if (nodeType === 'ontology-attribute') {
      relationDomainFilter.value = undefined
      selectedWorkbenchResource.value = null
      applyStructureFocus(nextFocus)
    }
  }

  function syncRelationGraphFromTreeSelection(node = {}) {
    const nodeType = node.nodeType || resolveNodeType(node)
    if (nodeType !== 'ontology-relation-group' && nodeType !== 'ontology-relation') return
    activeRailTab.value = 'objects'
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    if (nodeType === 'ontology-relation-group') {
      selectedOntologyRelationKey.value = ''
      selectedOntologyRelationGroupKey.value = String(node.relationGroupKey || '')
      return
    }
    selectedOntologyRelationGroupKey.value = ''
    selectedOntologyRelationKey.value = String(node.relationKey || buildRelationKey(node.payload || {}))
  }

  function parseQuestionSourceFocus(target = {}) {
    const targetType = String(target.targetType || target.target_type || '').toLowerCase()
    if (targetType !== 'field_mapping') return null
    const metadata = target.metadata || target.metadata_json || target.raw || {}
    const tableName = target.tableName || target.table_name || metadata.table_name || metadata.tableName || ''
    const fieldName = target.fieldName || target.field_name || metadata.field_name || metadata.fieldName || ''
    const targetKey = String(target.targetKey || target.target_key || '').trim()
    const [keyTableName, keyFieldName] = targetKey.includes('.') ? targetKey.split('.').slice(-2) : ['', '']
    const resolvedTableName = tableName || keyTableName
    const resolvedFieldName = fieldName || keyFieldName
    if (!resolvedTableName) return null
    return {
      className: target.className || target.class_name || '',
      attributeName: target.attributeName || target.attribute_name || '',
      payload: metadata,
      fields: [{
        tableName: resolvedTableName,
        fieldName: resolvedFieldName || '',
        active: true,
      }],
      activeIndex: 0,
    }
  }

  function deriveQuestionReferenceFocus(node = {}) {
    const refs = node.questionOntologyReferences || {}
    const targets = Array.isArray(refs.targets) ? refs.targets : []
    const classNames = []
    let relationKey = ''
    let sourceFocus = null
    let structureFocusTarget = null
    targets.forEach(target => {
      const targetType = String(target.targetType || target.target_type || '').toLowerCase()
      const targetKey = String(target.targetKey || target.target_key || '').trim()
      if (!targetType || !targetKey) return
      if (targetType === 'object') {
        const className = target.className || target.class_name || targetKey
        if (className && !classNames.includes(className)) classNames.push(className)
        if (!structureFocusTarget) structureFocusTarget = { targetType, className }
      } else if (targetType === 'attribute' && targetKey.includes('.')) {
        const parts = targetKey.split('.')
        const className = target.className || target.class_name || parts[0]
        const attributeName = target.attributeName || target.attribute_name || parts.slice(1).join('.')
        if (className && !classNames.includes(className)) classNames.push(className)
        if (!structureFocusTarget) structureFocusTarget = { targetType, className, attributeName }
      } else if ((targetType === 'relation' || targetType === 'relationship') && !relationKey) {
        relationKey = target.relationKey || target.relation_key || targetKey
      }
      if (!sourceFocus) sourceFocus = parseQuestionSourceFocus(target)
    })
    return { classNames, relationKey, sourceFocus, structureFocusTarget }
  }

  function syncKnowledgeGraphFromTreeSelection(node = {}, nextFocus = null) {
    if (activeRailTab.value !== 'knowledge') return
    const nodeType = node.nodeType || resolveNodeType(node)
    selectedWorkbenchResource.value = null
    activeWorkbenchGraphView.value = 'knowledge'
    lastKnownWorkbenchGraphView.value = 'knowledge'
    selectedKnowledgeReferenceClassNames.value = []
    selectedOntologyRelationKey.value = ''
    selectedOntologyRelationGroupKey.value = ''
    if (nodeType !== 'knowledge-asset') return
    if (node.key) selectedTreeKey.value = node.key
    if (selectedTreeNode) selectedTreeNode.value = node
    if (node.key) {
      selectedWorkbenchResource.value = { type: 'knowledge-asset', key: node.key }
    }
    const questionFocus = deriveQuestionReferenceFocus(node)
    if (node.questionOntologyReferences?.referenceCount) {
      selectedKnowledgeReferenceClassNames.value = questionFocus.classNames
      selectedOntologyRelationKey.value = questionFocus.relationKey
      if (attributeSourceFocus && questionFocus.sourceFocus) attributeSourceFocus.value = questionFocus.sourceFocus
      if (questionFocus.structureFocusTarget?.targetType === 'attribute') {
        const ontologyTreeNode = findOntologyAttributeTreeNode?.(
          questionFocus.structureFocusTarget.className,
          questionFocus.structureFocusTarget.attributeName,
        )
        if (ontologyTreeNode) applyStructureFocus(buildStructureFocusFromTreeNode(ontologyTreeNode))
      }
      return
    }
    selectedKnowledgeReferenceClassNames.value = node.ontologyReferences?.classNames || []
    selectedOntologyRelationKey.value = node.ontologyReferences?.relationKey || ''
  }

  function resolveKnowledgeAssetTreeNode(assetType = '', assetId = '', assetTitle = '') {
    const normalizedAssetType = String(assetType || '').toLowerCase()
    const normalizedAssetId = String(assetId || '').trim()
    const normalizedAssetTitle = String(assetTitle || '').trim()
    if (!normalizedAssetType && !normalizedAssetId && !normalizedAssetTitle) return null
    const nodes = treeIndex?.value ? Array.from(treeIndex.value.values()) : []
    return nodes.find(node => {
      if ((node.nodeType || resolveNodeType(node)) !== 'knowledge-asset') return false
      const nodeAssetType = String(node.knowledgeAssetType || node.assetType || node.payload?.assetType || node.payload?.asset_type || '').toLowerCase()
      const nodeAssetId = String(node.payload?.id || node.payload?.asset_id || node.assetId || node.key || '').trim()
      const nodeTitle = String(node.title || node.payload?.name || node.payload?.displayName || node.payload?.display_name || '').trim()
      if (normalizedAssetType && nodeAssetType !== normalizedAssetType) return false
      if (normalizedAssetId && nodeAssetId === normalizedAssetId) return true
      if (normalizedAssetTitle && nodeTitle === normalizedAssetTitle) return true
      return !normalizedAssetId && !normalizedAssetTitle
    }) || null
  }

  // 用户 2026-09-30（拍板"全删"）：`syncQuestionWorkbenchFromTreeSelection` 已随
  // 「业务问题 / 问题验证」老页面一起删除（业务问题改在「知识资产 → 业务问题」维护）。

  function setWorkbenchResource(resource) {
    let nextResource = resource || null
    if (resource?.type === 'business-question' && resource.key) {
      const matchedTreeNode = treeIndex.value.get(resource.key)
      selectedTreeKey.value = matchedTreeNode ? matchedTreeNode.key : resource.key
      selectedTreeNode.value = matchedTreeNode || selectedTreeNode.value
      nextResource = matchedTreeNode || resource
    } else if (resource?.type === 'knowledge-asset') {
      const matchedTreeNode = resolveKnowledgeAssetTreeNode(
        resource.knowledgeAssetType || resource.assetType || resource.payload?.assetType || resource.payload?.asset_type,
        resource.payload?.id || resource.payload?.asset_id || resource.id || resource.assetId,
        resource.title || resource.payload?.name || resource.payload?.displayName || resource.payload?.display_name,
      )
      if (matchedTreeNode) {
        selectedTreeKey.value = matchedTreeNode.key
        selectedTreeNode.value = matchedTreeNode
        nextResource = matchedTreeNode
      } else {
        selectedTreeKey.value = resource.key || ''
        selectedTreeNode.value = null
      }
    } else if (resource?.type === 'knowledge-group' && resource.key) {
      const matchedTreeNode = treeIndex.value.get(resource.key)
      selectedTreeKey.value = matchedTreeNode ? matchedTreeNode.key : resource.key
      selectedTreeNode.value = matchedTreeNode || selectedTreeNode.value
      nextResource = matchedTreeNode || resource
    } else {
      selectedTreeKey.value = ''
      selectedTreeNode.value = null
    }
    selectedWorkbenchResource.value = nextResource
    // 知识资产分类详情没有实际内容：点击知识资产分类（导图/树）只同步选中，不再弹出右侧详情浮框
    if (resource?.type === 'knowledge-group') {
      resourcePanelOpen.value = false
      return
    }
    if (resource?.defaultDrawerTab) {
      inspectorTab.value = inspectorTabKeys.includes(resource.defaultDrawerTab)
        ? resource.defaultDrawerTab
        : 'detail'
    }
    openRightContextPanel(inspectorTab.value)
  }

  function handleSourceStructureResource(resource = {}) {
    const payload = resource.payload || {}
    const datasourceId = resource.datasourceId || payload.datasourceId || payload.datasource_id || ''
    const tableName = resource.tableName || payload.tableName || payload.table_name || ''
    const fieldName = resource.fieldName || payload.fieldName || payload.field_name || ''
    const matchedNode = resource.type === 'source-field'
      ? findSourceFieldTreeNode?.(tableName, fieldName, datasourceId)
      : findSourceTableTreeNode?.(tableName, datasourceId)
    if (matchedNode) {
      activeRailTab.value = 'data'
      selectTreeNode(matchedNode)
      // 表节点连自己一起展开（字段清单直接出现在树里）；字段节点没有子级，不用展开
      revealSourceTreeNode(matchedNode, { expandSelf: resource.type === 'source-table' })
      // 用户 2026-11-25：画布点表 = 在左树定位并展开字段清单，不要右侧浮框
      // （selectTreeNode 末尾会 openRightContextPanel，这里要立刻收回）
      resourcePanelOpen.value = false
      return true
    }
    setWorkbenchResource(resource)
    return true
  }

  function revealSourceTreeNode(matchedNode = {}, { expandSelf = false } = {}) {
    if (!matchedNode?.key) return
    const path = findNodePathInTree?.(treeIndexToDataTree('data'), node => node.key === matchedNode.key)
    if (path?.length) expandTreeNodePath?.('data', path)
    // 画布点表要连**表自己**一起展开（expandTreeNodePath 只展开祖先），否则停在表行、字段不出现
    if (expandSelf) {
      expandedKeysByTab.value = {
        ...expandedKeysByTab.value,
        data: Array.from(new Set([...(expandedKeysByTab.value.data || []), matchedNode.key])),
      }
    }
    nextTick(() => scrollTreeNodeIntoView(matchedNode.key))
  }

  function treeIndexToDataTree(tabKey = 'data') {
    const nodes = Array.from(treeIndex?.value?.values?.() || [])
    return nodes.filter(node => {
      const nodeType = node.nodeType || resolveNodeType(node)
      if (tabKey !== 'data') return false
      return nodeType === 'datasource'
    })
  }

  function handleGraphDetail(resource) {
    if (!resource) {
      selectedWorkbenchResource.value = null
      resourcePanelOpen.value = false
      clearAttributeSourceFocus()
      return
    }
    if (resource?.type === 'source-table' || resource?.type === 'source-field') {
      handleSourceStructureResource(resource)
      return
    }
    if (resource?.type === 'ontology-object-identity-rule') {
      openObjectIdentityRuleEditor?.(resource)
      return
    }
    const resourceType = resource?.type
      || resource?.nodeType
      || (resource?.class_name || resource?.className ? 'ontology-object' : '')
    if (resourceType === 'ontology-attribute') {
      handleGraphAttributeDetail(resource)
      return
    }
    if (resourceType !== 'ontology-attribute') clearAttributeSourceFocus()
    if (resource?.type === 'ontology-object' || resourceType === 'ontology-object') {
      const payload = resource.payload || resource
      const className = resource.className || resource.class_name || payload.className || payload.class_name || payload.name || ''
      const ontologyTreeNode = findOntologyObjectTreeNode(className)
      activeRailTab.value = 'objects'
      activeWorkbenchGraphView.value = 'relation'
      lastKnownWorkbenchGraphView.value = 'relation'
      if (ontologyTreeNode) {
        selectedTreeKey.value = ontologyTreeNode.key
        selectedTreeNode.value = ontologyTreeNode
        const nextFocus = buildStructureFocusFromTreeNode(ontologyTreeNode)
        pendingStructureFocus.value = nextFocus
        applyStructureFocus(nextFocus)
        nextTick(() => scrollTreeNodeIntoView(ontologyTreeNode.key))
      }
      selectedWorkbenchResource.value = resource.type
        ? resource
        : {
            type: 'ontology-object',
            key: className,
            title: payload.class_alias || payload.alias || className || t('本体对象'),
            kind: '本体对象',
            summary: t('{0} 个属性', [payload.attributes?.length || 0]),
            defaultDrawerTab: 'detail',
            className,
            payload,
          }
      inspectorTab.value = 'detail'
      openRightContextPanel('detail')
      return
    }
    if (resource?.type === 'ontology-relation' || resourceType === 'ontology-relation') {
      activeRailTab.value = 'objects'
      activeWorkbenchGraphView.value = 'relation'
      lastKnownWorkbenchGraphView.value = 'relation'
      selectedOntologyRelationGroupKey.value = ''
      selectedOntologyRelationKey.value = String(
        resource.relationKey || resource.key || buildRelationKey(resource.payload || resource),
      )
      selectedWorkbenchResource.value = resource
      inspectorTab.value = 'detail'
      openRightContextPanel('detail')
      return
    }
    // 业务流程画布上的节点/流转详情：保持左侧树选中不变，直接打开右侧详情浮框
    if (resourceType === 'knowledge-flow-node' || resourceType === 'knowledge-flow-edge') {
      selectedWorkbenchResource.value = resource
      inspectorTab.value = 'detail'
      openRightContextPanel('detail')
      return
    }
    setWorkbenchResource(resource)
    if (resourceType === 'analytics-semantic-asset' && resource.key) {
      activeRailTab.value = 'analyticsSemantics'
      activeWorkbenchGraphView.value = 'analytics-semantics'
      lastKnownWorkbenchGraphView.value = 'analytics-semantics'
      const matchedTreeNode = treeIndex.value.get(resource.key)
      selectedTreeKey.value = matchedTreeNode ? matchedTreeNode.key : resource.key
      selectedTreeNode.value = matchedTreeNode || resource
      openRightContextPanel('detail')
      return
    }
    if (resourceType === 'knowledge-asset' && resource.key) {
      const matchedTreeNode = resolveKnowledgeAssetTreeNode(
        resource.knowledgeAssetType || resource.assetType || resource.payload?.assetType,
        resource.payload?.id || resource.id || resource.assetId,
        resource.title || resource.payload?.name || resource.payload?.displayName,
      )
      selectedTreeKey.value = matchedTreeNode ? matchedTreeNode.key : resource.key
      selectedTreeNode.value = matchedTreeNode || selectedTreeNode.value
    }
  }

  function handleGraphAttributeDetail(resource) {
    if (!resource) {
      selectedWorkbenchResource.value = null
      return
    }
    const payload = resource.payload || {}
    const className = resource.className || payload.className || payload.class_name || ''
    const attributeName = resource.attributeName || payload.attributeName || payload.attribute_name || payload.name || ''
    if (!className || !attributeName) return
    const ontologyTreeNode = findOntologyAttributeTreeNode(className, attributeName)
    activeRailTab.value = 'objects'
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    if (ontologyTreeNode) {
      selectedTreeKey.value = ontologyTreeNode.key
      selectedTreeNode.value = ontologyTreeNode
      const nextFocus = buildStructureFocusFromTreeNode(ontologyTreeNode)
      pendingStructureFocus.value = nextFocus
      applyStructureFocus(nextFocus)
      nextTick(() => scrollTreeNodeIntoView(ontologyTreeNode.key))
    }
    // 映射规则画布已删除（用户 2026-11-25）：点属性只打开属性详情浮框。
    selectedWorkbenchResource.value = resource
    inspectorTab.value = 'detail'
    resourcePanelOpen.value = true
    clearAttributeSourceFocus()
  }

  function handleGraphEditor(payload) {
    editingWorkbenchTarget.value = payload
    editDrawerOpen.value = true
  }

  function revealPendingStructureFocus() {
    if (!pendingStructureFocus.value) return
    applyStructureFocus(pendingStructureFocus.value)
    activeRailTab.value = 'objects'
    // 用户 2026-09-30：「对象视图」已下线 —— 这类"聚焦某个对象"的跳转统一落到**关系图谱**（当前的默认视图）。
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
  }

  function handleWorkbenchGraphViewChange(view) {
    const normalizedView = view
    const railTabByGraphView = {
      source: 'data',
      knowledge: 'knowledge',
      relation: 'objects',
      structure: 'objects',
      // 用户 2026-09-30（拍板"全删"）：`questions: 'questions'` 已移除（业务问题老页面下线）。
    }
    const nextRailTab = railTabByGraphView[normalizedView]
    const railTabChanged = Boolean(nextRailTab && activeRailTab.value !== nextRailTab)
    if (railTabChanged) resourcePanelOpen.value = false
    if (nextRailTab) activeRailTab.value = nextRailTab
    if (normalizedView !== 'knowledge' && showTransientKnowledgeGraphTab) {
      showTransientKnowledgeGraphTab.value = false
    }
    activeWorkbenchGraphView.value = normalizedView
    lastKnownWorkbenchGraphView.value = normalizedView
    clearAttributeSourceFocus()
  }

  function handleGraphStructureFocus(node = {}) {
    const className = node.class_name || node.className || node.name || node.id || ''
    const ontologyTreeNode = findOntologyObjectTreeNode(className)
    const nextFocus = ontologyTreeNode
      ? buildStructureFocusFromTreeNode(ontologyTreeNode)
      : {
          side: 'ontology',
          level: 'object',
          domainKey: node.domain || node.domain_key || node.domain_id || '',
          className,
        }
    pendingStructureFocus.value = nextFocus
    activeRailTab.value = 'objects'
    // 用户 2026-09-30：「对象视图」已下线 —— 这类"聚焦某个对象"的跳转统一落到**关系图谱**（当前的默认视图）。
    activeWorkbenchGraphView.value = 'relation'
    lastKnownWorkbenchGraphView.value = 'relation'
    applyStructureFocus(nextFocus)
    if (ontologyTreeNode) {
      selectedTreeKey.value = ontologyTreeNode.key
      selectedTreeNode.value = ontologyTreeNode
    }
  }

  return {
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
  }
}
