/** 合并中间表的来源识别与统一展示文案。 */
export function compositionMetadataOf(table = {}) {
  return table.composition
    || table.semantic_metadata?.composition
    || table.semanticMetadata?.composition
    || null
}

export function compositionSourceGroupLabel(compositionCount = 0, tableCount = 0) {
  const count = Number(compositionCount || 0)
  const total = Number(tableCount || 0)
  if (!count) return ''
  return count === total ? '历史合并快照（不参与同步）' : 'SQL 数据集（含历史合并快照）'
}
