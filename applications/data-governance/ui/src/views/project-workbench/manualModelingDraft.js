/**
 * 手动建模工作台的「本体优先底稿」口径（唯一实现，2026-09-20 修回归）。
 *
 * 事实源：后端 `POST /v1/ontology/manual-modeling-draft`（`backend/services/manual_modeling_draft.py`）
 * —— 打开工作台时把**当前本体**铺成同一份底稿：对象（existing=true、不重铺来源字段）、
 * 属性（existing_attribute/existing_attr_key/来源字段）、关系（默认不勾选）、业务域（domain_key）
 * 与提交门禁要用的 scope_hash。
 *
 * 2026-09-14 的 `WorkbenchDirectMappingModal → WorkbenchManualModelingWorkbench` 重构漏调了该接口，
 * 导致「基于已有本体继续」时第 4 步关系恒为空、业务域只剩默认域、scope_hash 缺失；字段映射
 * 右栏也读不到已有映射（全部显示「未映射」）。这里把底稿 → 界面口径的换算收口成纯函数，
 * 便于回归测试锁定，不再散落在组件里。
 */

function text(value) {
  return String(value ?? '').trim()
}

/** 底稿对象/属性 → 工作台实体（补稳定键、域键回填、身份规则原样）。 */
export function buildManualModelingDraftEntities(draft = {}, { fallbackEntities = [] } = {}) {
  const draftEntities = Array.isArray(draft?.entities) ? draft.entities : []
  // 底稿为空（项目没有本体 / 接口不可用）时回退到调用方给的实体，保持旧的「图谱类垫底」行为。
  if (!draftEntities.length) return Array.isArray(fallbackEntities) ? fallbackEntities : []

  // 底稿域是「展示名 + domain_key」两段：对象的 domain 存的是展示名，提交侧按 domain_key 写库。
  const domainKeyByLabel = new Map()
  for (const domain of (Array.isArray(draft?.domains) ? draft.domains : [])) {
    const key = text(domain?.domain_key) || text(domain?.name)
    if (!key) continue
    domainKeyByLabel.set(text(domain?.name) || key, key)
    domainKeyByLabel.set(key, key)
  }

  return draftEntities.map((entity, entityIndex) => {
    const attributes = (Array.isArray(entity?.attributes) ? entity.attributes : []).map((attr, attrIndex) => {
      const attrKey = text(attr?.attr_key)
        || text(attr?.existing_attr_key)
        || text(attr?.name_en)
        || `attr_${attrIndex + 1}`
      return {
        ...attr,
        // 底稿属性只有 existing_attr_key（库内的 attr_key）：补回 attr_key，才能与映射定义的
        // target.attribute_name、右栏稳定键（resolveOntologyAttributeKey 优先取 attr_key）、
        // 属性真删（isPersistedAttribute 读 attr_key）对齐。
        attr_key: attrKey,
        candidate_key: text(attr?.candidate_key) || `attr_${attrKey}_${attrIndex}`,
      }
    })
    const domainLabel = text(entity?.domain)
    return {
      ...entity,
      candidate_key: text(entity?.candidate_key) || `ent_${text(entity?.class_name) || `draft_${entityIndex + 1}`}`,
      // 提交侧 `_build_entity_payloads` 把 entity.domain 当 domain_key 写库：这里换回落库键。
      domain: domainKeyByLabel.get(domainLabel) || domainLabel,
      attributes,
    }
  })
}

/** 底稿关系 → 工作台关系行（谓词字段归一、已在本体的默认不重写）。 */
export function buildManualModelingDraftRelationships(draft = {}) {
  return (Array.isArray(draft?.relationships) ? draft.relationships : []).map(rel => ({
    ...rel,
    // 底稿给的是 predicate（= 库里的 predicate_zh），界面读 predicate_zh：不映射会全显示兜底「归属于」。
    predicate_zh: text(rel?.predicate_zh) || text(rel?.predicate),
    // 已经在本体的关系：默认不勾选、未改动不重写（沿用旧工作台 applyProposal(selectRelationships:false) 口径）。
    selected: false,
    existing: true,
  }))
}

