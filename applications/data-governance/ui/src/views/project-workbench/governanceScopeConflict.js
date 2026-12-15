/**
 * 治理待办「建模范围冲突」归一化明细的口径（唯一实现，2026-09-21 用户要求）。
 *
 * 场景：建完模后把参与建模的对象/若干字段排除出建模范围，平台会为**每一处引用**各生成一条
 * 「本体属性来源引用了不参与本体建模的字段。」待办，列表被同类项刷满。
 * 归一化后：左侧只有一条「N 处本体定义引用了不参与本体建模的来源」，右侧给逐条明细，
 * 每行可 AI 处理 / 移除该属性 / 移除该关系 / 定位。
 *
 * 明细行的字段由后端 `app/api/ontology/field_mapping.py::_build_scope_reference_rows()` 产出，
 * 本模块只做展示口径归一（标签、动作、总数），改任一侧都要同步另一侧。
 */
import { t } from '@/i18n'


export const SCOPE_OWNER_KIND_LABELS = {
  identity_rule: t('对象身份规则'),
  attribute_source: t('本体属性'),
  relationship_source: t('本体关系'),
  field_mapping: t('字段映射'),
  mapping_rule: t('映射规则'),
}

/** 行级动作 → 按钮文案（未列出的动作不渲染按钮；ai 固定为「AI 处理」）。 */
export const SCOPE_ROW_ACTION_LABELS = {
  remove_attribute: t('移除该属性'),
  remove_relationship: t('移除该关系'),
  edit_relationship: t('编辑关联映射'),
  adjust_scope: t('调整此来源范围'),
  locate_object: t('打开对象'),
  locate_mapping: t('定位属性'),
  recompile_rules: t('重新编译规则'),
}

/** 以服务端动作列表为准；旧的仅 AI/删除关系读面补齐人工入口。 */
export function scopeReferenceActions(source = {}) {
  const explicit = Array.isArray(source.actions) ? source.actions : null
  let actions = explicit ? [...new Set(explicit.map(String))] : []
  if (source.owner_kind === 'relationship_source') {
    const legacy = actions.length > 0 && actions.every(action => ['ai', 'remove_relationship'].includes(action))
    if (!explicit) actions = ['edit_relationship', 'adjust_scope', 'ai', 'remove_relationship']
    else if (legacy) actions = ['edit_relationship', 'adjust_scope', 'ai', ...actions]
  } else if (!explicit || !actions.length) {
    actions = ['ai']
  }
  const supported = new Set(['ai', ...Object.keys(SCOPE_ROW_ACTION_LABELS)])
  const filtered = [...new Set(actions)].filter(action => supported.has(action))
  // 删除动作保留，但始终排在可修改、可定位动作之后。
  return [...filtered.filter(action => !action.startsWith('remove_')),
    ...filtered.filter(action => action.startsWith('remove_'))]
}

/** 是否是「建模范围冲突归一化」待办（后端 issue_kind 标记）。 */
export function isScopeReferenceTodo(item = {}) {
  return String(item?.issue_kind || '').trim() === 'excluded_source_reference'
}

/** 明细行（含每行可用动作），过滤掉没有稳定 key 的脏行。 */
export function scopeReferenceRows(item = {}) {
  if (!isScopeReferenceTodo(item)) return []
  const details = Array.isArray(item?.target_details) ? item.target_details : []
  return details
    .map(detail => {
      const source = detail && typeof detail === 'object' ? detail : {}
      const ownerKind = String(source.owner_kind || '').trim()
      return {
        key: String(
          source.key
          || `${ownerKind}:${source.owner_key || ''}:${source.source_label || source.source_resource_key || ''}`,
        ).trim(),
        ownerKind,
        ownerKindLabel: SCOPE_OWNER_KIND_LABELS[ownerKind] || t('本体定义'),
        ownerLabel: String(source.owner_label || source.owner_key || t('未命名')).trim(),
        sourceLabel: String(source.source_label || source.source_resource_key || '').trim() || t('未知来源'),
        message: String(source.message || '').trim(),
        actions: scopeReferenceActions(source),
      }
    })
    .filter(row => row.key)
}

/** 明细总数（后端会截断行数，标题按总数说，避免"只看到 200 条"误导）。 */
export function scopeReferenceTotal(item = {}) {
  const total = Number(item?.target_details_total || 0)
  if (Number.isFinite(total) && total > 0) return total
  return scopeReferenceRows(item).length
}
