import {
  buildRelationKey,
  buildSourceFieldKey,
  uniqueNonEmptyStrings,
} from './workbenchUtils.js'
import {
  buildMappingTargetIdentity,
  mappingTypeDisplayLabel,
  normalizeMappingTargetAttributeName,
  ontologyClassMatches,
  ontologyMappingTargetMatches,
} from './workbenchMappingUtils.js'
import { t } from '@/i18n'


function readValue(value) {
  return value && typeof value === 'object' && 'value' in value ? value.value : value
}

export function createWorkbenchTreeNavigation(context = {}) {
  const {
    activeRailTab,
    expandedKeysByTab,
    selectedTreeKey,
    selectedTreeNode,
    treeGroups,
    normalizeMappingDefinitions = definitions => definitions,
    fieldMappingDefinitions,
    hydrateObjectAttributes,
    nextTick = callback => callback?.(),
  } = context

  function currentTreeGroups() {
    return readValue(treeGroups) || treeGroups || {}
  }

  function currentMappingDefinitions() {
    return normalizeMappingDefinitions(readValue(fieldMappingDefinitions) || [])
  }

  function flattenTree(nodes, index) {
    (nodes || []).forEach(node => {
      index.set(node.key, node)
      if (node.children?.length) flattenTree(node.children, index)
    })
  }

  function findNodeInTree(nodes, key) {
    for (const node of nodes || []) {
      if (node.key === key) return node
      if (node.children?.length) {
        const found = findNodeInTree(node.children, key)
        if (found) return found
      }
    }
    return null
  }

  function findNodePathInTree(nodes = [], matcher, path = []) {
    for (const node of nodes || []) {
      const nextPath = [...path, node]
      if (matcher(node)) return nextPath
      if (node.children?.length) {
        const found = findNodePathInTree(node.children, matcher, nextPath)
        if (found) return found
      }
    }
    return null
  }

  function expandTreeNodePath(tabKey, path = []) {
    if (!tabKey || !path?.length) return
    const expandableKeys = path
      .slice(0, -1)
      .map(node => node.key)
      .filter(Boolean)
    expandedKeysByTab.value = {
      ...expandedKeysByTab.value,
      [tabKey]: uniqueNonEmptyStrings([...(expandedKeysByTab.value[tabKey] || []), ...expandableKeys]),
    }
  }

  function escapeTreeNodeKey(nodeKey = '') {
    const rawKey = String(nodeKey || '')
    if (window.CSS?.escape) return window.CSS.escape(rawKey)
    return rawKey.replace(/["\\]/g, '\\$&')
  }

  function scrollTreeNodeIntoView(nodeKey = '') {
    if (!nodeKey) return
    const safeKey = escapeTreeNodeKey(nodeKey)
    const target = document.querySelector(`[data-node-key="${safeKey}"]`)
    target?.scrollIntoView({
      block: 'center',
      behavior: 'smooth',
    })
  }

  function findOntologyAttributeTreeNode(className = '', attributeName = '') {
    const normalizedTarget = buildMappingTargetIdentity(className, attributeName)
    const normalizedAttribute = normalizedTarget.attributeName.toLowerCase()
    // 发布检查可以跳到尚未展开的对象；懒加载是展示策略，不能成为编辑入口的门禁。
    const objectPath = findNodePathInTree(currentTreeGroups().objects, node => (
      node.nodeType === 'ontology-object' && ontologyClassMatches(node, className)
    ))
    const object = objectPath?.[objectPath.length - 1]
    if (object?.attributesLazy) hydrateObjectAttributes?.(object)
    const path = findNodePathInTree(currentTreeGroups().objects, node => (
      node.nodeType === 'ontology-attribute'
      && ontologyClassMatches(node, className)
      && [node.attributeName, node.payload?.attr_key, node.payload?.attribute_key, node.payload?.name, node.payload?.name_en]
        .filter(Boolean).some(value => normalizeMappingTargetAttributeName(className, value).toLowerCase() === normalizedAttribute)
    ))
    if (path) expandTreeNodePath('objects', path)
    return path?.[path.length - 1] || null
  }

  function findOntologyObjectTreeNode(className = '') {
    if (!String(className || '').trim()) return null
    const path = findNodePathInTree(currentTreeGroups().objects, node => (
      node.nodeType === 'ontology-object'
      && ontologyClassMatches(node, className)
    ))
    if (path) expandTreeNodePath('objects', path)
    return path?.[path.length - 1] || null
  }

  function normalizeAttributeSourceFieldReference(item = {}, mapping = {}, payload = {}) {
    const tableName = item.tableName || item.table_name || item.source_table || mapping.sourceTable || payload.source_table || payload.table_name || ''
    const fieldName = item.fieldName || item.field_name || item.source_field || item.column_name || item.name || mapping.sourceField || ''
    const mappingType = mapping.mappingType || mapping.mapping_type || mapping.rawDefinition?.semantic_mapping?.mapping_type || payload.mappingType || payload.mapping_type || 'direct'
    return {
      tableName,
      fieldName,
      datasourceName: item.datasourceName || item.datasource_name || item.source_name || mapping.datasourceName || mapping.sourceName || payload.datasourceName || payload.datasource_name || '',
      fieldComment: item.fieldComment || item.field_comment || item.comment || item.alias || '',
      mappingId: mapping.mappingId || mapping.mappingKey || mapping.id || payload.mappingId || payload.mapping_id || '',
      rawDefinitionId: mapping.rawDefinitionId || mapping.rawDefinition?.id || payload.rawDefinitionId || '',
      mappingKey: mapping.mappingKey || mapping.rawDefinition?.mapping_key || '',
      mappingType,
      mappingLabel: mappingTypeDisplayLabel(mappingType, t('字段映射')),
      mappingRule: mapping.mappingRule || mapping.executionRule || mapping.rule || mapping.rawDefinition?.rule || payload.mappingRule || payload.rule || '',
    }
  }

  function collectAttributeSourceFieldReferences(className = '', attributeName = '', payload = {}) {
    const normalizedTarget = buildMappingTargetIdentity(className, attributeName)
    const normalizedAttribute = normalizedTarget.attributeName.toLowerCase()
    const mappings = currentMappingDefinitions().filter(mapping => {
      const target = mapping.target && typeof mapping.target === 'object' ? mapping.target : {}
      const targetClass = mapping.targetClass
        || mapping.className
        || target.entity_key
        || target.entityKey
        || target.class_name
        || target.className
        || ''
      const targetAttribute = mapping.targetAttribute
        || mapping.attributeName
        || target.attribute_name
        || target.attributeName
        || ''
      return ontologyMappingTargetMatches(
        targetClass,
        targetAttribute,
        normalizedTarget.className,
        normalizedAttribute,
      ) || (
        ontologyClassMatches(targetClass, normalizedTarget.className)
        && normalizeMappingTargetAttributeName(mapping.targetClass, mapping.targetAttribute).toLowerCase() === normalizedAttribute
      )
    })
    const fromMappings = mappings.flatMap(mapping => (
      mapping.sourceFields?.length
        ? mapping.sourceFields.map(item => normalizeAttributeSourceFieldReference(item, mapping, payload))
        : [normalizeAttributeSourceFieldReference({ tableName: mapping.sourceTable, fieldName: mapping.sourceField }, mapping, payload)]
    ))
    const fromPayload = []
    if (payload.source_table && payload.source_field) {
      fromPayload.push(normalizeAttributeSourceFieldReference({ tableName: payload.source_table, fieldName: payload.source_field }, {}, payload))
    }
    if (payload.table_name && payload.field_name) {
      fromPayload.push(normalizeAttributeSourceFieldReference({ tableName: payload.table_name, fieldName: payload.field_name }, {}, payload))
    }
    for (const item of payload.sourceFields || payload.source_fields || payload.source_columns || []) {
      if (typeof item === 'string') fromPayload.push(normalizeAttributeSourceFieldReference({ tableName: payload.source_table || payload.table_name, fieldName: item }, {}, payload))
      else fromPayload.push(normalizeAttributeSourceFieldReference(item, {}, payload))
    }
    const seen = new Set()
    return [...fromMappings, ...fromPayload].filter(item => {
      if (!item?.tableName || !item?.fieldName) return false
      const key = `${String(item.tableName).toLowerCase()}::${String(item.fieldName).toLowerCase()}::${item.mappingId || item.mappingType}`
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
  }

  function collectAttributeSourceFieldCandidates(className = '', attributeName = '', payload = {}) {
    return collectAttributeSourceFieldReferences(className, attributeName, payload)
  }

  function findSourceFieldTreeNodeForAttribute(className = '', attributeName = '', payload = {}) {
    const path = findSourceFieldTreePathForAttribute(className, attributeName, payload)
    return path?.[path.length - 1] || null
  }

  function findSourceTableTreePath(tableName = '', datasourceId = '') {
    const normalizedTable = String(tableName || '').toLowerCase()
    const normalizedDatasourceId = String(datasourceId || '')
    if (!normalizedTable) return null
    return findNodePathInTree(currentTreeGroups().data, node => {
      if (node.nodeType !== 'table') return false
      const tableMatches = String(node.tableName || node.title || '').toLowerCase() === normalizedTable
      const datasourceMatches = !normalizedDatasourceId || String(node.datasourceId || '') === normalizedDatasourceId
      return tableMatches && datasourceMatches
    })
  }

  function findSourceTableTreeNode(tableName = '', datasourceId = '') {
    const path = findSourceTableTreePath(tableName, datasourceId)
    return path?.[path.length - 1] || null
  }

  function findSourceFieldTreePath(tableName = '', fieldName = '', datasourceId = '') {
    const normalizedTable = String(tableName || '').toLowerCase()
    const normalizedField = String(fieldName || '').toLowerCase()
    const normalizedDatasourceId = String(datasourceId || '')
    if (!normalizedTable || !normalizedField) return null
    return findNodePathInTree(currentTreeGroups().data, node => {
      if (node.nodeType !== 'field') return false
      const tableMatches = String(node.tableName || '').toLowerCase() === normalizedTable
      const fieldMatches = String(node.fieldName || node.title || '').toLowerCase() === normalizedField
      const datasourceMatches = !normalizedDatasourceId || String(node.datasourceId || '') === normalizedDatasourceId
      return tableMatches && fieldMatches && datasourceMatches
    })
  }

  function findSourceFieldTreeNode(tableName = '', fieldName = '', datasourceId = '') {
    const path = findSourceFieldTreePath(tableName, fieldName, datasourceId)
    return path?.[path.length - 1] || null
  }

  function findSourceFieldTreePathForAttribute(className = '', attributeName = '', payload = {}) {
    const candidates = collectAttributeSourceFieldCandidates(className, attributeName, payload)
      .map(item => ({
        tableName: String(item.tableName || '').toLowerCase(),
        fieldName: String(item.fieldName || '').toLowerCase(),
      }))
    if (!candidates.length) return null
    const path = findNodePathInTree(currentTreeGroups().data, node => {
      if (node.nodeType !== 'field') return false
      const tableName = String(node.tableName || '').toLowerCase()
      const fieldName = String(node.title || node.fieldName || '').toLowerCase()
      return candidates.some(item => item.tableName === tableName && item.fieldName === fieldName)
    })
    if (path) return path
    const tableOnlyPath = findNodePathInTree(currentTreeGroups().data, node => {
      if (node.nodeType !== 'table') return false
      const tableName = String(node.tableName || node.title || '').toLowerCase()
      return candidates.some(item => item.tableName === tableName)
    })
    return tableOnlyPath || null
  }

  function findSourceFieldTreePathsForAttribute(className = '', attributeName = '', payload = {}) {
    const references = collectAttributeSourceFieldReferences(className, attributeName, payload)
    if (!references.length) return []
    return references.map(reference => {
      const normalizedTable = String(reference.tableName || '').toLowerCase()
      const normalizedField = String(reference.fieldName || '').toLowerCase()
      const fieldPath = findNodePathInTree(currentTreeGroups().data, node => {
        if (node.nodeType !== 'field') return false
        const tableName = String(node.tableName || '').toLowerCase()
        const fieldName = String(node.title || node.fieldName || '').toLowerCase()
        return tableName === normalizedTable && fieldName === normalizedField
      })
      const tablePath = fieldPath || findNodePathInTree(currentTreeGroups().data, node => {
        if (node.nodeType !== 'table') return false
        const tableName = String(node.tableName || node.title || '').toLowerCase()
        return tableName === normalizedTable
      })
      return tablePath
        ? { reference, path: tablePath, node: tablePath[tablePath.length - 1] }
        : null
    }).filter(Boolean)
  }

  function revealSourceTreeNodesForAttribute(className = '', attributeName = '', payload = {}, activeIndex = 0) {
    const sourceFieldPaths = findSourceFieldTreePathsForAttribute(className, attributeName, payload)
    if (!sourceFieldPaths.length) return { fields: [], activeIndex: 0, activeNode: null }
    const normalizedIndex = Math.max(0, Math.min(activeIndex, sourceFieldPaths.length - 1))
    const activeEntry = sourceFieldPaths[normalizedIndex]
    const sourceFieldNode = activeEntry?.node || null
    activeRailTab.value = 'data'
    sourceFieldPaths.forEach(entry => expandTreeNodePath('data', entry.path))
    if (sourceFieldNode) {
      selectedTreeKey.value = sourceFieldNode.key
      selectedTreeNode.value = sourceFieldNode
      nextTick(() => scrollTreeNodeIntoView(sourceFieldNode.key))
    }
    const fields = sourceFieldPaths.map((entry, index) => ({
      ...entry.reference,
      key: entry.node?.key || '',
      node: entry.node,
      tableName: entry.node?.tableName || entry.reference.tableName,
      fieldName: entry.node?.fieldName || entry.node?.title || entry.reference.fieldName,
      datasourceName: entry.node?.datasourceName || entry.reference.datasourceName,
      active: index === normalizedIndex,
    }))
    return { fields, activeIndex: normalizedIndex, activeNode: sourceFieldNode }
  }

  function revealSourceTreeNodeForAttribute(className = '', attributeName = '', payload = {}) {
    const sourceFieldPath = findSourceFieldTreePathForAttribute(className, attributeName, payload)
    const sourceFieldNode = sourceFieldPath?.[sourceFieldPath.length - 1] || null
    if (!sourceFieldNode) return null
    activeRailTab.value = 'data'
    expandTreeNodePath('data', sourceFieldPath)
    selectedTreeKey.value = sourceFieldNode.key
    selectedTreeNode.value = sourceFieldNode
    nextTick(() => scrollTreeNodeIntoView(sourceFieldNode.key))
    return sourceFieldNode
  }

  function buildStructureFocusFromTreeNode(node = {}) {
    const nodeType = node.nodeType || node.type || ''
    if (nodeType === 'datasource') {
      return {
        side: 'source',
        level: 'datasource',
        datasourceName: node.datasourceName || node.title || '',
        tableNames: (node.children || [])
          .map(child => child.tableName || child.title)
          .filter(Boolean),
      }
    }
    if (nodeType === 'table') {
      return {
        side: 'source',
        level: 'table',
        datasourceName: node.datasourceName || '',
        tableName: node.tableName || node.title || '',
      }
    }
    if (nodeType === 'field') {
      return {
        side: 'source',
        level: 'field',
        datasourceName: node.datasourceName || '',
        tableName: node.tableName || '',
        fieldName: node.title || '',
        sourceFieldKey: buildSourceFieldKey(node.tableName, node.title, node.datasourceId),
      }
    }
    if (nodeType === 'knowledge-asset') {
      return {
        side: 'ontology',
        level: 'knowledge',
        classNames: node.ontologyReferences?.classNames || [],
        relationKey: node.ontologyReferences?.relationKey || '',
      }
    }
    if (nodeType === 'ontology-domain') {
      return {
        side: 'ontology',
        level: 'domain',
        domainKey: node.domainKey || '',
      }
    }
    if (nodeType === 'ontology-object') {
      return {
        side: 'ontology',
        level: 'object',
        domainKey: node.domainKey || '',
        className: node.className || node.payload?.class_name || node.title || '',
      }
    }
    if (nodeType === 'ontology-attribute') {
      return {
        side: 'ontology',
        level: 'attribute',
        domainKey: node.domainKey || '',
        className: node.className || '',
        attributeName: node.attributeName || node.payload?.name || node.title || '',
      }
    }
    if (nodeType === 'ontology-relation-group') {
      const relations = Array.isArray(node.payload?.relations) ? node.payload.relations : []
      return {
        side: 'ontology',
        level: 'relation-group',
        relationGroupKey: node.relationGroupKey || '',
        classNames: uniqueNonEmptyStrings(relations.flatMap(rel => [rel.from_class, rel.to_class])),
      }
    }
    if (nodeType === 'ontology-relation') {
      const rel = node.payload || {}
      return {
        side: 'ontology',
        level: 'relation',
        relationKey: node.relationKey || buildRelationKey(rel),
        fromClass: rel.from_class || rel.source_class || rel.source || '',
        toClass: rel.to_class || rel.target_class || rel.target || '',
      }
    }
    return null
  }

  return {
    flattenTree,
    findNodeInTree,
    findNodePathInTree,
    expandTreeNodePath,
    escapeTreeNodeKey,
    scrollTreeNodeIntoView,
    findOntologyAttributeTreeNode,
    findOntologyObjectTreeNode,
    collectAttributeSourceFieldReferences,
    collectAttributeSourceFieldCandidates,
    findSourceFieldTreeNodeForAttribute,
    findSourceFieldTreePathForAttribute,
    findSourceFieldTreePathsForAttribute,
    findSourceTableTreeNode,
    findSourceTableTreePath,
    findSourceFieldTreeNode,
    findSourceFieldTreePath,
    revealSourceTreeNodesForAttribute,
    revealSourceTreeNodeForAttribute,
    buildStructureFocusFromTreeNode,
  }
}
