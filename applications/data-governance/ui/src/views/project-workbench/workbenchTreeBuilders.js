import {
  buildRelationGroupKey,
  buildRelationKey,
  resolveOntologyDomainColor,
} from './workbenchUtils.js'
import {
  buildOntologyMappingTargetKeys,
  buildMappingTargetIdentity,
  normalizeMappingTargetAttributeName,
  mappingTypeFilterLabel,
  resolveMappingTypeFilterKey,
  resolveMappingPresentation,
  resolveOntologyAttributeKey,
  resolveOntologyClassKey,
} from './workbenchMappingUtils.js'
import { isPlatformSyntheticAttribute } from '@/utils/platformSyntheticAttributes.js'
import { t } from '@/i18n'


export function buildOntologyObjectTree(ontologyModelJson = {}, ontologyClasses = [], mappingDefinitions = [], { lazyAttributes = false } = {}) {
  const domains = ontologyModelJson.domains || []
  const definitionsByTarget = buildMappingDefinitionIndex(mappingDefinitions)
  const domainId = domain => String(
    domain?.id
    || domain?.domain_key
    || domain?.domainKey
    || domain?.domain_id
    || domain?.domainId
    || '',
  )
  const classDomainId = cls => String(
    cls?.domain
    || cls?.domain_key
    || cls?.domainKey
    || cls?.domain_id
    || cls?.domainId
    || 'ungrouped',
  )
  const createObjectNode = (cls, domainKey, domainColor) => {
    const className = cls.class_name || cls.name || ''
    const classKey = resolveOntologyClassKey(cls) || className
    // 用户 2026-09-29 懒加载：属性数量大时**不在这里构建属性节点**（成百上千属性会把建树拖慢），
    // 只在对象节点上记下数量与 attributesLazy 标记，等该对象被展开时再按需构建并回填（见 buildOntologyAttributeNodes）。
    const attributeCount = (cls.attributes || []).length
    const eager = lazyAttributes ? null : buildOntologyAttributeNodes(cls, mappingDefinitions, { domainKey, domainColor })
    const attributes = eager ? eager.nodes : []
    const ruleStats = eager
      ? eager.ruleStats
      : { configured: 0, direct: 0, complex: 0, mapped: Number(cls.mapped_attribute_count || 0), incomplete: 0, ignored: 0, unconfigured: 0, total: attributeCount }
    const attributeSummary = t('{0} 个属性{1}', [attributeCount, cls.primary_key || cls.identity_rule ? t('，含 ID 规则') : ''])
    return {
      key: `object-${classKey}`,
      title: cls.class_alias || cls.alias || className,
      kind: t('本体对象'),
      summary: lazyAttributes ? attributeSummary : `${attributeSummary} · ${buildRuleObjectSummary(ruleStats)}`,
      attributeCount,
      attributesLazy: lazyAttributes,
      nodeType: 'ontology-object',
      domainKey,
      domainColor,
      className,
      classKey,
      defaultDrawerTab: 'detail',
      ruleStats,
      payload: {
        ...cls,
        entity_key: cls.entity_key || cls.entityKey || classKey,
        mapped_attribute_count: ruleStats.mapped,
        rule_total_count: ruleStats.total,
        rule_stats: ruleStats,
      },
      children: attributes,
      // 用户 2026-09-30：懒加载时 attributes 是空数组，ant-tree 会把它当成**叶子**（不显示展开箭头、也无法展开）
      // → 用户看到的就是"对象的属性在树上看不到了"。显式声明 isLeaf: false，保证即使还没构建属性也仍可展开，
      // 展开后再由 hydrateLazyOntologyAttributes() 按需回填属性节点。
      isLeaf: false,
    }
  }
  const domainNodeMap = new Map()

  for (const domain of domains) {
    const key = domainId(domain)
    if (!key || domainNodeMap.has(key)) continue
    const color = resolveOntologyDomainColor(key, domains)
    domainNodeMap.set(key, {
      key: `domain-${key}`,
      title: domain.name || domain.name_zh || domain.domain_name || key,
      kind: '业务域',
      summary: t('0 个对象'),
      nodeType: 'ontology-domain',
      domainKey: key,
      domainColor: color,
      defaultDrawerTab: 'detail',
      payload: {
        ...domain,
        domain_key: key,
        color,
        object_count: 0,
        objects: [],
      },
      children: [],
    })
  }

  for (const cls of ontologyClasses || []) {
    const key = classDomainId(cls)
    if (!domainNodeMap.has(key)) {
      const synthetic = key === 'ungrouped'
      const color = synthetic ? '#94a3b8' : resolveOntologyDomainColor(key, domains)
      domainNodeMap.set(key, {
        key: `domain-${key}`,
        title: synthetic ? t('未分域对象') : key,
        kind: synthetic ? '未分域' : '业务域',
        summary: t('0 个对象'),
        nodeType: 'ontology-domain',
        domainKey: key,
        domainColor: color,
        defaultDrawerTab: 'detail',
        payload: {
          id: key,
          domain_key: key,
          color,
          synthetic_domain: true,
          object_count: 0,
          objects: [],
        },
        children: [],
      })
    }
    const node = domainNodeMap.get(key)
    node.payload.objects.push(cls)
    node.payload.object_count += 1
    node.summary = t('{0} 个对象', [node.payload.object_count])
    node.children.push(createObjectNode(cls, key, node.domainColor))
  }

  const roots = []
  for (const [key, node] of domainNodeMap) {
    const domain = domains.find(item => domainId(item) === key)
    const parentKey = String(domain?.parent_domain_id || domain?.parentDomainId || domain?.parent_domain_key || '')
    const parent = parentKey && parentKey !== key ? domainNodeMap.get(parentKey) : null
    if (parent) parent.children.unshift(node)
    else roots.push(node)
  }

  const sortNodes = nodes => {
    nodes.sort((left, right) => {
      const leftDomain = left.nodeType === 'ontology-domain'
      const rightDomain = right.nodeType === 'ontology-domain'
      if (leftDomain !== rightDomain) return leftDomain ? -1 : 1
      return String(left.title || '').localeCompare(String(right.title || ''), 'zh-Hans-CN')
    })
    nodes.filter(node => node.nodeType === 'ontology-domain').forEach(node => sortNodes(node.children))
  }
  sortNodes(roots)
  return roots
}

