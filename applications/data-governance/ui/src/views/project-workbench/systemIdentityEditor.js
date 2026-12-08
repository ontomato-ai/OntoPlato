/** 属性编辑器对系统派生对象 ID 的判定与写入策略。 */

export const IDENTITY_ATTRIBUTE_CONTRACT_VERSION = 'identity-attribute-rid/v1'

function asObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

/** 只认后端系统派生契约；属性名叫 id 不代表系统字段。 */
export function isSystemGeneratedIdentity(attribute = {}) {
  const row = asObject(attribute)
  const candidates = [
    row,
    asObject(row.payload),
    asObject(row.raw),
    asObject(row.rawMetadata),
    asObject(row.raw_metadata),
    asObject(row.rawDefinition),
    asObject(row.raw_definition),
  ]
  return candidates.some(candidate => {
    if (candidate.generation_rule_ref === 'identity_rule') return true
    const spec = asObject(candidate.generation_spec)
    return spec.system_generated === true
      && spec.identity_attribute_contract === IDENTITY_ATTRIBUTE_CONTRACT_VERSION
  })
}

/** 后端为发布编译保留的系统标识投影，使用对象身份输入，但不属于用户字段映射。 */
export function isSystemIdentityProjection(definition = {}, generatedTargets = new Set()) {
  const semantic = asObject(definition.semantic_mapping)
  const target = asObject(definition.target)
  const targetKey = `${String(target.class_name || target.entity_key || '').trim()}::${String(target.attribute_name || '').trim()}`
  const generated = generatedTargets.has(targetKey)
    || definition.identity_attribute?.contract === IDENTITY_ATTRIBUTE_CONTRACT_VERSION
  const lineage = String(semantic.source_lineage_type || '').trim().toLowerCase()
  const mode = String(semantic.mapping_type || definition.mapping_type || '').trim().toLowerCase()
  return generated && (lineage === 'identity_rule' || (mode === 'identity' && semantic.is_manual !== true))
}

/** 系统身份只允许对象身份规则写入，普通业务 ID 仍可配置 direct 映射。 */
export function conflictingManualWriters(mappings = []) {
  const inactive = new Set(['ignored', 'unresolved', 'stale', 'invalidated', 'waived', 'retired', 'disabled'])
  return (Array.isArray(mappings) ? mappings : []).filter(mapping => {
    const normalized = asObject(mapping)
    const raw = asObject(normalized.rawDefinition || normalized.raw || normalized)
    const status = String(normalized.status || raw.status || '').trim().toLowerCase()
    if (inactive.has(status) || normalized.scope_suppressed === true || raw.scope_suppressed === true) return false
    const type = String(normalized.mappingType || raw.mapping_type || raw.mappingType || '').trim().toLowerCase()
    const semantic = asObject(raw.semantic_mapping || normalized.semantic_mapping)
    const lineage = String(semantic.source_lineage_type || semantic.sourceLineageType || '').trim().toLowerCase()
    const system = type === 'identity' && (lineage === 'identity_rule' || semantic.is_manual === false)
    return !system && Boolean(normalized.mappingKey || normalized.mappingId || raw.mapping_key || raw.id)
  })
}

export function attributeEditorWritePolicy(attribute = {}, explicitSystemIdentity = false) {
  if (explicitSystemIdentity || isSystemGeneratedIdentity(attribute)) {
    return { isSystemIdentity: true, allowFieldMapping: false, allowTypeChange: false, allowDisable: false }
  }
  return { isSystemIdentity: false, allowFieldMapping: true, allowTypeChange: true, allowDisable: true }
}
