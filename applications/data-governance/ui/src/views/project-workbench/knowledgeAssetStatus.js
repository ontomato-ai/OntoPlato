/**
 * 知识资产的状态与「本体落点」口径（2026-09-19 用户拍板「先做 1 和 2」）。
 *
 * 两件事必须分清，前端只认后端给的口径、不自己猜：
 *
 * - **状态**（`status`）是人的决定：`candidate` 候选 / `deprecated` 已废弃；`adopted` 由平台按落点维护，
 *   人工不能直接写。
 * - **落点**（`adoption.targets`）是事实：本体对象/属性/关系/业务域/映射规则引用了这条知识资产，
 *   它就真的被用上了。事实来自 `ontology_knowledge_references`，后端实时聚合。
 *
 * 对外只展示一个词：`effective_status`（已废弃 > 已采纳 > 候选）。
 * 老接口没有 adoption 时降级：按已有 `ontologyReferences` 判断，不把「读不到」当成「没落点」以外的结论。
 */
import { t } from '@/i18n'


export const KNOWLEDGE_STATUS_LABELS = Object.freeze({
  candidate: t('候选'),
  adopted: t('已采纳'),
  deprecated: t('已废弃'),
})

export const KNOWLEDGE_STATUS_TONES = Object.freeze({
  candidate: 'default',
  adopted: 'green',
  deprecated: 'red',
})

export const KNOWLEDGE_TARGET_TYPE_LABELS = Object.freeze({
  object: t('本体对象'),
  attribute: t('本体属性'),
  relation: t('本体关系'),
  relationship: t('本体关系'),
  domain: t('业务域'),
  mapping_rule: t('映射规则'),
})

export const KNOWLEDGE_REFERENCE_ROLE_LABELS = Object.freeze({
  object_definition: t('对象定义依据'),
  attribute_semantics: t('属性语义依据'),
  relationship_evidence: t('关系依据'),
  domain_semantics: t('业务域语义依据'),
  mapping_evidence: t('映射依据'),
})

function normalizeStatusValue(value) {
  return String(value || '').trim().toLowerCase()
}

/** 后端可能给 snake_case（服务层）或 camelCase（前端历史字段），两种都收。 */
function adoptionPayload(item = {}) {
  return item.adoption || item.knowledgeAdoption || {}
}

function targetTypeLabel(target = {}) {
  const type = normalizeStatusValue(target.targetType || target.target_type)
  return target.targetTypeLabel
    || target.target_type_label
    || KNOWLEDGE_TARGET_TYPE_LABELS[type]
    || type
    || t('本体目标')
}

function referenceRoleLabel(target = {}) {
  const role = String(target.referenceRole || target.reference_role || '').trim()
  return target.referenceRoleLabel
    || target.reference_role_label
    || KNOWLEDGE_REFERENCE_ROLE_LABELS[role]
    || role
    || t('建模依据')
}

/** 落点统一成前端既有的 camelCase target 形状（className/relationKey 供「打开本体目标」用）。 */
export function normalizeKnowledgeTargets(item = {}) {
  const raw = adoptionPayload(item).targets
  if (!Array.isArray(raw)) return []
  return raw
    .map(target => {
      if (!target || typeof target !== 'object') return null
      const targetType = normalizeStatusValue(target.targetType || target.target_type)
      const targetKey = String(target.targetKey || target.target_key || '').trim()
      if (!targetType || !targetKey) return null
      const normalized = {
        targetType,
        targetKey,
        targetTypeLabel: targetTypeLabel(target),
        referenceRole: String(target.referenceRole || target.reference_role || '').trim(),
        referenceRoleLabel: referenceRoleLabel(target),
        ontologyId: target.ontologyId ?? target.ontology_id ?? null,
        confidence: target.confidence,
        reason: target.reason || '',
      }
      if (targetType === 'attribute' && targetKey.includes('.')) {
        normalized.className = targetKey.split('.')[0]
        normalized.attributeName = targetKey.split('.').slice(1).join('.')
      } else if (targetType === 'object') {
        normalized.className = targetKey
      } else if (targetType === 'relation' || targetType === 'relationship') {
        normalized.relationKey = targetKey
        normalized.relationName = target.relationName || target.relation_name || targetKey
      }
      return normalized
    })
    .filter(Boolean)
}