export function buildOntologyRelationTree(ontologyRelationships = []) {
  const relations = dedupeOntologyRelations(ontologyRelationships || [])
  const relationGroups = groupOntologyRelationsByPredicate(relations)
  return relations.length
    ? [{
        key: 'relations-current',
        title: t('当前本体关系'),
        kind: t('关系列表'),
        summary: t('{0} 条关系', [relations.length]),
        nodeType: 'ontology-relation-group',
        relationGroupKey: '',
        defaultDrawerTab: 'detail',
        payload: { relations },
        children: relationGroups.map(group => ({
          key: `relation-group-${group.key}`,
          title: group.title,
          kind: t('关系类型'),
          summary: t('{0} 条关系', [group.relations.length]),
          nodeType: 'ontology-relation-group',
          relationGroupKey: group.key,
          defaultDrawerTab: 'detail',
          payload: { relations: group.relations, relationGroupName: group.title },
          children: group.relations.map(rel => ({
            key: `relation-${buildRelationKey(rel)}`,
            title: buildRelationEndpointTitle(rel),
            subtitle: buildRelationTechnicalSubtitle(rel),
            kind: t('本体关系'),
            summary: group.title,
            nodeType: 'ontology-relation',
            relationKey: buildRelationKey(rel),
            relationGroupKey: group.key,
            defaultDrawerTab: 'detail',
            payload: rel,
          })),
        })),
      }]
    : []
}

