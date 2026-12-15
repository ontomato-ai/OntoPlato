import { isSystemGeneratedIdentity } from '../systemIdentityEditor.js'

const key = value => String(value ?? '').trim().toLowerCase()
export const sourceFields = table => table.fields.filter(f => !/^_*datagov_|^source_row_id$/i.test(f.name))
export const copyPlan = plan => JSON.parse(JSON.stringify(plan))

const isPlainObject = value => Boolean(value) && typeof value === 'object' && !Array.isArray(value)

/**
 * Older saved compositions can omit fields added by newer canvas versions.
 * Normalize them before the toolbar reads the plan, so editing an old draft
 * does not fail on `Object.entries(undefined)` / `Object.values(undefined)`.
 */
export function normalizeUnionPlan(previous) {
  const plan = copyPlan(previous || {})
  plan.version = 2
  plan.kind = plan.kind === 'join' ? 'join' : 'union'
  plan.target = String(plan.target || '')
  plan.sources = Array.isArray(plan.sources) ? plan.sources : []
  plan.constants = isPlainObject(plan.constants) ? plan.constants : {}
  plan.columns = Array.isArray(plan.columns) ? plan.columns : []
  for (const c of plan.columns) {
    c.inputs = Array.isArray(c.inputs) ? c.inputs : Array(plan.sources.length).fill(null)
    c.inputRules = Array.isArray(c.inputRules) ? c.inputRules : Array(plan.sources.length).fill(null)
  }
  return plan
}
export function writableAttribute(attr) {
  return !attr.systemGeneratedIdentity && !isSystemGeneratedIdentity(attr)
}

/**
 * Reconcile a saved intermediate-table draft with the current object and source tables.
 *
 * A draft can outlive an object rebuild or source refresh. Keeping an obsolete
 * target (for example a manually added AAA) makes the canvas look as if it were
 * still valid. Drop columns whose target attribute no longer exists, clear only
 * the branch fields that disappeared, and preserve valid/custom columns.
 */
