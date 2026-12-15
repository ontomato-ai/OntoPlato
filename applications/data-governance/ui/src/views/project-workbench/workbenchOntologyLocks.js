/**
 * 本体锁定（业务域 / 对象 / 属性 / 关系）的前端键口径与「有效锁」判定。
 *
 * 口径事实源：`docs/architecture/2026-10-01-本体锁定与写门禁口径.md`；
 * 后端：`backend/services/ontology_locks.py`（写门禁）+ `backend/app/api/ontology/locks.py`（REST）。
 *
 * ⚠️ 键口径必须与后端逐字一致，否则会出现「UI 显示没锁、写入照样被整批拒绝」：
 * - 业务域 domain_key
 * - 对象   entity_key（缺省回落 class_name）
 * - 属性   `entity_key.attr_key`
 * - 关系   relationship_key
 *
 * 有效锁 = 自身被锁 ∪ 任一祖先被锁（域 → 对象 → 属性）；关系只按自身判定。
 * 前端只做**展示与按钮形态**，真正的写门禁永远在后端（AI 与 UI 一视同仁）。
 */
import { t } from '@/i18n'


export const ONTOLOGY_LOCK_DOMAIN = 'domain'
export const ONTOLOGY_LOCK_ENTITY = 'entity'
export const ONTOLOGY_LOCK_ATTRIBUTE = 'attribute'
export const ONTOLOGY_LOCK_RELATIONSHIP = 'relationship'

/** 本体树节点类型 → 锁目标类型（其余节点如关系分组、映射规则节点不可锁）。 */
const LOCK_TYPE_BY_NODE_TYPE = {
  'ontology-domain': ONTOLOGY_LOCK_DOMAIN,
  'ontology-object': ONTOLOGY_LOCK_ENTITY,
  'ontology-attribute': ONTOLOGY_LOCK_ATTRIBUTE,
  'ontology-relation': ONTOLOGY_LOCK_RELATIONSHIP,
}

const LOCK_TYPE_LABEL = {
  domain: t('业务域'),
  entity: t('本体对象'),
  attribute: t('属性'),
  relationship: t('本体关系'),
}

export function ontologyLockTypeLabel(targetType = '') {
  return LOCK_TYPE_LABEL[String(targetType)] || t('锁定项')
}

export function isLockableOntologyNode(node = {}) {
  const data = node?.dataRef || node
  const type = String(data?.nodeType || '')
  return Boolean(LOCK_TYPE_BY_NODE_TYPE[type])
}

/** 稳定锁键（前端内部比较用，与后端格式无关）。 */
export function ontologyLockKey(targetType = '', targetKey = '') {
  return `${String(targetType)}${String(targetKey)}`
}

function firstText(...values) {
  for (const value of values) {
    const text = String(value ?? '').trim()
    if (text) return text
  }
  return ''
}

/**
 * 把一个本体树节点解析成锁目标。
 * 返回 `{ target_type, target_key, label }`；不可锁或键缺失时返回 null。
 */
export function resolveOntologyLockTarget(node = {}) {
  const data = node?.dataRef || node
  const nodeType = String(data?.nodeType || '')
  const targetType = LOCK_TYPE_BY_NODE_TYPE[nodeType]
  if (!targetType) return null
  const payload = data?.payload || {}
  const label = String(data?.title || payload.class_alias || payload.alias || payload.name || '').trim()

  if (targetType === ONTOLOGY_LOCK_DOMAIN) {
    const key = firstText(data?.domainKey, payload.domain_key, payload.domainKey, payload.id)
    return key ? { target_type: targetType, target_key: key, label: label || key } : null
  }
  const entityKey = firstText(
    payload.entity_key,
    payload.entityKey,
    data?.classKey,
    data?.className,
    payload.class_name,
    payload.className,
    payload.name,
  )
  if (targetType === ONTOLOGY_LOCK_ENTITY) {
    return entityKey ? { target_type: targetType, target_key: entityKey, label: label || entityKey } : null
  }
  if (targetType === ONTOLOGY_LOCK_ATTRIBUTE) {
    const attrKey = firstText(
      payload.attr_key,
      payload.attribute_key,
      payload.attributeKey,
      data?.attributeName,
      payload.name,
      payload.name_en,
      payload.display_name,
    )
    if (!entityKey || !attrKey) return null
    return { target_type: targetType, target_key: `${entityKey}.${attrKey}`, label: label || attrKey, entity_key: entityKey }
  }
  const relationKey = firstText(
    data?.relationKey,
    payload.relationship_key,
    payload.relation_key,
    payload.id,
    payload.relation_id,
  )
  return relationKey ? { target_type: targetType, target_key: relationKey, label: label || relationKey } : null
}

