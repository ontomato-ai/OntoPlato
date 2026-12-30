/**
 * 「对象身份与来源」的**纯逻辑事实源**（用户 2026-10-13 A 案，第 1 步）。
 *
 * 背景：对象弹框（`ObjectModal`）与属性弹框（`WorkbenchAttributeEditModal`）要**编辑同一份身份规则**，
 * 但不能各写一套判定（本项目已经因为"两处判定漂移"踩过多次）。所以：
 *   · 这里放**纯函数**（取值 / 选项拼装 / 主来源表回写 / ID 表达式生成与补齐 / 是否有身份上下文）；
 *   · 视觉部分放 `ObjectIdentityPanel.vue`（两个弹框共用同一个面板组件）；
 *   · 表达式构造仍只走 `identityRuleExpression.js`（写入层按 `source_key_fields` + `id_expression` 成对校验）。
 */

import { buildIdentityExpression } from '@/views/ontology-modeling/identityRuleExpression.js'
import { t } from '@/i18n'


/** 取第一个非空值。 */
export function text(...values) {
  return values.find(value => String(value ?? '').trim()) || ''
}

export function tableName(table = {}) {
  return String(text(table.tableName, table.table_name, table.name, table.title, table.tableRef)).trim()
}

export function datasourceId(table = {}) {
  const value = table.datasourceId ?? table.datasource_id ?? table.dataSourceId ?? table.data_source_id
  return Number(value || 0)
}

export function schemaName(table = {}) {
  return String(text(table.schemaName, table.schema_name, table.schema)).trim()
}

export function fieldName(field = {}) {
  return String(text(field.fieldName, field.field_name, field.name, field.column_name, field.key)).trim()
}

export function fieldType(field = {}) {
  return String(text(field.fieldType, field.field_type, field.type, field.data_type)).trim()
}

export function fieldDisplayName(field = {}) {
  return String(text(
    field.fieldAlias, field.field_alias,
    field.display_name,
    field.comment, field.field_comment, field.column_comment,
    field.semantic_name, field.semanticName,
  )).trim()
}

/** 来源表下拉选项（key 里带 datasource/schema/表名/序号，保证同表不同源也能区分）。 */
export function buildSourceTableOptions(tables = [], translate = value => value) {
  return (Array.isArray(tables) ? tables : [])
    .map((table, index) => {
      const name = tableName(table)
      const id = datasourceId(table)
      if (!name) return null
      const key = `${id || 'source'}::${schemaName(table)}::${name}::${index}`
      // 表中文注释/别名优先展示，没有中文注释时回退到英文表名。
      const display = text(table.tableAlias, table.table_alias, table.display_name, table.table_comment, name)
      return {
        key,
        value: key,
        table,
        label: [
          display !== name ? `${display}（${name}）` : name,
          text(table.datasourceName, table.datasource_name, translate(t('数据来源 {0}'), [id || '-'])),
          schemaName(table),
        ].filter(Boolean).join(' · '),
      }
    })
    .filter(Boolean)
}

export function sourceTableByKey(options = [], key = '') {
  return (Array.isArray(options) ? options : []).find(item => item.value === key)?.table || null
}

/** 当前 formData 指向的主来源表在下拉里的 key（按 表名 + 数据来源 + schema 匹配）。 */
export function selectedSourceTableKeyOf(formData = {}, options = []) {
  const rule = formData.identity_rule || {}
  const table = String(rule.primary_source_table || formData.source_table || '').trim()
  const id = Number(rule.datasource_id || rule.data_source_id || 0)
  const schema = String(rule.source_schema || rule.schema_name || '').trim()
  return (Array.isArray(options) ? options : []).find(option => (
    tableName(option.table).toLowerCase() === table.toLowerCase()
    && (!id || datasourceId(option.table) === id)
    && (!schema || schemaName(option.table).toLowerCase() === schema.toLowerCase())
  ))?.value || ''
}

