import { buildRelationKey } from './workbenchUtils.js'
import { isSystemGeneratedIdentity } from './systemIdentityEditor.js'

// Join saved reasons onto the current graph. Stale decisions cannot add removed members.
export function objectReportFacts(object, attributes, relationships, report = {}) {
  const keys = new Set([object.entity_key, object.class_name].filter(Boolean))
  const decisions = report.object_decisions || report.objectDecisions || []
  const saved = decisions.find(item => keys.has(item.entity_key || item.object_key))
  const savedAttrs = new Map((saved?.attributes || []).map(item => [item.attribute_key, item]))
  const relations = (report.relationship_decisions || report.relationshipDecisions || [])
    .filter(item => keys.has(item.from_entity) || keys.has(item.to_entity))
  const savedRels = new Map(relations.map(item => [item.relationship_key, item]))
  return {
    basis: object.description || object.summary ? '当前对象定义' : saved?.rationale ? '已保存的对象建模决定' : '',
    rationale: object.description || object.summary || saved?.rationale || '',
    attributes: attributes.map(row => {
      const item = savedAttrs.get(row.raw?.attr_key || row.name)
      const systemGenerated = isSystemGeneratedIdentity(row.raw || row)
      const ignored = row.mappingPresentation?.statusKey === 'ignored'
      const executable = systemGenerated || Boolean(row.hasExecutableRule || row.mappingPresentation?.hasExecutableRule)
      const configured = !ignored && (executable || Boolean(row.hasSource || row.sourceFields?.length))
      return {
        key: row.name,
        label: row.alias || row.name,
        definition: systemGenerated ? '平台根据对象身份规则自动生成唯一标识，用于识别对象和关联关系。' : row.raw?.description || '',
        definitionBasis: systemGenerated ? '平台唯一标识生成规则' : row.raw?.description ? '属性编辑中的「描述」' : '',
        rationale: item?.rationale || '',
        basis: item?.rationale ? '已保存的属性建模决定' : '',
        source: systemGenerated ? '平台自动生成，无需连接来源字段' : row.sourceLabel || '',
        configured,
        executable,
        ignored,
        attribute: row,
      }
    }),
    relations: relationships.filter(rel => keys.has(rel.from_class) || keys.has(rel.to_class)).map(rel => {
      const key = buildRelationKey(rel)
      const decision = savedRels.get(key)
      return { key, label: rel.edge_alias || rel.name_zh || rel.edge_name || key, from: rel.from_class, to: rel.to_class,
        basis: rel.decision_reason ? '当前关系的建立理由' : rel.description ? '当前关系说明' : decision?.rationale ? '已保存的关系建模决定' : '',
        rationale: rel.decision_reason || rel.description || decision?.rationale || '', mode: rel.materialization_mode || decision?.materialization_mode || '',
        executable: decision?.executable, evidenceMissing: decision?.evidence_missing }
    }),
  }
}