export function buildMappingRuleTree(ontologyModelJson = {}, ontologyClasses = [], mappingDefinitions = []) {
  const definitionsByTarget = buildMappingDefinitionIndex(mappingDefinitions)
  const objectNodes = (ontologyClasses || []).map(cls => {
    const className = cls.class_name || cls.name || ''
    const classKey = resolveOntologyClassKey(cls) || className
    // 平台合成属性（「平台行键」这类）不进业务口径：映射规则树也不列它（用户 2026-10-12）
    const attributes = (cls.attributes || [])
      .filter(attr => !isPlatformSyntheticAttribute(attr || {}))
      .map((attr, attrIndex) => {
      const attrName = resolveOntologyAttributeKey(attr, attrIndex)
      const attrTechnicalName = attr.name || attr.name_en || attrName
      const mapping = resolveAttributeMapping(definitionsByTarget, cls, attrName)
      const mappingPresentation = resolveMappingPresentation(mapping, attr)
      const ruleStatus = mappingPresentation.statusLabel
      const mappingLabel = mappingPresentation.isIdentity
        ? t('身份规则')
        : mappingPresentation.mappingTypeLabel
      return {
        key: `rule-attribute-${className}-${attrName}`,
        title: attr.alias || attr.name_zh || attr.display_name || attrName,
        subtitle: `${attrTechnicalName}${mappingLabel ? ` · ${mappingLabel}` : ''}`,
        kind: mappingPresentation.isIdentity ? t('身份规则') : t('属性规则'),
        summary: ruleStatus,
        nodeType: 'ontology-attribute',
        ruleNavigation: true,
        ruleStatus,
        hasExecutableRule: mappingPresentation.hasExecutableRule,
        ruleStatusShort: resolveAttributeRuleStatusShort(ruleStatus, mappingLabel),
        className,
        classKey,
        attributeName: attrName,
        defaultDrawerTab: 'detail',
        mapping,
        mappingPresentation,
        payload: {
          ...attr,
          class_name: className,
          entity_key: cls.entity_key || cls.entityKey || classKey,
          mapping,
          mappingPresentation,
          rule_status: ruleStatus,
        },
      }
    })
    const ruleStats = buildRuleStats(attributes)
    const mappingConfiguredCount = ruleStats.mapped
    const directCount = ruleStats.direct
    const complexRuleCount = ruleStats.complex
    return {
      key: `rule-object-${classKey}`,
      title: cls.class_alias || cls.alias || className || t('未命名对象'),
      kind: t('本体对象规则'),
      summary: buildRuleObjectSummary(ruleStats),
      nodeType: 'mapping-rule-object',
      ruleNavigation: true,
      ruleStats,
      className,
      classKey,
      defaultDrawerTab: 'detail',
      payload: {
        ...cls,
        entity_key: cls.entity_key || cls.entityKey || classKey,
        rule_configured_count: complexRuleCount,
        mapped_attribute_count: mappingConfiguredCount,
        direct_mapping_count: directCount,
        rule_total_count: attributes.length,
      },
      children: attributes,
      // 用户 2026-09-30：懒加载时 attributes 是空数组，ant-tree 会把它当成**叶子**（不显示展开箭头、也无法展开）
      // → 用户看到的就是"对象的属性在树上看不到了"。显式声明 isLeaf: false，保证即使还没构建属性也仍可展开，
      // 展开后再由 hydrateLazyOntologyAttributes() 按需回填属性节点。
      isLeaf: false,
    }
  })

  return objectNodes.length
    ? objectNodes
    : [{
        key: 'mapping-rules-empty-objects',
        title: t('属性规则'),
        kind: t('规则分组'),
        summary: t('暂无本体对象'),
        nodeType: 'mapping-rule-object',
        ruleNavigation: true,
        defaultDrawerTab: 'detail',
        children: [],
        payload: { ontologyModelJson },
      }]
}

export function summarizeMappingRuleCoverage(ontologyModelJson = {}, ontologyClasses = [], mappingDefinitions = []) {
  const totals = buildMappingRuleTree(ontologyModelJson, ontologyClasses, mappingDefinitions)
    .reduce((summary, node) => {
      if (!node.ruleStats) return summary
      summary.mapped += Number(node.ruleStats.mapped || 0)
      summary.ignored += Number(node.ruleStats.ignored || 0)
      summary.total += Number(node.ruleStats.total || 0)
      return summary
    }, { mapped: 0, ignored: 0, total: 0 })
  const mapped = Math.min(totals.mapped, totals.total)
  const ignored = Math.min(totals.ignored, Math.max(totals.total - mapped, 0))
  // 统一口径：主映射率 = 已处理率（可执行 + 已忽略），已忽略属性不产生缺口感。
  const handled = Math.min(mapped + ignored, totals.total)
  return {
    mapped,
    ignored,
    handled,
    unmapped: Math.max(0, totals.total - handled),
    total: totals.total,
    // 保留一位小数，避免 387/388 被四舍五入成 100% 掩盖真实待处理项。
    coverageRate: totals.total ? Math.round((handled / totals.total) * 1000) / 10 : 0,
  }
}