function lockIndex(locks = []) {
  const index = new Map()
  for (const lock of locks || []) {
    const type = String(lock?.target_type || '')
    const key = String(lock?.target_key || '')
    if (!type || !key) continue
    index.set(ontologyLockKey(type, key), lock)
  }
  return index
}

function isCascading(lock) {
  return lock?.cascade !== false
}

/**
 * 节点的锁定状态（含继承）。
 * 返回 `{ scope: 'self' | 'domain' | 'entity', lock, target }`；未锁返回 null。
 * `scope !== 'self'` 表示"随上级锁定"——此时**不能单独解锁**（后端也会拦）。
 */
export function resolveOntologyNodeLock(node = {}, locks = []) {
  const target = resolveOntologyLockTarget(node)
  if (!target) return null
  const index = lockIndex(locks)
  const self = index.get(ontologyLockKey(target.target_type, target.target_key))
  if (self) return { scope: 'self', lock: self, target }

  if (target.target_type === ONTOLOGY_LOCK_ENTITY || target.target_type === ONTOLOGY_LOCK_ATTRIBUTE) {
    const entityKey = target.target_type === ONTOLOGY_LOCK_ENTITY
      ? target.target_key
      : firstText(target.entity_key)
    const entityLock = entityKey ? index.get(ontologyLockKey(ONTOLOGY_LOCK_ENTITY, entityKey)) : null
    if (entityLock && isCascading(entityLock)) return { scope: 'entity', lock: entityLock, target }
  }
  if (target.target_type === ONTOLOGY_LOCK_ATTRIBUTE || target.target_type === ONTOLOGY_LOCK_ENTITY) {
    const data = node?.dataRef || node
    const payload = data?.payload || {}
    const domainLockKey = firstText(data?.domainKey, payload.domain_key, payload.domainKey)
    const domainLock = domainLockKey ? index.get(ontologyLockKey(ONTOLOGY_LOCK_DOMAIN, domainLockKey)) : null
    if (domainLock && isCascading(domainLock)) return { scope: 'domain', lock: domainLock, target }
  }
  return null
}

/** 行内按钮形态：`unlock` = 自身被锁可解锁；`inherited` = 随上级锁定（按钮禁用 + 解释）。 */
export function resolveOntologyLockAction(node = {}, locks = []) {
  const state = resolveOntologyNodeLock(node, locks)
  if (!state) return { action: 'lock', locked: false, inherited: false, state: null }
  if (state.scope === 'self') return { action: 'unlock', locked: true, inherited: false, state }
  return { action: 'unlock', locked: true, inherited: true, state }
}

/** 被继承锁定时给用户的解释与出路。 */
export function ontologyInheritedLockHint(state = null) {
  const scope = String(state?.scope || '')
  const reason = String(state?.lock?.reason || '').trim()
  const owner = scope === 'domain' ? t('所属业务域') : t('所属本体对象')
  return t('随{0}锁定{1}，请先解锁{2}。', [owner, reason ? `（${reason}）` : '', owner])
}

/**
 * 画布节点 / 详情浮框里的条目**没有树节点**（只有类对象、属性对象、业务域的 key）。
 * 这里按同一份键口径把它们包成树节点形状，再交给 `resolveOntologyNodeLock` 判定 ——
 * **判定只有那一份**，本函数只做形状适配。
 *
 * 来历（用户 2026-10-14）：「已锁定的对象、属性、业务域等，是否应该在画布、浮框中也有所显示？」
 * ——此前只有左侧资源树挂「已锁定 / 随上级锁」胶囊，图谱节点与详情浮框看不出来。
 *
 * `kind`：`domain` | `entity` | `attribute`
 */
