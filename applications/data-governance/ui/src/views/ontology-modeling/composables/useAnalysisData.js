import { ref, computed } from 'vue'
import { t } from '@/i18n'


export function useAnalysisData(ontologyData, displayingRuntimeDraft, runtimeOntologyProjection, activeChatRuntime) {
  const analysisSearch = ref('')
  const analysisConfidenceFilter = ref('all')
  const decisionTab = ref('mapping')

  // 属性维度：每个本体属性是否绑定到源字段。
  // 口径说明（用户 2026-09-30 反馈"两处数字对不上"）：这**不是**「已映射源字段 / 源字段总数」
  // （源字段维度，见关系图谱左下角与字段覆盖面板），而是属性侧的绑定情况。
  const sourceFieldCoverageRows = computed(() => {
    const rows = []
    ;(ontologyData.value?.classes || []).forEach((cls) => {
      (cls?.attributes || []).forEach((attr, index) => {
        const sourceTable = attr?.source_table || cls?.source_table || cls?.table_name || ''
        const sourceField = attr?.source_field || ''
        const source = [sourceTable, sourceField].filter(Boolean).join('.')
        rows.push({
          key: `${cls.class_name}-${attr.name}-${index}`,
          source: source || '未绑定源字段',
          target: `${cls.class_alias || cls.class_name}.${attr.alias || attr.name}`,
          status: source ? 'mapped' : 'warning',
          statusLabel: source ? t('已映射') : t('待补齐'),
        })
      })
    })
    return rows
  })

  const mappedFieldCount = computed(() => sourceFieldCoverageRows.value.filter((item) => item.status === 'mapped').length)
  const totalFieldCount = computed(() => sourceFieldCoverageRows.value.length)
  const fieldCoveragePercent = computed(() => {
    if (!totalFieldCount.value) return 0
    return Math.round((mappedFieldCount.value / totalFieldCount.value) * 100)
  })

  const totalSourceTables = computed(() => {
    const tables = new Set()
    ;(ontologyData.value?.classes || []).forEach(cls => {
      if (Array.isArray(cls.source_tables)) {
        cls.source_tables.forEach(table => {
          if (table) tables.add(table)
        })
      }
      if (cls.source_table) tables.add(cls.source_table)
      if (cls.table_name) tables.add(cls.table_name)
      ;(cls.attributes || []).forEach(attr => {
        if (attr?.source_table) tables.add(attr.source_table)
      })
    })
    return tables.size
  })

  const totalAttributes = computed(() => {
    return (ontologyData.value?.classes || []).reduce((sum, cls) => sum + (cls.attributes?.length || 0), 0)
  })

  const mappingOverviewText = computed(() => {
    const prefix = displayingRuntimeDraft?.value ? t('当前展示的是运行态草案输出。') : t('当前展示的是正式模型输出。')
    return t('{0} 已识别 {1} 张源表，生成 {2} 个对象、{3} 个属性、{4} 条关系；其中 {5}/{6} 个属性已绑定源字段映射。', [prefix, totalSourceTables.value, ontologyData.value?.classes?.length || 0, totalAttributes.value, ontologyData.value?.relationships?.length || 0, mappedFieldCount.value, totalFieldCount.value])
  })

  // 合并决策（从本体 metadata 中提取，无模拟数据）
  const mergeDecisions = computed(() => {
    const metadata = ontologyData.value?.metadata || {}
    const rawDecisions = metadata.merge_decisions || metadata.decisions || []
    return rawDecisions.map((d, i) => ({
      id: d.id || i + 1,
      type: d.type || 'table',
      sources: d.sources || [],
      target: d.target || '',
      reason: d.reason || d.reasoning || '',
      confidence: d.confidence || 'medium',
    }))
  })

  const filteredMergeDecisions = computed(() => {
    let result = mergeDecisions.value
    if (analysisConfidenceFilter.value !== 'all') result = result.filter(d => d.confidence === analysisConfidenceFilter.value)
    if (analysisSearch.value) {
      const term = analysisSearch.value.toLowerCase()
      result = result.filter(d => d.target.toLowerCase().includes(term) || d.sources.some(s => s.toLowerCase().includes(term)))
    }
    return result
  })

  // 关系输出
  const relationshipOutputItems = computed(() => {
    return (ontologyData.value?.relationships || []).map((rel, index) => ({
      key: `${rel.edge_name}-${index}`,
      source: rel.from_class_alias || rel.from_class,
      target: rel.to_class_alias || rel.to_class,
      reason: rel.description || t('已输出关系定义'),
      mapping: [
        rel?.source_table,
        ...(Array.isArray(rel?.source_fields) ? rel.source_fields : []),
      ].filter(Boolean).join(' | '),
      confidence: rel.ai_confidence >= 0.9 ? 'high' : rel.ai_confidence >= 0.8 ? 'medium' : 'low',
      confidenceLabel: rel.ai_confidence ? `${Math.round(rel.ai_confidence * 100)}%` : t('已生成'),
    }))
  })

  // 未映射项
  const unmappedItems = computed(() => {
    return sourceFieldCoverageRows.value
      .filter((item) => item.status !== 'mapped')
      .map((item, index) => ({
        id: index + 1,
        type: 'field',
        source: item.target,
        reason: t('当前属性尚未绑定源表字段映射'),
      }))
  })

  return {
    analysisSearch,
    analysisConfidenceFilter,
    decisionTab,
    sourceFieldCoverageRows,
    mappedFieldCount,
    totalFieldCount,
    fieldCoveragePercent,
    totalSourceTables,
    totalAttributes,
    mappingOverviewText,
    mergeDecisions,
    filteredMergeDecisions,
    relationshipOutputItems,
    unmappedItems
  }
}