/** 落点一句话摘要：给树/图/详情复用的同一句话，避免各处各写一套。 */
export function knowledgeAdoptionSummary(targets = []) {
  const list = Array.isArray(targets) ? targets : []
  if (!list.length) return t('暂无本体落点')
  const head = list
    .slice(0, 3)
    .map(target => t('{0}「{1}」', [target.targetTypeLabel || t('本体目标'), target.targetKey]))
    .join('、')
  const more = list.length > 3 ? t(' 等 {0} 处', [list.length]) : ''
  return `${head}${more}`
}

/**
 * 状态口径。`effectiveStatus` 优先用后端给的 `effective_status`；
 * 后端没给时才按「已废弃 > 有落点 > 候选」自己推，规则与后端 `knowledge_adoption.effective_status` 一致。
 */
export function knowledgeAssetStatus(item = {}) {
  const status = normalizeStatusValue(item.status) || 'candidate'
  const targets = normalizeKnowledgeTargets(item)
  const explicitEffective = normalizeStatusValue(item.effectiveStatus || item.effective_status)
  const adopted = targets.length > 0 || adoptionPayload(item).adopted === true
  const effectiveStatus = explicitEffective
    || (status === 'deprecated' ? 'deprecated' : adopted ? 'adopted' : 'candidate')
  return {
    status,
    statusLabel: item.statusLabel || item.status_label || KNOWLEDGE_STATUS_LABELS[status] || status,
    effectiveStatus,
    effectiveLabel: item.effectiveStatusLabel
      || item.effective_status_label
      || KNOWLEDGE_STATUS_LABELS[effectiveStatus]
      || effectiveStatus,
    tone: KNOWLEDGE_STATUS_TONES[effectiveStatus] || 'default',
    adopted: effectiveStatus === 'adopted',
    deprecated: effectiveStatus === 'deprecated',
    candidate: effectiveStatus === 'candidate',
    targetCount: targets.length,
    targets,
    adoptionSummary: knowledgeAdoptionSummary(targets),
  }
}

function emptyKnowledgeReferences() {
  return {
    referenced: false,
    referenceCount: 0,
    classNames: [],
    relationKey: '',
    relationName: '',
    targets: [],
    rows: [],
  }
}

/**
 * 落点 → 前端既有「本体引用」结构（`referenced/classNames/relationKey/targets`）。
 * 用于没有单独加载引用索引时的兜底：后端列表接口已经把落点回给每条资产。
 */
export function knowledgeReferencesFromAdoption(item = {}) {
  const targets = normalizeKnowledgeTargets(item)
  if (!targets.length) return emptyKnowledgeReferences()
  return {
    referenced: true,
    referenceCount: targets.length,
    classNames: targets.filter(target => target.className).map(target => target.className),
    relationKey: targets.find(target => target.relationKey)?.relationKey || '',
    relationName: targets.find(target => target.relationName)?.relationName || '',
    targets,
    rows: [],
  }
}

/** 优先用引用索引（含 metadata/confidence），缺索引时退回资产自带的落点事实。 */
export function resolveKnowledgeReferences(item = {}, indexed = null) {
  const fallback = knowledgeReferencesFromAdoption(item)
  if (indexed && Number(indexed.referenceCount || 0) > 0) {
    return fallback.targets.length
      ? { ...indexed, targets: fallback.targets, classNames: fallback.classNames.length ? fallback.classNames : indexed.classNames }
      : indexed
  }
  return fallback
}
