/**
 * 本体治理待办右侧「逐条处理」行的**纯函数**构造器（2026-10-15）。
 *
 * 为什么单独成文件：发布检查弹框里每个检查项右侧都应该是「一行一个问题 + 行内动作按钮」，
 * 但历史上有一批条目只把 `targets` 平铺成标签（用户真机反馈「右侧没有列出每一行、也没有行内按钮」）。
 * 这些构造规则是纯数据映射（输入待办条目 → 输出行），放在组件里没法测；抽到这里后
 * `frontend/tests/governanceTodoRowBuilders.test.js` 直接锁住形状。
 */
import { t } from '@/i18n'


/** 属性引用的源字段在当前 Schema 里不存在（对象键.属性键）。 */
export const ATTRIBUTE_SOURCE_REF_ISSUE_KINDS = Object.freeze([
  'invalid_attribute_source_field_refs',
  'attribute_source_field_refs_invalid',
])

/** 「本体模型尚未落库字段映射」这类对象级聚合事实（targets 只是一个计数）。 */
export const MAPPING_MISSING_ISSUE_KINDS = Object.freeze([
  'missing_field_mappings',
])

/**
 * 属性级来源引用失效 → 每行一个属性（同一个键可能重复出现，按 key 去重）。
 * 行形状与通用 `detailRows` 兼容：`targetType='attribute'` + `entityKey`/`targetKey`，
 * 组件据此渲染「编辑属性」按钮（打开属性编辑、重绑来源字段）。
 */
export function attributeSourceRefRows(item = {}, t = value => value) {
  const kind = String(item?.issue_kind || '').toLowerCase()
  if (!ATTRIBUTE_SOURCE_REF_ISSUE_KINDS.includes(kind)) return []
  const seen = new Set()
  const rows = []
  for (const raw of Array.isArray(item.targets) ? item.targets : []) {
    const text = String(raw || '').trim()
    if (!text) continue
    const at = text.lastIndexOf('.')
    if (at <= 0) continue
    const entityKey = text.slice(0, at).trim()
    const attributeKey = text.slice(at + 1).trim()
    if (!entityKey || !attributeKey) continue
    const key = `${entityKey}.${attributeKey}`
    if (seen.has(key)) continue
    seen.add(key)
    const label = /[\u4e00-\u9fff]/.test(entityKey)
      ? entityKey
      : t('{0} · {1}', [t('未命名对象'), entityKey])
    rows.push({
      key: `attribute:${key}`,
      targetType: 'attribute',
      targetKey: attributeKey,
      entityKey,
      label: `${label} · ${attributeKey}`,
      reason: t('引用的来源字段在当前项目 Schema 里不存在，映射/校验/同步都用不了'),
    })
  }
  return rows
}

/**
 * 「本体模型尚未落库字段映射」→ 至少给一行 + 「查看字段覆盖」落点（targets 只是计数，拆不出字段行）。
 * 返回字段行形状（`tableName`/`fieldName` 为空表示"整对象范围"）。
 */
export function mappingMissingCoverageRows(item = {}, t = value => value) {
  const kind = String(item?.issue_kind || '').toLowerCase()
  if (!MAPPING_MISSING_ISSUE_KINDS.includes(kind)) return []
  const label = String(item?.table_label || item?.field_label || '').trim()
  return [{
    key: `coverage:${kind}`,
    label: label || t('来源字段 → 本体属性的映射还没落库'),
    tableName: '',
    fieldName: '',
  }]
}

/**
 * 本体「还没落库」的空态聚合项（域/对象/属性）：没有可编辑的既有目标，但**同样要给一行 + 按钮**
 * （用户 2026-10-15：每个检查项右侧都要逐行列出、每行都有动作，不能只平铺标签）。
 * 行自带 `emit`/`actionLabel`：组件按它直接派发（AI 处理），不依赖 targetType 的默认动作。
 */
export const ONTOLOGY_EMPTY_STATE_ISSUE_KINDS = Object.freeze({
  missing_domains: t('业务域'),
  missing_entities: t('对象'),
  missing_attributes: t('属性'),
})

export function ontologyEmptyStateRows(item = {}, t = value => value) {
  const kind = String(item?.issue_kind || '').toLowerCase()
  const subject = ONTOLOGY_EMPTY_STATE_ISSUE_KINDS[kind]
  if (!subject) return []
  return [{
    key: `empty:${kind}`,
    label: t('本体模型还没落库{0}', [t(subject)]),
    reason: String(item?.detail || '').trim() || t('先按本体依据补齐，再重新检查'),
    actionLabel: t('AI 处理'),
    emit: { action: 'ai' },
  }]
}