/** 某张表可选的字段（身份字段 / 扩展表本地键共用同一套拼装）。 */
export function fieldOptionsOf(table = null) {
  const fields = table?.fields || table?.columns || []
  return (Array.isArray(fields) ? fields : [])
    .map(field => {
      const name = fieldName(field)
      if (!name) return null
      const display = fieldDisplayName(field)
      const type = fieldType(field)
      return {
        value: name,
        label: [
          display && display !== name ? `${display}（${name}）` : name,
          type,
        ].filter(Boolean).join(' · '),
      }
    })
    .filter(Boolean)
}

export function identityRuleOf(formData = {}) {
  const value = formData.identity_rule
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

export function identityFieldsOf(formData = {}) {
  const rule = identityRuleOf(formData)
  return Array.isArray(rule.source_key_fields) ? rule.source_key_fields.filter(Boolean) : []
}

/** 深拷贝一份 JSON 值（装载身份视图时用：用户在属性弹框里改身份、最后取消，不该污染本体模型）。 */
export function cloneIdentityValue(value, fallback = null) {
  if (value === undefined || value === null) return fallback
  try {
    return JSON.parse(JSON.stringify(value))
  } catch {
    return fallback
  }
}

/**
 * 这条属性是不是对象的身份字段（决定属性弹框是否显示「对象身份」面板）。
 *
 * ⚠️ 主判据是属性自己的 `is_primary_key`（结构化图谱里 `id` 属性带 `is_primary_key: true`，
 * 而 `identity_rule.source_key_fields` 存的是**源表字段键**、跟属性名不是一回事，兜底匹配只是防御）。
 */
export function isIdentityFieldOf(formData = {}, attributeKey = '') {
  const key = String(attributeKey || '').trim().toLowerCase()
  if (!key) return false
  return identityFieldsOf(formData).some(item => String(item || '').trim().toLowerCase() === key)
}

/**
 * 归一化来源引用：丢掉后端由 `source_table` **自动追加的合成引用**（`{table_name: X}`）。
 *
 * 背景（2026-10-14 实测）：对象 PUT 的既有惯例同时传 `source_table` + `source_refs`，
 * 后端 `_normalize_entity_source_refs` 会把 `source_table` 再拼一条 `{table_name: X}` 进 refs
 * ⇒ 同一张表在 `source_refs` 里出现两次（本项目已有 3 个对象是这个样子，且会被算进"本体变更"）。
 * 去重判据是内容而不是出现次数：只有"光秃秃一个表名"（无数据来源/身份规则/schema/table_ref）
 * 且同表已有更完整引用时才丢；其余一律保留。
 */
export function dedupeSourceRefs(refs = []) {
  const list = (Array.isArray(refs) ? refs : []).filter(ref => ref && typeof ref === 'object')
  const isBare = ref => !(ref.datasource_id || ref.datasourceId || ref.identity_rule || ref.schema_name || ref.table_ref)
  const richTables = new Set(list
    .filter(ref => !isBare(ref))
    .map(ref => String(text(ref.table_name, ref.table)).trim().toLowerCase())
    .filter(Boolean))
  const out = []
  const seen = new Set()
  for (const ref of list) {
    const table = String(text(ref.table_name, ref.table)).trim().toLowerCase()
    if (isBare(ref) && table && richTables.has(table)) continue
    const key = `${String(ref.datasource_id ?? ref.datasourceId ?? '')}::${table}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push(ref)
  }
  return out
}

/**
 * 把「身份视图」合并成对象 PUT 的 payload。
 *
 * ⚠️ 后端 `PUT /classes/{class_name}` 是**整段覆盖**：只读
 * `class_alias / domain / description / source_table(s) / source_refs / identity_rule`，
 * 没带的字段等于清空（`crud.py` 直接取 `class_update.xxx`）。所以必须把对象原有信息一起带上，
 * 否则"只改身份"会把对象别名、描述冲掉。
 *
 * ⚠️ 这里**只传 `source_refs`、不传 `source_table`/`source_tables`**：来源表的唯一事实源在本体里就是
 * `source_refs`（读取侧 `_source_tables_from_refs` 从它算出来），再传一次 `source_table` 只会让后端
 * 追加一条重复引用（见 `dedupeSourceRefs` 的说明）。
 */
export function buildClassUpdatePayloadOf(cls = {}, identityForm = {}) {
  const rule = identityRuleOf(identityForm)
  const refs = Array.isArray(identityForm.source_refs) && identityForm.source_refs.length
    ? identityForm.source_refs
    : (Array.isArray(cls.source_refs) ? cls.source_refs : [])
  return {
    class_alias: String(text(cls.class_alias, cls.name_zh, cls.class_name, cls.entity_key)).trim(),
    domain: text(cls.domain, cls.domain_id) || null,
    description: String(cls.description || ''),
    source_refs: dedupeSourceRefs(refs),
    identity_rule: Object.keys(rule).length ? rule : null,
  }
}

/** 有没有"值得展开身份与来源"的上下文（决定对象弹框是否分栏、属性弹框是否显示身份面板）。 */
export function hasIdentityContext(formData = {}) {
  const rule = identityRuleOf(formData)
  return Boolean(
    String(rule.primary_source_table || formData.source_table || '').trim()
    || identityFieldsOf(formData).length,
  )
}

/** 确保 `formData.identity_rule` 是对象（原 `ensureIdentityRule`）。 */
export function ensureIdentityRule(formData = {}) {
  if (!formData.identity_rule || typeof formData.identity_rule !== 'object') {
    formData.identity_rule = {}
  }
  return formData.identity_rule
}

/**
 * 选中主来源表之后回写身份规则（原 `handleSourceTableChange` 的纯逻辑）。
 * 说明：主表变化＝重新定义身份 ⇒ 清空身份字段/表达式/扩展表映射（调用方负责清 `extensionTables`）。
 */
export function applyPrimarySourceTable(formData = {}, table = null) {
  const rule = ensureIdentityRule(formData)
  if (!table) return rule
  const name = tableName(table)
  const id = datasourceId(table)
  const schema = schemaName(table)
  const tableRef = String(text(table.tableRef, table.table_ref)).trim()
  const datasourceName = String(text(table.datasourceName, table.datasource_name)).trim()
  rule.datasource_id = id || null
  rule.datasource_name = datasourceName || null
  rule.primary_source_table = name
  rule.source_schema = schema || null
  rule.table_ref = tableRef || null
  rule.source_key_fields = []
  rule.source_key_mappings = undefined
  rule.id_expression = ''
  delete rule.sample_validation
  rule.strategy = 'declared_pk'
  formData.source_table = name
  formData.source_refs = [{
    datasource_id: id || null,
    datasource_name: datasourceName || null,
    schema_name: schema || null,
    table_name: name,
    table_ref: tableRef || null,
    role: 'primary',
  }]
  formData.identity_validation = null
  return rule
}

/** ID 表达式（唯一构造器：`identityRuleExpression.js`）。 */
export function buildIdExpressionOf(formData = {}, prefix = '') {
  return buildIdentityExpression(identityRuleOf(formData), {
    prefix: String(prefix || '').trim() || String(formData.class_name || '').trim(),
  })
}

/**
 * 补齐"系统自动生成"的 ID 表达式（用户 2026-10-13：用户填不了它，也不该被它拦住）。
 * 有主来源表 + 身份字段、但表达式为空时补出来；返回是否真的补了。
 */
export function ensureIdentityExpressionOf(formData = {}, prefix = '') {
  const rule = ensureIdentityRule(formData)
  const fields = Array.isArray(rule.source_key_fields) ? rule.source_key_fields.filter(Boolean) : []
  if (!fields.length) return false
  if (String(rule.id_expression || '').trim()) return false
  const next = buildIdExpressionOf(formData, prefix)
  if (!next) return false
  rule.id_expression = next
  return true
}
