/**
 * 关系「连接字段」的确定性推荐（2026-10-10 用户）：
 * 「当切换到按来源数据生成后，如果之前没有关联字段，第一次填的时候是否应该系统推荐？包括代码确定性推荐？」
 *
 * 推荐本身**不在这里算**——后端已有唯一实现
 * （`services/ontology_relationship_validation.draft_semantic_only_materialization_rule`，
 * 优先级：已核验来源关系事实 > 表间声明外键 > 两端表上的同名键列 > 依据里的中间关联表），
 * 通过 `POST /v1/ontology/relationship-rule/draft` 暴露。这里只做**纯解析与判定**，便于单测：
 *  - 把后端给的一行 `join_condition` 拆成 join_rows；
 *  - 判断当前表单是否"值得请求推荐"（来源关系 + 连接字段还空着）；
 *  - 把 basis 代码翻成用户看得懂的词（返回的是 i18n key，本模块不碰 i18n 运行时）。
 */
import { t } from '@/i18n'


/** `a.b = c.d AND e.f = g.h` → join_rows（与弹框里手填的表单结构一致） */
export function parseDraftJoinRows(joinCondition = '') {
  return String(joinCondition || '')
    .split(/\s+AND\s+/i)
    .map(item => {
      const match = item.match(/([\w.\u4e00-\u9fff-]+)\s*\.\s*([\w.\u4e00-\u9fff-]+)\s*=\s*([\w.\u4e00-\u9fff-]+)\s*\.\s*([\w.\u4e00-\u9fff-]+)/)
      if (!match) return null
      return {
        from_table: match[1],
        from_field: match[2],
        to_table: match[3],
        to_field: match[4],
      }
    })
    .filter(Boolean)
}

/**
 * 是否值得请求推荐：来源关系、还没有任何"完整"的连接条件，且第一行也没被用户填过字段。
 * 用户自己填过（哪怕只有一半）就不要再覆盖他的输入。
 */
export function needsJoinDraft(joinRows = []) {
  const rows = Array.isArray(joinRows) ? joinRows : []
  const complete = rows.some(row => row?.from_table && row?.from_field && row?.to_table && row?.to_field)
  if (complete) return false
  const first = rows[0] || {}
  return !String(first.from_field || '').trim() && !String(first.to_field || '').trim()
}

/**
 * 解析后端草稿：可绑定时返回连接行与驱动表；不可绑定或没有可用连接条件时返回 null。
 * @returns {{rows:Array, driverSide:'from'|'to', driverTable:string, requiresValidation:boolean}|null}
 */
export function parseRuleDraft(draft = {}) {
  if (!draft || draft.available !== true) return null
  const rule = draft.relationship_rule || {}
  const rows = parseDraftJoinRows(rule.join_condition)
  if (!rows.length) return null
  const driver = rule.materialization_driver || {}
  return {
    rows,
    driverSide: driver.side === 'to' ? 'to' : 'from',
    driverTable: String(driver.table || '').trim(),
    requiresValidation: draft.requires_validation === true,
  }
}

/** 推荐依据（后端 basis 代码）→ i18n key（中文原文）；认不出的代码原样返回，避免吞信息 */
export function joinDraftBasisKey(basis = '') {
  const key = String(basis || '').trim()
  return {
    verified_source_fact: t('已核验的来源事实'),
    declared_foreign_key: t('表间声明外键'),
    endpoint_key_column: t('两端表上的同名键列'),
    bridge_table: t('依据里的中间关联表'),
    multi_table_merge_local_key: t('多表合一的同源键列'),
  }[key] || key
}

/** 把草稿里的连接行写成弹框的表单行（保留空白行的其它字段默认值，别丢表元数据字段） */
export function buildJoinDraftRows(parsed, blankRow = {}) {
  const rows = Array.isArray(parsed?.rows) ? parsed.rows : []
  if (!rows.length) return []
  return rows.map(row => ({ ...blankRow, ...row }))
}

/**
 * 取出草稿本体。请求封装在不同调用点可能返回 `{data: BaseResponse}` / `BaseResponse` / 草稿本身，
 * 这里统一剥两层，避免"拿到的是包装壳、字段全空"（2026-10-10 实测踩过一次：
 * 因为只剥了一层，available=true 的草稿被判成空，连接字段一直没被推荐填上）。
 */
export function unwrapDraftPayload(response) {
  const first = response?.data ?? response
  const second = first?.data ?? first
  return second && typeof second === 'object' && !Array.isArray(second) ? second : {}
}

/**
 * 选一条用户看得懂的"为什么没有推荐"原因：跳过带代码标识（snake_case）的那类机器话术。
 * 全都不可读时返回空串，由调用方给一句通用说明。
 */
export function pickPlainReason(reasons = []) {
  const list = Array.isArray(reasons) ? reasons : []
  const plain = list.find(item => {
    const text = String(item || '').trim()
    if (!text) return false
    return !/[a-z][a-z0-9]*_[a-z0-9_]+/i.test(text)
  })
  return String(plain || '').trim()
}
