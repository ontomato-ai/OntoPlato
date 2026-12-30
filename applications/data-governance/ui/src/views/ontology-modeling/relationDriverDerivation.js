/**
 * 关系数据「由哪一端对象、哪张来源表产生」的确定性推导。
 *
 * 背景（用户 2026-10-10 拍板）：关系编辑弹框里的「关系记录所在侧 / 所在表」不再让用户填，
 * 所以这两件事必须由系统算得又对又稳定——它决定发布时从哪张表读行、产出多少条关系数据。
 *
 * 口径与后端 `backend/services/ontology_generation_service.py::join_key_endpoints` 一致：
 * - `materialization_driver.side` 表示**哪一端对象持有外键**（`to` = 目标对象持有）；
 * - `materialization_driver.table` 是**外键在哪张表上**的物理事实，与连接条件写在哪一侧无关；
 * - 被引用的一端，它的连接字段就是**自己的身份字段**（主键）；持外键的一端则不是。
 *
 * 所以判据是：
 *   ① 源对象的连接字段是它自己的身份字段 ⇒ 目标对象持外键 ⇒ side='to'；
 *   ② 目标对象的连接字段是它自己的身份字段 ⇒ 源对象持外键 ⇒ side='from'；
 *   ③ 两端都像主键、都不像（自连接 / 非键连接）⇒ 保留原 side，不猜。
 */

/** 表名比较：忽略大小写与首尾空白（同库同名表的写法差异） */
export function sameTableName(left, right) {
  const a = String(left || '').trim().toLowerCase()
  const b = String(right || '').trim().toLowerCase()
  return Boolean(a) && a === b
}

/**
 * 对象的身份字段集合：`identity_rule.source_key_fields`（裸字段名）
 * + `id_expression` 里 `{表.字段}` 形式出现的字段名。
 */
export function collectIdentityFields(identityRule = {}) {
  const rule = identityRule || {}
  const fields = new Set()
  for (const name of (rule.source_key_fields || rule.sourceKeyFields || [])) {
    const value = String(name || '').trim()
    if (value) fields.add(value)
  }
  const expression = String(rule.id_expression || rule.idExpression || '')
  for (const match of expression.matchAll(/\{\s*[^.{}]+\s*\.\s*([^{}]+?)\s*\}/g)) {
    const value = String(match[1] || '').trim()
    if (value) fields.add(value)
  }
  return fields
}

/** 连接条件里哪一侧对应这个对象的主来源表（'from' / 'to' / '' 解析不出） */
export function joinSideForTable(sourceTable, row) {
  if (!sourceTable || !row) return ''
  if (sameTableName(sourceTable, row.from_table)) return 'from'
  if (sameTableName(sourceTable, row.to_table)) return 'to'
  return ''
}

/** 该端的连接字段是不是它自己的身份字段（是 ⇒ 这一端是「被引用」的一方） */
function sideHoldsIdentity(descriptor = {}, field) {
  const name = String(field || '').trim()
  if (!name) return false
  const fields = descriptor.identityFields instanceof Set
    ? descriptor.identityFields
    : collectIdentityFields(descriptor.identityRule)
  return fields.has(name)
}

/**
 * 推「哪一端持外键」（side）。
 * @param {object|null} row 第一条完整的连接条件（from_table/from_field/to_table/to_field）
 * @param {'from'|'to'|undefined} storedSide 规则里已有的 side：判不出来时保留它
 * @param {{sourceTable?:string, identityFields?:Set<string>}} from 源对象
 * @param {{sourceTable?:string, identityFields?:Set<string>}} to 目标对象
 */
export function deriveDriverSide({ row, storedSide, from = {}, to = {} } = {}) {
  const fallback = storedSide === 'to' ? 'to' : 'from'
  if (!row) return fallback
  // 连接条件的左右只是书写顺序，先按「对象主来源表」把两端对上
  const fromSide = joinSideForTable(from.sourceTable, row) || 'from'
  const toSide = fromSide === 'from' ? 'to' : 'from'
  const fromField = fromSide === 'from' ? row.from_field : row.to_field
  const toField = toSide === 'to' ? row.to_field : row.from_field
  const fromIsIdentity = sideHoldsIdentity(from, fromField)
  const toIsIdentity = sideHoldsIdentity(to, toField)
  if (fromIsIdentity && !toIsIdentity) return 'to'
  if (toIsIdentity && !fromIsIdentity) return 'from'
  return fallback
}

/** 取连接条件里某一侧的物理表信息 */
function joinSideMeta(row, side) {
  return side === 'to'
    ? { table: row.to_table, datasource_id: row.to_datasource_id, schema_name: row.to_schema_name, table_ref: row.to_table_ref }
    : { table: row.from_table, datasource_id: row.from_datasource_id, schema_name: row.from_schema_name, table_ref: row.from_table_ref }
}

/**
 * 取「持外键那一端对象的主来源表」在连接条件里的那一侧（含数据来源/库表元数据）。
 * 对象主来源表不在连接条件里（桥表、多跳）时，退回按 side 取对应端。
 */
export function driverTableForSide({ side, row, from = {}, to = {} } = {}) {
  if (!row) return null
  const objectTable = side === 'to' ? to.sourceTable : from.sourceTable
  if (objectTable) {
    const matchedSide = joinSideForTable(objectTable, row)
    if (matchedSide) return joinSideMeta(row, matchedSide)
  }
  return joinSideMeta(row, side === 'to' ? 'to' : 'from')
}

/**
 * 一次算完 side 与驱动表。
 * @returns {{side:'from'|'to', target:null|{table:string,datasource_id:any,schema_name:string,table_ref:string}}}
 */
export function deriveRelationDriver({ row, storedSide, from = {}, to = {} } = {}) {
  const side = deriveDriverSide({ row, storedSide, from, to })
  return { side, target: row ? driverTableForSide({ side, row, from, to }) : null }
}