export function reconcileUnionPlan(previous, tables, object) {
  const plan = normalizeUnionPlan(previous)
  const tableMap = new Map((tables || []).map(table => [table.key, table]))
  const fieldsByTable = new Map((tables || []).map(table => [
    table.key,
    new Set(sourceFields(table).map(field => String(field.name || '').trim())),
  ]))
  const attributes = new Set(
    (object?.attributes || [])
      .filter(writableAttribute)
      .map(attribute => String(attribute.name || '').trim())
  )
  const removedColumns = []
  const removedConstants = []
  const clearedTargets = []
  let clearedInputs = 0

  plan.columns = plan.columns.filter(column => {
    const hadInputs = Array.isArray(column.inputs) && column.inputs.some(Boolean)
    column.inputs = plan.sources.map((tableKey, branch) => {
      const input = String(column.inputs?.[branch] || '').trim()
      if (!input) return null
      if (!tableMap.has(tableKey) || !fieldsByTable.get(tableKey)?.has(input)) {
        clearedInputs += 1
        if (Array.isArray(column.inputRules)) column.inputRules[branch] = null
        return null
      }
      return input
    })
    const hasRule = (column.inputRules || []).some(rule => Boolean(rule?.mode))
      || Boolean(column.outputRule?.mode)
    const hasTransformRule = (column.inputRules || []).some(rule => rule?.mode && rule.mode !== 'direct')
      || Boolean(column.outputRule?.mode && column.outputRule.mode !== 'direct')
    if (column.target && !attributes.has(String(column.target).trim())) {
      removedColumns.push(column.name)
      return false
    }
    const readableInputs = column.inputs.filter(Boolean)
    const mirrorsSourceField = readableInputs.some(name => String(name).trim() === String(column.name).trim())
    const validJoinProjection = plan.kind === 'join' && Boolean(
      fieldsByTable.get(column.projection?.table)?.has(column.projection?.field)
    )
    if (!column.target && hadInputs && readableInputs.length && !mirrorsSourceField && !hasTransformRule && !validJoinProjection) {
      removedColumns.push(column.name)
      return false
    }
    if (hadInputs && !column.inputs.some(Boolean) && !hasRule && !column.target) {
      removedColumns.push(column.name)
      return false
    }
    if (column.target && !column.inputs.some(Boolean) && !hasRule) {
      clearedTargets.push(column.name)
      column.target = ''
    }
    return true
  })

  for (const name of Object.keys(plan.constants || {})) {
    if (!attributes.has(String(name || '').trim())) {
      delete plan.constants[name]
      removedConstants.push(name)
    }
  }

  const changed = removedColumns.length > 0
    || removedConstants.length > 0
    || clearedTargets.length > 0
    || clearedInputs > 0
  return {
    plan,
    changed,
    removedColumns,
    removedConstants,
    clearedTargets,
    clearedInputs,
  }
}
function column(name, type, count) {
  return { name, type, inputs: Array(count).fill(null), inputRules: Array(count).fill(null), target: '' }
}
export const literalModes = [
  {value:'fixed_value', label:'固定值', hint:'这张表的每条记录都填这个值'},
  {value:'default_value', label:'默认值', hint:'仅在源字段为空时填这个值'},
]
const literalMode = mode => literalModes.some(option => option.value === mode)
export function addUnionColumn(previous, name, type, field = null, description = '', alias = '') {
  name = String(name || '').trim()
  if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(name)) throw Error('字段英文名须以字母开头，只能包含英文字母、数字和下划线')
  if (['__proto__','constructor','prototype'].includes(key(name))) throw Error('请填写有效的字段名称')
  const plan = normalizeUnionPlan(previous)
  if (plan.columns.some(c => key(c.name) === key(name)) || Object.keys(plan.constants).some(n => key(n) === key(name))) throw Error('中间表已有同名字段')
  const c = column(name, type || 'text', plan.sources.length)
  c.alias = String(alias || '').trim()
  c.description = String(description || '').trim()
  if (field) {
    const branch = plan.sources.indexOf(field.tableKey)
    if (branch < 0) throw Error('请从这张中间表的来源表拖入字段')
    c.inputs[branch] = field.name
  }
  plan.columns.push(c)
  return plan
}
function projectValue(value, rule) {
  if (rule?.mode === 'fixed_value') return rule.params.value
  if (rule?.mode === 'default_value' && (value == null || (typeof value === 'string' && !value.trim()))) return rule.params.value
  return value
}
export function appendUnionSource(previous, table) {
  const plan = normalizeUnionPlan(previous)
  if (plan.sources.includes(table.key)) throw Error('这张表已经在中间表内')
  const index = plan.sources.push(table.key) - 1
  const byName = new Map(plan.columns.map(c => [key(c.name), c]))
  for (const c of plan.columns) {
    c.inputs.push(null)
    c.inputRules ??= Array(index).fill(null)
    c.inputRules.push(null)
  }
  for (const values of Object.values(plan.constants)) values.push('')
  for (const field of sourceFields(table)) {
    let c = byName.get(key(field.name))
    if (!c) {
      c = column(field.name, field.type, plan.sources.length)
      plan.columns.push(c)
      byName.set(key(c.name), c)
    }
    c.inputs[index] = field.name
    if (key(field.type) !== key(c.type)) c.inputRules[index] = {mode:'type_cast', params:{}}
  }
  return plan
}
export function createUnion(a, b, object, rules) {
  const empty = {version:2, kind:'union', target:object.className, sources:[], constants:{}, columns:[]}
  const plan = appendUnionSource(appendUnionSource(empty, a), b)
  const attrs = object.attributes.filter(writableAttribute)
  for (const c of plan.columns) {
    const field = a.fields.find(f => f.name === c.inputs[0]) || b.fields.find(f => f.name === c.inputs[1])
    const mappings = rules.filter(r => !r.removed && r.sources.some(s => s.key === field.key) && r.targets.some(t => t.className === object.className))
    const direct = mappings.length === 1 && mappings[0].mode === 'direct' && mappings[0].sources.length === 1 && mappings[0].targets.length === 1
    const attr = direct ? attrs.find(x => x.key === mappings[0].targets[0].attrKey) : !mappings.length && attrs.find(x => key(x.name) === key(c.name))
    if (attr && !plan.columns.some(other => other.target === attr.name)) c.target = attr.name
  }
  return plan
}
export function joinColumns(tables, selected, previous = []) {
  const used = new Set()
  const result = []
  tables.forEach((table, index) => {
    for (const f of sourceFields(table).filter(f => selected[index].includes(f.name))) {
      const old = previous.find(c => c.projection?.table === table.key && c.projection.field === f.name)
      let name = old?.name || f.name
      if (used.has(key(name))) name = `${table.tableName || table.key}_${f.name}`
      const base = name
      for (let n=2; used.has(key(name)); n++) name = `${base}_${n}`
      used.add(key(name))
      const c = old ? copyPlan(old) : column(name, f.type, tables.length)
      c.name = name
      c.projection = {table:table.key, field:f.name}
      while (c.inputs.length < tables.length) { c.inputs.push(null); c.inputRules.push(null) }
      if (!old) c.inputs[index] = f.name
      result.push(c)
    }
  })
  if (!result.length) throw Error('请至少选择一个输出字段')
  return result
}
export function validateJoins(tables, joins) {
  if (joins.length !== tables.length - 1) throw Error('请为每张加入的表设置关联字段')
  joins.forEach((j,i) => {
    const left = tables.slice(0,i+1).find(t => t.key === j.leftTable)
    const conditions = [j, ...(j.conditions || [])]
    if (!['left', 'inner', 'right'].includes(j.type) || conditions.length > 16 || conditions.some(condition => (
      !left?.fields.some(field => field.name === condition.leftField)
      || !tables[i + 1].fields.some(field => field.name === condition.rightField)
    ))) throw Error(`请补全第 ${i + 1} 组连接方式和关联字段`)
  })
}
export function projectBranch(plan, branch, rows) {
  if (plan.kind === 'join' || plan.columns.some(c => c.target && [c.inputRules?.[branch], c.outputRule].some(r=>r && r.mode !== 'direct' && !literalMode(r.mode)))) throw Error('这条转换需要在发布后的规则中验证')
  return rows.map(row => {
    const output = Object.create(null)
    for (const c of plan.columns) {
      if (!c.target) continue
      const input = c.inputs[branch]
      const value = input == null ? null : projectValue(row[input] ?? null, c.inputRules?.[branch])
      output[c.target] = projectValue(value, c.outputRule)
    }
    for (const [attr,values] of Object.entries(plan.constants || {})) if (typeof values[branch] === 'string' && values[branch].trim()) output[attr] = values[branch]
    return output
  })
}
export function validateUnion(plan) {
  for (const c of plan.columns) {
    for (const rule of [...(c.inputRules || []), c.outputRule]) {
      if (literalMode(rule?.mode) && (rule.params?.value == null || !String(rule.params.value).trim())) throw Error(`请填写「${c.name}」的${literalModes.find(m => m.value === rule.mode).label}`)
    }
  }
  const names = plan.columns.map(c=>c.target).filter(Boolean).map(key)
  for (const [name,values] of Object.entries(plan.constants || {})) {
    if (!name.trim() || ['id','object_id','__proto__','constructor','prototype'].includes(key(name))) throw Error('请使用有效的业务属性名')
    if (!Array.isArray(values) || values.length !== plan.sources.length || !values.some(v=>typeof v === 'string' && v.trim())) throw Error(`请先填写「${name}」的来源固定值`)
    names.push(key(name))
  }
  if (new Set(names).size !== names.length) throw Error('同一目标属性只能配置一次')
}