function mappingSourceSummary(mapping = {}) {
  const raw = mapping?.rawDefinition || mapping?.raw || mapping || {}
  const fields = Array.isArray(mapping?.sourceFields) && mapping.sourceFields.length
    ? mapping.sourceFields
    : Array.isArray(raw.source_fields) && raw.source_fields.length
      ? raw.source_fields
      : []
  const labels = fields.map(field => {
    if (typeof field === 'string') return field
    const table = field?.tableName || field?.table_name || field?.source_table || ''
    const name = field?.fieldName || field?.field_name || field?.source_field || field?.column_name || field?.name || ''
    return [table, name].filter(Boolean).join('.')
  }).filter(Boolean)
  if (labels.length) return labels.length > 2 ? t('{0} 等 {1} 个字段', [labels.slice(0, 2).join('、'), labels.length]) : labels.join('、')
  return [
    raw.source_table || raw.sourceTable || '',
    raw.source_field || raw.sourceField || '',
  ].filter(Boolean).join('.')
}

export function buildMappingCoverageReport(ontologyModelJson = {}, ontologyClasses = [], mappingDefinitions = []) {
  const objectNodes = buildMappingRuleTree(ontologyModelJson, ontologyClasses, mappingDefinitions)
    .filter(node => node.ruleStats)
  const attributes = objectNodes.flatMap(object => object.children || [])
  const mapped = attributes.filter(attribute => attribute.hasExecutableRule).length
  const ignoredTotal = attributes.filter(attribute => attribute.ruleStatus === '已忽略').length
  const total = attributes.length
  const typeCounts = new Map()
  for (const attribute of attributes) {
    const key = resolveMappingTypeFilterKey(attribute.mappingPresentation || attribute.mapping || {}, attribute.payload || attribute)
    if (!key) continue
    typeCounts.set(key, (typeCounts.get(key) || 0) + 1)
  }
  const typeRows = Array.from(typeCounts.entries())
    .map(([key, count]) => ({ key, label: mappingTypeFilterLabel(key), count }))
    .sort((left, right) => right.count - left.count || left.label.localeCompare(right.label, 'zh-Hans-CN'))
  const objectRows = objectNodes.map(object => {
    const objectAttributes = (object.children || []).map(attribute => ({
      key: attribute.key,
      title: attribute.title,
      technicalName: attribute.attributeName,
      statusLabel: attribute.ruleStatus || t('未配置'),
      mappingTypeKey: resolveMappingTypeFilterKey(attribute.mappingPresentation || attribute.mapping || {}, attribute.payload || attribute),
      mappingTypeLabel: attribute.mappingPresentation?.mappingTypeLabel || t('字段映射'),
      hasExecutableRule: Boolean(attribute.hasExecutableRule),
      sourceLabel: mappingSourceSummary(attribute.mapping || {}),
    }))
    const objectMapped = objectAttributes.filter(attribute => attribute.hasExecutableRule).length
    const objectIgnored = objectAttributes.filter(attribute => attribute.statusLabel === '已忽略').length
    const objectTotal = objectAttributes.length
    const objectHandled = Math.min(objectMapped + objectIgnored, objectTotal)
    return {
      key: object.key,
      title: object.title,
      className: object.className,
      mapped: objectMapped,
      ignored: objectIgnored,
      handled: objectHandled,
      total: objectTotal,
      unmapped: Math.max(0, objectTotal - objectHandled),
      // 统一口径：映射率 = 已处理率（可执行 + 已忽略），已忽略属性不产生缺口感；
      // 保留一位小数，避免四舍五入成 100% 掩盖真实待处理项。
      coverageRate: objectTotal ? Math.round((objectHandled / objectTotal) * 1000) / 10 : 0,
      complexRuleCount: objectAttributes.filter(attribute => attribute.hasExecutableRule && !['direct', 'identity'].includes(attribute.mappingTypeKey)).length,
      attributes: objectAttributes,
    }
  })
  // 统一口径：主映射率 = 已处理率（可执行 + 已忽略）；unmapped 只统计真正未处置的属性。
  const handled = Math.min(mapped + ignoredTotal, total)
  return {
    mapped,
    ignored: ignoredTotal,
    handled,
    total,
    unmapped: Math.max(0, total - handled),
    // 保留一位小数，避免四舍五入成 100% 掩盖真实待处理项。
    coverageRate: total ? Math.round((handled / total) * 1000) / 10 : 0,
    objectCount: objectRows.length,
    pendingObjectCount: objectRows.filter(row => row.unmapped > 0).length,
    complexRuleCount: attributes.filter(attribute => attribute.hasExecutableRule && !['direct', 'identity'].includes(resolveMappingTypeFilterKey(attribute.mappingPresentation || attribute.mapping || {}, attribute.payload || attribute))).length,
    typeRows,
    objectRows,
  }
}