/** 底稿业务域 → 工作台域行（entity_keys 由对象归属反推；底稿不返回该字段）。 */
export function buildManualModelingDraftDomains(draft = {}, entities = []) {
  const rows = Array.isArray(draft?.domains) ? draft.domains : []
  const domains = rows.map(domain => {
    const key = text(domain?.domain_key) || text(domain?.name)
    if (!key) return null
    return {
      name: text(domain?.name) || key,
      domain_key: key,
      name_zh: text(domain?.name) || key,
      description: text(domain?.description),
      entity_keys: [],
    }
  }).filter(Boolean)
  if (!domains.length) return []
  const byKey = new Map(domains.map(domain => [domain.domain_key, domain]))
  for (const entity of (Array.isArray(entities) ? entities : [])) {
    const domain = byKey.get(text(entity?.domain))
    const className = text(entity?.class_name)
    if (domain && className && !domain.entity_keys.includes(className)) domain.entity_keys.push(className)
  }
  return domains
}

/**
 * 一份底稿 → 工作台初始状态（entities / relationships / domains / scopeHash）。
 * `fromDraft=false` 表示底稿为空，调用方应回退到 `initialEntities` 垫底。
 */
export function buildManualModelingDraft(draft = {}, { fallbackEntities = [] } = {}) {
  const entities = buildManualModelingDraftEntities(draft, { fallbackEntities })
  return {
    entities,
    relationships: buildManualModelingDraftRelationships(draft),
    domains: buildManualModelingDraftDomains(draft, entities),
    scopeHash: text(draft?.scope_hash),
    fromDraft: Array.isArray(draft?.entities) && draft.entities.length > 0,
  }
}

/**
 * 已有映射定义 → 字段映射步骤的「已连接」索引。
 *
 * 返回 `{ info, handledKeys }`：
 *   · info[key] = { mappingType, targetClass, targetAttr, targets: [...] }，key = `源表::源字段`
 *     （与组件 fmFieldKey 同口径）——一个源字段可以同时喂多个目标（典型：同一列既是对象身份的
 *     来源，又直接映射到另一个属性），所以除「编辑回填用的主目标」外还留全量 `targets`，
 *     右栏「N 源 / 已连接」按 targets 反查，不会因为后写的定义把先写的目标挤掉；
 *   · handledKeys 是这些源字段的键集合（左栏「已处理」与右栏「N 源」必须同源，否则会出现
 *     「左边说全部处理完、右边说全未映射」的矛盾）。
 *
 * 主目标优先取**非身份**映射（身份规则生成的那条只进 targets）：这样点击字段进编辑时
 * 回填的是可编辑的映射方式，而不会误判成「只能去对象步骤改身份规则」。
 * 多源映射（merge/coalesce 等）的每条来源各记一条，右栏「N 源」按来源条数统计。
 * `scope_suppressed` 的映射被建模范围压住，不算已连接。
 */
export function buildFieldMappingInfoFromDefinitions(definitions = []) {
  const info = {}
  const handledKeys = new Set()
  for (const row of (Array.isArray(definitions) ? definitions : [])) {
    if (!row || typeof row !== 'object' || row.scope_suppressed === true) continue
    const target = row.target || {}
    const targetClass = text(target.class_name) || text(target.entity_key)
    const targetAttr = text(target.attribute_name) || text(target.attr_key)
    const mappingType = text(row?.semantic_mapping?.mapping_type) || text(row?.rule_mapping_type) || 'direct'
    const sources = (Array.isArray(row.source_fields) && row.source_fields.length)
      ? row.source_fields
      : (row.source ? [row.source] : [])
    for (const source of sources) {
      const tableName = text(source?.table_name)
      const fieldName = text(source?.field_name)
      if (!tableName || !fieldName) continue
      const key = `${tableName}::${fieldName}`
      const nextTarget = { mappingType, targetClass, targetAttr }
      const current = info[key]
      if (!current) {
        info[key] = { ...nextTarget, targets: [nextTarget] }
      } else {
        const duplicated = current.targets.some(item => (
          item.targetClass === nextTarget.targetClass
          && item.targetAttr === nextTarget.targetAttr
          && item.mappingType === nextTarget.mappingType
        ))
        if (!duplicated) current.targets.push(nextTarget)
        if (current.mappingType === 'identity' && mappingType !== 'identity') Object.assign(current, nextTarget)
      }
      handledKeys.add(key)
    }
  }
  return { info, handledKeys }
}
