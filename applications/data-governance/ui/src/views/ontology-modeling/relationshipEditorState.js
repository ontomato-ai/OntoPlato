// 弹窗动作只产生工作稿补丁；持久化始终由宿主的保存入口负责。
export function relationshipDraftPatch(form = {}) {
  return {
    relationship_mapping: {},
    relationship_definition: { ...form.relationship_definition, realization: 'deferred' },
  }
}

export function relationshipBindingView(mode, nextMode) {
  return ['attributes', 'junction'].includes(nextMode) ? nextMode : mode
}

export function relationshipEditSignature(form = {}) {
  return JSON.stringify([form.from_class, form.to_class, form.cardinality, form.relationship_mapping, form.relationship_definition])
}

export function relationshipEvidenceReset(form = {}) {
  return {
    validation_result: null, validation_evidence: null, prewrite_validation: null, relationship_compilation: null,
    ...(form.relationship_definition?.version === 'object-relationship/v1'
      ? { materialization_status: form.relationship_definition.realization === 'semantic_only' ? 'not_required' : 'pending' } : {}),
  }
}

// 缺失引用仍展示原稳定键，不伪装成未配置；禁用旧选项阻止重新选入失效字段。
export function retainRelationshipOptions(options = [], values = []) {
  const known = new Set(options.map(item => item.value))
  return [...options, ...[...new Set(values.filter(Boolean))].filter(value => !known.has(value))
    .map(value => ({ value, label: `${value}（当前来源不可用）`, disabled: true }))]
}

export function relationshipMappingReference(mapping = {}) {
  if (!Object.keys(mapping).length) return ''
  const table = [mapping.schema_name, mapping.table_name].filter(Boolean).join('.')
  const ref = mapping.table_ref
  return [mapping.datasource_name || (mapping.datasource_id ? `数据来源 ${mapping.datasource_id}` : '数据来源未指定'),
    table || ref || '表未指定',
    table && ref && ref !== table && ref !== mapping.table_name ? ref : ''].filter(Boolean).join(' · ')
}