function buildRuleObjectSummary(stats = {}) {
  const total = Number(stats.total || 0)
  const mapped = Number(stats.mapped || 0)
  const incomplete = Number(stats.incomplete || 0)
  const ignored = Number(stats.ignored || 0)
  const unconfigured = Number(stats.unconfigured || 0)
  if (!total) return t('暂无属性')
  const parts = [t('可执行规则 {0}/{1}', [mapped, total])]
  if (incomplete) parts.push(t('需修正 {0}', [incomplete]))
  if (ignored) parts.push(t('已忽略 {0}', [ignored]))
  if (unconfigured) parts.push(t('待生成 {0}', [unconfigured]))
  return parts.join(' · ')
}

function resolveAttributeMapping(definitionsByTarget, ontologyClass = {}, attributeName = '') {
  return buildOntologyMappingTargetKeys(ontologyClass, attributeName)
    .map(key => definitionsByTarget.get(key))
    .find(Boolean) || null
}

/**
 * 用户 2026-09-29：按需构建某个对象的**属性节点**（对象树懒加载用）。
 * 字段口径与对象树里的属性节点完全一致；返回 { nodes, ruleStats }，便于回填时同时更新对象行摘要。
 * 注意：映射定义的索引在这里按需构建（只针对被展开的对象，成本可接受）。
 */
export function buildOntologyAttributeNodes(ontologyClass = {}, mappingDefinitions = [], { domainKey = '', domainColor = '' } = {}) {
  const cls = ontologyClass || {}
  const definitionsByTarget = buildMappingDefinitionIndex(mappingDefinitions)
  const className = cls.class_name || cls.name || ''
  const classKey = resolveOntologyClassKey(cls) || className
  const nodes = (cls.attributes || [])
    // 平台合成属性（「平台行键」这类）不出现在用户看的本体树里（用户 2026-10-12）
    .filter(attr => !isPlatformSyntheticAttribute(attr || {}))
    .map((attr, attrIndex) => {
    const attrName = resolveOntologyAttributeKey(attr, attrIndex)
    const mapping = resolveAttributeMapping(definitionsByTarget, cls, attrName)
    const mappingPresentation = resolveMappingPresentation(mapping, attr)
    const ruleStatus = mappingPresentation.statusLabel
    const mappingLabel = mappingPresentation.isIdentity
      ? t('身份规则')
      : mappingPresentation.mappingTypeLabel
    return {
      key: `attribute-${classKey}-${attrName}`,
      title: attr.alias || attr.name_zh || attr.display_name || attrName,
      subtitle: `${attrName}${mappingLabel ? ` · ${mappingLabel}` : ''}`,
      kind: attr.is_primary_key || attr.primary_key ? t('身份属性') : t('本体属性'),
      summary: ruleStatus || attr.type || attr.data_type || attr.value_type || 'string',
      nodeType: 'ontology-attribute',
      domainKey,
      domainColor,
      className,
      classKey,
      attributeName: attrName,
      defaultDrawerTab: 'detail',
      mapping,
      mappingPresentation,
      ruleNavigation: true,
      ruleStatus,
      hasExecutableRule: mappingPresentation.hasExecutableRule,
      ruleStatusShort: resolveAttributeRuleStatusShort(ruleStatus, mappingLabel),
      payload: {
        ...attr,
        class_name: className,
        entity_key: cls.entity_key || cls.entityKey || classKey,
        mapping,
        mappingPresentation,
        rule_status: ruleStatus,
        data_type: attr.type || attr.data_type || attr.value_type || 'string',
      },
    }
  })
  return { nodes, ruleStats: buildRuleStats(nodes), objectSummary: buildRuleObjectSummary(buildRuleStats(nodes)) }
}
function buildRuleStats(attributes = []) {
  const mapped = attributes.filter(item => item.hasExecutableRule).length
  const direct = attributes.filter(item => item.ruleStatus === '直接映射').length
  const complex = attributes.filter(item => (
    item.hasExecutableRule
    && item.ruleStatus
    && ![t('未配置'), t('配置不完整'), t('直接映射')].includes(item.ruleStatus)
  )).length
  const incomplete = attributes.filter(item => item.ruleStatus === '配置不完整').length
  const ignored = attributes.filter(item => item.ruleStatus === '已忽略').length
  return {
    configured: complex,
    mapped,
    direct,
    complex,
    incomplete,
    ignored,
    unconfigured: Math.max(0, attributes.length - mapped - ignored),
    total: attributes.length,
  }
}

