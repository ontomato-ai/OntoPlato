/**
 * 本体辅助函数 composable
 * 包含颜色、格式化、计算等辅助函数
 */
import { computed } from 'vue'
import { ONTOLOGY_DOMAIN_COLORS, resolveOntologyDomainColor } from '@/views/project-workbench/workbenchUtils'
import { t } from '@/i18n'


function colorForDomainIndex(index) {
  return ONTOLOGY_DOMAIN_COLORS[index % ONTOLOGY_DOMAIN_COLORS.length]
}

export function useOntologyHelpers(ontologyData) {
  // 语义层配置
  const semanticLayers = computed(() => [
    { value: 'ODS', label: t('ODS 操作数据层'), color: '#94a3b8' },
    { value: 'DWD', label: t('DWD 明细数据层'), color: '#60a5fa' },
    { value: 'DWS', label: t('DWS 汇总数据层'), color: '#34d399' },
    { value: 'ADS', label: t('ADS 应用数据层'), color: '#f59e0b' }
  ])

  const domainDisplayColorMap = computed(() => {
    const map = {}
    const usedColors = new Set()
    ;(ontologyData.value?.domains || []).forEach((domain, index) => {
      const key = domain?.id || domain?.name
      if (!key) return
      const rawColor = String(domain?.color || '').trim()
      const color = rawColor && !usedColors.has(rawColor) ? rawColor : colorForDomainIndex(index)
      usedColors.add(color)
      map[key] = color
      if (domain?.name) map[domain.name] = color
    })
    return map
  })

  // 获取域颜色
  function getDomainColor(domainId) {
    const domain = (ontologyData.value?.domains || []).find(d => d.id === domainId || d.name === domainId)
    return domainDisplayColorMap.value[domainId]
      || domainDisplayColorMap.value[domain?.id]
      || domainDisplayColorMap.value[domain?.name]
      || resolveOntologyDomainColor(domainId, ontologyData.value?.domains || [])
      || '#94a3b8'
  }

  // 获取域名称
  function getDomainName(domainId) {
    const domain = (ontologyData.value?.domains || []).find(d => d.id === domainId || d.name === domainId)
    return domain?.name || domainId || t('未分类')
  }

  // 获取语义层颜色
  function getLayerColor(layer) {
    const layerConfig = semanticLayers.value.find(l => l.value === layer)
    return layerConfig?.color || '#94a3b8'
  }

  // 获取语义层标签
  function getLayerLabel(layer) {
    const layerConfig = semanticLayers.value.find(l => l.value === layer)
    return layerConfig?.label || layer
  }

  // 获取对象别名
  function getClassAlias(className) {
    const cls = (ontologyData.value?.classes || []).find(c => c.class_name === className)
    return cls?.class_alias || className
  }

  // 获取置信度样式类
  function getConfidenceClass(confidence) {
    if (!confidence) return 'low'
    if (confidence >= 0.8) return 'high'
    if (confidence >= 0.5) return 'medium'
    return 'low'
  }

  // 获取关系数量
  function getRelationCount(className) {
    return (ontologyData.value?.relationships || []).filter(
      r => r.from_class === className || r.to_class === className
    ).length
  }

  // 获取域内对象数量
  function getDomainObjectCount(domainId) {
    return (ontologyData.value?.classes || []).filter(c => c.domain === domainId).length
  }

  // 获取域内指定层的对象数量
  function getDomainLayerCount(domainId, layer) {
    return (ontologyData.value?.classes || []).filter(
      c => c.domain === domainId && c.semanticLayer === layer
    ).length
  }

  // 获取关系高亮 key
  function getRelationHighlightKey(rel) {
    return `${rel.from_class}-${rel.edge_name || rel.name || rel.predicate}-${rel.to_class}`
  }

  // 获取约束高亮 key
  function getConstraintHighlightKey(constraint) {
    return `${constraint.name || constraint.rule_name}-${constraint.rule_kind || constraint.type}`
  }

  // 获取节点相关的关系
  function getRelatedRelationships(className) {
    if (!className) return []
    return (ontologyData.value?.relationships || []).filter(
      r => r.from_class === className || r.to_class === className
    )
  }

  // 获取节点相关的约束
  function getNodeConstraints(className, classAlias) {
    const constraints = ontologyData.value?.constraints || []
    return constraints.filter(c => {
      const target = c.target_class || c.class_name || c.entity
      return target === className || target === classAlias
    })
  }

  // 统计信息
  const statistics = computed(() => {
    const classes = ontologyData.value?.classes || []
    const relationships = ontologyData.value?.relationships || []
    const constraints = ontologyData.value?.constraints || []

    return {
      objectCount: classes.length,
      relationshipCount: relationships.length,
      constraintCount: constraints.length,
      totalAttributes: classes.reduce((sum, c) => sum + (c.attributes?.length || 0), 0),
      domainCount: (ontologyData.value?.domains || []).length
    }
  })

  // 检查图谱是否为空
  const isGraphEmpty = computed(() => {
    const classes = ontologyData.value?.classes
    return !classes || classes.length === 0
  })

  return {
    // 配置
    semanticLayers,
    domainDisplayColorMap,

    // 颜色和标签
    getDomainColor,
    getDomainName,
    getLayerColor,
    getLayerLabel,
    getClassAlias,
    getConfidenceClass,

    // 计数
    getRelationCount,
    getDomainObjectCount,
    getDomainLayerCount,

    // 高亮 key
    getRelationHighlightKey,
    getConstraintHighlightKey,

    // 关系和约束
    getRelatedRelationships,
    getNodeConstraints,

    // 统计
    statistics,
    isGraphEmpty
  }
}