/**
 * Direct mapping rules that compete with a saved composition for the same
 * object attribute. These must stay visible, but rendered as a warning rather
 * than as an independent normal source.
 */
export function competingCompositionRuleIds(rules, composition, targetClass = '') {
  const byField = composition?.byField
  const byAttribute = composition?.byAttribute
  if (!(byField instanceof Map) || !(byAttribute instanceof Map)) return new Set()
  return new Set((rules || [])
    .filter(rule => rule && !rule.removed && rule.mode !== 'field_ignore')
    .filter(rule => (rule.targets || []).some(target => (
      (!targetClass || target.className === targetClass)
      && byAttribute.has(target.attrKey)
      && (rule.sources || []).some(source => (byField.get(source.key) || [])
        .some(path => path.className === target.className))
    )))
    .map(rule => rule.id))
}

/** Resolve the object a source table feeds through a saved object composition. */
export function compositionObjectForTable(composition, tableKey) {
  if (!tableKey) return null
  return (composition?.branches || [])
    .find(branch => branch.tableKey === tableKey)?.object || null
}

/** Saved composition paths are display lineage, separate from editable mapping rules. */
export function compositionLineage(dataset, plans) {
  const byField = new Map()
  const byAttribute = new Map()
  const branches = []
  if (!plans.length || !dataset) return { byField, byAttribute, branches }
  const tables = new Map(dataset.tables.map(table => [table.key, table]))
  const objects = new Map(dataset.classes.map(object => [object.className, object]))
  const fieldMaps = new Map()
  function append(map, key, value) {
    if (!map.has(key)) map.set(key, [])
    map.get(key).push(value)
  }
  for (const plan of plans) {
    const object = objects.get(plan.target)
    if (!object || !Array.isArray(plan.sources) || !Array.isArray(plan.columns)) continue
    const attributes = new Map(object.attributes.filter(writableAttribute).map(attr => [attr.name, attr]))
    plan.sources.forEach((tableKey, branch) => {
      const table = tables.get(tableKey)
      if (!table) return
      if (!fieldMaps.has(tableKey)) fieldMaps.set(tableKey, new Map(table.fields.map(field => [field.name, field])))
      const fields = fieldMaps.get(tableKey)
      const targets = new Set()
      function add(attr, field, columnName) {
        const path = { tableName: table.tableName, fieldName: field?.name, className: object.className, attributeName: attr.name, columnName }
        targets.add(attr.key)
        append(byAttribute, attr.key, path)
        if (field) append(byField, field.key, path)
      }
      for (const column of plan.columns) {
        const attr = attributes.get(column.target)
        const field = fields.get(column.inputs?.[branch])
        if (attr && field) add(attr, field, column.name)
      }
      for (const [name, values] of Object.entries(plan.constants || {})) {
        const attr = attributes.get(name)
        if (attr && typeof values?.[branch] === 'string' && values[branch].trim()) add(attr, null, name)
      }
      if (targets.size) branches.push({ tableKey, object, targets })
    })
  }
  return { byField, byAttribute, branches }
}

// Compare only explicitly selected projected business fields across distinct branches.
export function crossBranchSampleKeys(rows, fields) {
  if (!fields?.length) return []
  const seen = new Map(), duplicates = new Map()
  for (const {branch, values} of rows || []) {
    const tuple = fields.map(name => values?.[name])
    if (branch == null || tuple.some(v => v == null || String(v).trim() === '')) continue
    const key = JSON.stringify(tuple.map(v => String(v).trim()))
    if (seen.has(key) && seen.get(key) !== branch) duplicates.set(key, tuple)
    seen.set(key, branch)
  }
  return [...duplicates.values()]
}