function buildRelationEndpointTitle(relation = {}) {
  const source = relation.from_alias
    || relation.source_alias
    || relation.source_entity_alias
    || relation.from_class
    || relation.source_class
    || relation.source
    || '-'
  const target = relation.to_alias
    || relation.target_alias
    || relation.target_entity_alias
    || relation.to_class
    || relation.target_class
    || relation.target
    || '-'
  return `${source} -> ${target}`
}

function buildRelationTechnicalSubtitle(relation = {}) {
  const key = relation.relationship_key || relation.relation_key || ''
  const predicate = relation.edge_name || relation.predicate_en || relation.name || ''
  const text = key && predicate && key !== predicate ? `${key} · ${predicate}` : (key || predicate)
  return String(text || '').trim()
}

function buildRelationSemanticKey(relation = {}) {
  return [
    relation.from_class || relation.source_class || relation.source || '',
    relation.to_class || relation.target_class || relation.target || '',
    relation.edge_name || relation.edge_alias || relation.relation_alias || relation.name || relation.relation_type || '',
  ].map(value => String(value || '').trim().toLowerCase()).join('::')
}

function dedupeOntologyRelations(relations = []) {
  const seen = new Set()
  return (relations || []).filter(relation => {
    const semanticKey = buildRelationSemanticKey(relation)
    const key = semanticKey && semanticKey !== '::::'
      ? semanticKey
      : String(buildRelationKey(relation) || '').trim().toLowerCase()
    if (!key || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function groupOntologyRelationsByPredicate(relations = []) {
  const grouped = new Map()
  ;(relations || []).forEach(relation => {
    const title = buildRelationGroupKey(relation) || t('未命名关系')
    const key = String(title || t('未命名关系')).trim().toLowerCase()
    if (!grouped.has(key)) grouped.set(key, { key, title, relations: [] })
    grouped.get(key).relations.push(relation)
  })
  return Array.from(grouped.values())
}

function buildMappingDefinitionIndex(mappingDefinitions = []) {
  const index = new Map()
  ;(mappingDefinitions || []).forEach(definition => {
    const target = resolveMappingDefinitionTarget(definition)
    const className = target.className
    const attrName = target.attributeName
    const targetKeys = buildOntologyMappingTargetKeys(className, attrName)
    if (!targetKeys.length) targetKeys.push(buildMappingTargetKey(className, attrName))
    for (const key of targetKeys) {
      if (key) index.set(key, definition)
    }
  })
  return index
}

function resolveMappingDefinitionTarget(definition = {}) {
  const target = definition.target && typeof definition.target === 'object' ? definition.target : {}
  return buildMappingTargetIdentity(
    definition.targetClass
      || definition.className
      || target.entity_key
      || target.entityKey
      || target.className
      || target.class_name
      || '',
    definition.targetAttribute
      || definition.attributeName
      || target.attributeName
      || target.attribute_name
      || '',
  )
}

function buildMappingTargetKey(className = '', attributeName = '') {
  const normalizedClass = String(className || '').trim().toLowerCase()
  const normalizedAttribute = normalizeMappingTargetAttributeName(className, attributeName).toLowerCase()
  return `${normalizedClass}::${normalizedAttribute}`
}

function resolveAttributeRuleStatusShort(ruleStatus = '', mappingLabel = '') {
  // 树节点不再显示映射状态/方式的短标记：
  // - 映射状态（缺/未）由右侧 tree-rule-status-icon 图标表达；
  // - 映射方式（合并/拆分/条件规则等）在属性详情弹框的「来源覆盖概览 → 映射方式」中展示。
  // 保留函数与参数位，供调用方（ruleStatusShort 字段）继续使用，但统一返回空串。
  return ''
}