export function ontologyItemLockNode(kind = '', item = {}) {
  const type = String(kind || '')
  if (type === 'domain') {
    const domainKey = firstText(item.domainKey, item.domain_key, item.key, item.id)
    return domainKey ? { nodeType: 'ontology-domain', domainKey, payload: item } : null
  }
  if (type === 'entity') {
    const className = firstText(item.class_name, item.className, item.entity_key, item.entityKey, item.key)
    if (!className) return null
    return {
      nodeType: 'ontology-object',
      className,
      domainKey: firstText(item.domainKey, item.domain_key, item.domain_id, item.domain),
      payload: item,
    }
  }
  if (type === 'attribute') {
    const entityKey = firstText(item.class_name, item.className, item.entity_key, item.entityKey, item.classKey)
    const attrKey = firstText(
      item.attr_key, item.attribute_key, item.attributeKey, item.name, item.name_en, item.display_name,
    )
    if (!entityKey || !attrKey) return null
    return {
      nodeType: 'ontology-attribute',
      className: entityKey,
      attributeName: attrKey,
      domainKey: firstText(item.domainKey, item.domain_key, item.domain_id, item.domain),
      payload: item,
    }
  }
  return null
}

/** 有效锁（含继承）。树、画布、浮框**共用这一个入口**，不另写判定。 */
export function resolveOntologyItemLock(kind = '', item = {}, locks = []) {
  const node = ontologyItemLockNode(kind, item)
  return node ? resolveOntologyNodeLock(node, locks) : null
}

/** 锁状态的**一句话**（画布徽标 / 浮框行共用同一份文案口径；未锁返回「未锁定」）。 */
export function ontologyLockSummary(state = null) {
  if (!state) return t('未锁定')
  const scope = String(state?.scope || '')
  const reason = String(state?.lock?.reason || '').trim()
  const where = scope === 'self'
    ? t('已锁定')
    : (scope === 'domain' ? t('随业务域锁定') : t('随本体对象锁定'))
  return reason ? t('{0}（{1}）', [where, reason]) : where
}

/**
 * 把勾选的树节点 key 批量解析成锁目标（去重，保持树序）。
 * 只认本体树节点；命中不了目标的 key 直接跳过，不猜。
 */
export function collectOntologyLockTargetsByKeys(treeData = [], keys = []) {
  const wanted = new Set((keys || []).map(key => String(key)))
  if (!wanted.size) return []
  const targets = []
  const seen = new Set()
  const walk = nodes => {
    for (const node of nodes || []) {
      if (wanted.has(String(node?.key || ''))) {
        const target = resolveOntologyLockTarget(node)
        if (target) {
          const key = ontologyLockKey(target.target_type, target.target_key)
          if (!seen.has(key)) {
            seen.add(key)
            targets.push({ target_type: target.target_type, target_key: target.target_key, label: target.label })
          }
        }
      }
      if (node?.children?.length) walk(node.children)
    }
  }
  walk(treeData)
  return targets
}

/** 在整棵树里按锁目标反查节点（锁定清单要显示中文名与位置）。 */
export function findOntologyNodeByLock(treeData = [], lock = {}) {
  const type = String(lock?.target_type || '')
  const key = String(lock?.target_key || '')
  if (!type || !key) return null
  let hit = null
  const walk = (nodes, ancestors = []) => {
    for (const node of nodes || []) {
      if (hit) return
      const target = resolveOntologyLockTarget(node)
      if (target && target.target_type === type && target.target_key === key) {
        hit = { node, ancestors }
        return
      }
      if (node?.children?.length) walk(node.children, [...ancestors, node])
    }
  }
  walk(treeData)
  return hit
}

/** 锁定清单的展示行：中文名 + 类型 + 上级路径 + 原因/时间。 */
export function buildOntologyLockRows(locks = [], treeData = []) {
  return (locks || []).map(lock => {
    const found = findOntologyNodeByLock(treeData, lock)
    const path = (found?.ancestors || [])
      .map(item => String(item?.title || '').trim())
      .filter(Boolean)
    return {
      ...lock,
      label: String(found?.node?.title || '').trim() || String(lock?.target_key || ''),
      type_label: ontologyLockTypeLabel(lock?.target_type),
      path_text: path.join(' / '),
      allow_extend: Boolean(lock?.allow_extend),
      cascade: lock?.cascade !== false,
    }
  })
}
